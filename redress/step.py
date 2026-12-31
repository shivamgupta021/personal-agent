"""What every model call shares: its prompt file, limits, cache key and token count."""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Generic, TypeVar

from genai_prices import Usage as PricedUsage, calc_price
from pydantic import BaseModel
from pydantic_ai import Agent
from pydantic_ai.models import Model
from pydantic_ai.models.openai import OpenAIResponsesModelSettings
from pydantic_ai.usage import RunUsage, UsageLimits

from redress import constants

Output = TypeVar('Output', bound=BaseModel)


@dataclass(frozen=True)
class Spend:
    model: str
    requests: int
    input_tokens: int
    output_tokens: int
    cost_usd: float | None  # None when no published price is known for the model.

    @classmethod
    def of(cls, model: str, usage: RunUsage) -> 'Spend':
        try:
            price = calc_price(PricedUsage(input_tokens=usage.input_tokens, output_tokens=usage.output_tokens),
                model, provider_id='openai')
            cost = float(price.total_price)
        except LookupError:
            cost = None
        return cls(model, usage.requests, usage.input_tokens, usage.output_tokens, cost)


class Step(Generic[Output]):
    """One model step. `prompt` is the name of a file in prompts/."""

    def __init__(self, model: Model, name: str, prompt: str, output: type[Output], *,
                 max_tokens: int = constants.MAX_OUTPUT_TOKENS, deps_type: type = type(None),
                 tools: tuple[Any, ...] = ()) -> None:
        self.model_name = model.model_name
        self.agent: Agent[Any, Output] = Agent(model, name=name, output_type=output, deps_type=deps_type,
            tools=tools, retries=constants.VALIDATION_RETRIES,
            instructions=(Path(__file__).parent / 'prompts' / f'{prompt}.md').read_text(),
            # Without a cache key the subscription backend caches nothing.
            model_settings=OpenAIResponsesModelSettings(max_tokens=max_tokens,
                openai_prompt_cache_key=f'redress-{name}', openai_reasoning_summary=constants.REASONING_SUMMARY))

    async def run(self, payload: dict[str, Any], deps: Any = None) -> tuple[Output, Spend]:
        result = await self.agent.run(json.dumps(payload), deps=deps,
            usage_limits=UsageLimits(request_limit=constants.REQUEST_LIMIT),
            timeout=constants.MODEL_TIMEOUT_SECONDS)
        return result.output, Spend.of(self.model_name, result.usage)
