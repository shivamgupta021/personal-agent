"""Decide whether to ask the customer more, or to go ahead. Code limits the rounds."""

import json
from pathlib import Path
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints
from pydantic_ai import Agent
from pydantic_ai.models import Model
from pydantic_ai.usage import UsageLimits

from redress import constants
from redress.spend import Spend

INSTRUCTIONS = Path(__file__).parent / 'prompts' / 'gather_details.md'
Line = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]


class Decision(BaseModel):
    questions: list[Line] = Field(default_factory=list, max_length=constants.MAX_QUESTIONS_PER_ROUND)
    missing: list[Line] = Field(default_factory=list, max_length=constants.MAX_MISSING_ITEMS)


class Orchestrator:
    def __init__(self, model: Model) -> None:
        self.model_name = model.model_name
        self.agent = Agent(model, output_type=Decision, instructions=INSTRUCTIONS.read_text(),
            name='orchestrator', retries=constants.VALIDATION_RETRIES,
            model_settings={'max_tokens': constants.MAX_OUTPUT_TOKENS})

    async def decide(self, complaint: str, follow_up: list[dict[str, object]], *, can_ask: bool) -> tuple[Decision, Spend]:
        result = await self.agent.run(
            json.dumps({'complaint': complaint, 'follow_up': follow_up, 'can_ask': can_ask}),
            usage_limits=UsageLimits(request_limit=constants.REQUEST_LIMIT),
            timeout=constants.MODEL_TIMEOUT_SECONDS)
        return result.output, Spend.of(self.model_name, result.usage)
