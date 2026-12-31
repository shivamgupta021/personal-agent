"""Write the complaint email: one typed model call with no tools."""

from pydantic import BaseModel, Field, field_validator
from pydantic_ai.models import Model

from redress import constants
from redress.step import Step


class Email(BaseModel):
    subject: str = Field(min_length=1, max_length=constants.MAX_SUBJECT_CHARS)
    body: str = Field(min_length=1, max_length=constants.MAX_BODY_CHARS)

    @field_validator('subject')
    @classmethod
    def one_line(cls, value: str) -> str:
        return ' '.join(value.split())


class EmailWriter(Step[Email]):
    def __init__(self, model: Model) -> None:
        super().__init__(model, 'email_writer', 'write_email', Email)
