"""Turn the facts and checked findings into a plan the customer can approve."""

import json
import re
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field
from pydantic_ai import Agent
from pydantic_ai.models import Model
from pydantic_ai.usage import UsageLimits

from redress import constants
from redress.settings import model_settings
from redress.spend import Spend


class Ground(BaseModel):
    reason: str = Field(min_length=1, max_length=500)
    finding_ids: list[int] = Field(min_length=1, max_length=5)


class Plan(BaseModel):
    situation: str = Field(min_length=1, max_length=800)
    ask_for: str = Field(min_length=1, max_length=500)
    send_to: str = Field(default='', max_length=320)
    how_to_file: str = Field(default='', max_length=800)
    grounds: list[Ground] = Field(default_factory=list, max_length=6)
    missing: list[str] = Field(default_factory=list, max_length=constants.MAX_MISSING_ITEMS)

    def checked(self, findings: list[dict[str, Any]]) -> 'Plan':
        """Drop citations that do not exist and any address research did not show."""
        known = {finding['id'] for finding in findings}
        grounds = [Ground(reason=g.reason, finding_ids=ids) for g in self.grounds
                   if (ids := [i for i in g.finding_ids if i in known])]
        # An address counts only when it is on a page that was opened.
        shown = any(self.send_to.casefold() in f['quote'].casefold() for f in findings
                    if not f.get('claim', '').startswith(constants.SUMMARY_CLAIM))
        valid = re.fullmatch(r'[^\s@<>,;]+@[^\s@<>,;]+\.[^\s@<>,;]+', self.send_to)
        return self.model_copy(update={'grounds': grounds, 'send_to': self.send_to if valid and shown else ''})

    def render(self, findings: list[dict[str, Any]], recipient: str) -> str:
        urls = {finding['id']: finding['url'] for finding in findings}
        lines = ['PLAN', '', f'What happened: {self.situation}', f'What we ask for: {self.ask_for}',
                 f'Send to: {recipient or self.send_to or "no email address found; add it in Gmail"}']
        if self.how_to_file:
            lines.append(f'How to file: {self.how_to_file}')
        lines += ['', 'Why:']
        for ground in self.grounds:
            lines.append(f'- {ground.reason}')
            lines += [f'    {url}' for url in dict.fromkeys(urls[i] for i in ground.finding_ids)]
        if not self.grounds:
            lines.append('- No source found. The complaint will rest on your account only.')
        if self.missing:
            lines += ['', 'Would help: ' + '; '.join(self.missing)]
        return '\n'.join(lines)


class PlanWriter:
    def __init__(self, model: Model) -> None:
        self.model_name = model.model_name
        self.agent = Agent(model, output_type=Plan, name='plan_writer',
            instructions=(Path(__file__).parent / 'prompts' / 'make_plan.md').read_text(),
            retries=constants.VALIDATION_RETRIES,
            model_settings=model_settings('plan_writer', constants.MAX_OUTPUT_TOKENS))

    async def write(self, payload: dict[str, Any]) -> tuple[Plan, Spend]:
        result = await self.agent.run(json.dumps(payload),
            usage_limits=UsageLimits(request_limit=constants.REQUEST_LIMIT),
            timeout=constants.MODEL_TIMEOUT_SECONDS)
        return result.output.checked(payload['findings']), Spend.of(self.model_name, result.usage)
