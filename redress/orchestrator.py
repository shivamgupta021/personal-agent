"""Decide whether to ask the customer more, or to go ahead. Code limits the rounds."""

from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints
from pydantic_ai.models import Model

from redress import constants
from redress.step import Step

Line = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]


class Decision(BaseModel):
    questions: list[Line] = Field(default_factory=list, max_length=constants.MAX_QUESTIONS_PER_ROUND)
    missing: list[Line] = Field(default_factory=list, max_length=constants.MAX_MISSING_ITEMS)
    receipt_helps: bool = False


class Orchestrator(Step[Decision]):
    def __init__(self, model: Model) -> None:
        super().__init__(model, 'orchestrator', 'gather_details', Decision)
