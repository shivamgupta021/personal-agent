"""Write, check, review and revise the email. Code decides when to stop."""

from collections.abc import Callable
from dataclasses import asdict
from typing import Annotated, Any

from pydantic import BaseModel, Field, StringConstraints
from pydantic_ai.models import Model

from redress import constants
from redress.facts import unsupported
from redress.step import Step
from redress.tracing import tracing
from redress.writer import EmailWriter

Problem = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=400)]


class Review(BaseModel):
    score: int = Field(ge=1, le=10)
    problems: list[Problem] = Field(default_factory=list, max_length=5)


class Evaluator(Step[Review]):
    def __init__(self, model: Model) -> None:
        super().__init__(model, 'evaluator', 'evaluate_email', Review)


def passed(attempt: dict[str, Any]) -> bool:
    review = attempt['review']
    return bool(review) and review['score'] >= constants.PASSING_SCORE and not attempt['fact_problems']


def finished(attempts: list[dict[str, Any]]) -> bool:
    if not attempts or not attempts[-1]['review']:
        return False
    return passed(attempts[-1]) or len(attempts) > constants.MAX_REVISIONS


def best(attempts: list[dict[str, Any]]) -> dict[str, Any]:
    """Prefer no unsupported figures, then a pass, then the higher score."""
    return min(attempts, key=lambda a: (len(a['fact_problems']), not passed(a), -a['review']['score']))


async def improve(model: Model, material: dict[str, Any], evidence: str, feedback: str,
                  previous: dict[str, str] | None, attempts: list[dict[str, Any]],
                  spends: list[dict[str, Any]], save: Callable[[], None]) -> None:
    """Fill `attempts` until one passes or the revisions run out, saving after every call."""
    writer, evaluator = EmailWriter(model), Evaluator(model)
    while not finished(attempts):
        if not attempts or attempts[-1]['review']:
            last = attempts[-1] if attempts else None
            email, spend = await writer.run({**material, 'feedback': feedback,
                'previous_email': last['email'] if last else previous,
                'problems_to_fix': last['fact_problems'] + last['review']['problems'] if last else []})
            attempts.append({'email': email.model_dump(), 'fact_problems': [], 'review': None})
            spends.append(asdict(spend))
            save()
        attempt = attempts[-1]
        with tracing.span('checks.facts', kind='evaluator') as span:
            attempt['fact_problems'] = unsupported(
                attempt['email']['subject'] + '\n' + attempt['email']['body'], evidence)
            span.set_attribute('checks.fact_problems', len(attempt['fact_problems']))
            tracing.output(span, attempt['fact_problems'])
        review, spend = await evaluator.run({**material, 'feedback': feedback, 'email': attempt['email']})
        attempt['review'] = review.model_dump()
        spends.append(asdict(spend))
        save()
