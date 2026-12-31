"""Tokens and estimated cost of one model call."""

from dataclasses import dataclass

from genai_prices import Usage as PricedUsage, calc_price
from pydantic_ai.usage import RunUsage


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
