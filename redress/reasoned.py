"""Every agent writes why before it answers, so a trace shows its thinking."""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


def _require_reasoning(schema: dict[str, Any]) -> None:
    schema['required'] = ['reasoning', *(name for name in schema.get('required', []) if name != 'reasoning')]


class Reasoned(BaseModel):
    """The model must send `reasoning`, first. It is read in traces and not saved with the stage."""

    model_config = ConfigDict(json_schema_extra=_require_reasoning)

    reasoning: str = Field('', exclude=True, description=(
        'Write this first: two to five plain sentences on what you noticed, what you weighed '
        'and why you chose this answer.'))
