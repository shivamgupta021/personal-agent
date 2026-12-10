"""Write the complaint email: one typed model call with no tools."""

import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, field_validator
from pydantic_ai import Agent
from pydantic_ai.models import Model
from pydantic_ai.usage import UsageLimits

from redress.reasoned import Reasoned
from redress import constants
from redress.settings import model_settings
from redress.spend import Spend

INSTRUCTIONS = Path(__file__).parent / 'prompts' / 'write_email.md'


class Email(Reasoned):
    subject: str = Field(min_length=1, max_length=constants.MAX_SUBJECT_CHARS)
    body: str = Field(min_length=1, max_length=constants.MAX_BODY_CHARS)

    @field_validator('subject')
    @classmethod
    def one_line(cls, value: str) -> str:
        return ' '.join(value.split())


class EmailWriter:
    def __init__(self, model: Model) -> None:
        self.model_name = model.model_name
        self.agent = Agent(model, output_type=Email, instructions=INSTRUCTIONS.read_text(),
            name='email_writer', retries=constants.VALIDATION_RETRIES,
            model_settings=model_settings(constants.MAX_OUTPUT_TOKENS))

    async def write(self, case: dict[str, Any]) -> tuple[Email, Spend]:
        result = await self.agent.run(json.dumps(case),
            usage_limits=UsageLimits(request_limit=constants.REQUEST_LIMIT),
            timeout=constants.MODEL_TIMEOUT_SECONDS)
        return result.output, Spend.of(self.model_name, result.usage)
