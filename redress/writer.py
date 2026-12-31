"""Write the complaint email: one typed model call with no tools."""

import json
from dataclasses import dataclass
from pathlib import Path

from genai_prices import Usage as PricedUsage, calc_price
from pydantic import BaseModel, Field, field_validator
from pydantic_ai import Agent
from pydantic_ai.models import Model
from pydantic_ai.usage import UsageLimits

from redress import constants

INSTRUCTIONS = Path(__file__).parent / 'prompts' / 'write_email.md'


class Email(BaseModel):
    subject: str = Field(min_length=1, max_length=constants.MAX_SUBJECT_CHARS)
    body: str = Field(min_length=1, max_length=constants.MAX_BODY_CHARS)

    @field_validator('subject')
    @classmethod
    def one_line(cls, value: str) -> str:
        return ' '.join(value.split())


@dataclass(frozen=True)
class Spend:
    model: str
    requests: int
    input_tokens: int
    output_tokens: int
    cost_usd: float | None  # None when no published price is known for the model.


class EmailWriter:
    def __init__(self, model: Model) -> None:
        self.model_name = model.model_name
        self.agent = Agent(model, output_type=Email, instructions=INSTRUCTIONS.read_text(),
            name='email_writer', retries=constants.VALIDATION_RETRIES,
            model_settings={'max_tokens': constants.MAX_OUTPUT_TOKENS})

    async def write(self, complaint: str) -> tuple[Email, Spend]:
        result = await self.agent.run(json.dumps({'complaint': complaint}),
            usage_limits=UsageLimits(request_limit=constants.REQUEST_LIMIT),
            timeout=constants.MODEL_TIMEOUT_SECONDS)
        usage = result.usage
        return result.output, Spend(self.model_name, usage.requests, usage.input_tokens,
            usage.output_tokens, self.cost(usage.input_tokens, usage.output_tokens))

    def cost(self, input_tokens: int, output_tokens: int) -> float | None:
        try:
            price = calc_price(PricedUsage(input_tokens=input_tokens, output_tokens=output_tokens),
                self.model_name, provider_id='openai')
        except LookupError:
            return None
        return float(price.total_price)
