"""Plan the research, then run one small agent per question, all at once."""

import asyncio
import json
import re
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from urllib.parse import urlsplit
from typing import Annotated, Any

from pydantic import BaseModel, Field, StringConstraints
from pydantic_ai import ModelRetry, RunContext
from pydantic_ai.models import Model
from pydantic_ai.usage import UsageLimits

from redress import constants
from redress.step import Spend, Step
from redress.tracing import tracing
from redress.web import Web

Question = Annotated[str, StringConstraints(strip_whitespace=True, min_length=10, max_length=250)]


class ResearchQuestions(BaseModel):
    research_questions: list[Question] = Field(
        min_length=constants.MIN_RESEARCH_QUESTIONS, max_length=constants.MAX_RESEARCH_QUESTIONS)
    product_model: str = Field(default='', max_length=40)  # The one code a search may carry.


class Finding(BaseModel):
    claim: str = Field(min_length=1, max_length=constants.MAX_CLAIM_CHARS)
    url: str = Field(max_length=2000)
    quote: str = Field(min_length=constants.MIN_QUOTE_CHARS, max_length=800)


class Answer(BaseModel):
    findings: list[Finding] = Field(default_factory=list, max_length=constants.MAX_FINDINGS_PER_QUESTION)
    unanswered: str = Field(default='', max_length=500)


def private_terms(customer_text: str) -> set[str]:
    """Emails, long numbers and codes mixing letters and digits (order or booking references)."""
    return {term.casefold() for term in re.findall(
        r'[^\s,;"\']+@[^\s,;"\']+|\d{6,}|\b(?=[\w-]*\d)(?=[\w-]*[A-Za-z]{2})[\w-]{5,}\b', customer_text)}


def searchable(model: str, customer_text: str) -> str:
    """A product model may be searched, unless the customer's text labels it as their own reference."""
    labelled = re.search(constants.REFERENCE_LABEL + re.escape(model), customer_text, re.IGNORECASE)
    if labelled or not re.fullmatch(r'(?=.*[A-Za-z])[\w-]+', model):
        return ''
    return model.casefold()


def keep_private(ctx: RunContext[str], output: ResearchQuestions) -> ResearchQuestions:
    """The questions become web searches, so the customer's identifiers must not be in them."""
    questions = ' '.join(output.research_questions).casefold()
    private = private_terms(ctx.deps) - {searchable(output.product_model, ctx.deps)}
    if any(term in questions for term in private):
        raise ModelRetry('Remove emails, phone numbers and booking or order references.')
    return output


class ResearchPlanner(Step[ResearchQuestions]):
    def __init__(self, model: Model) -> None:
        super().__init__(model, 'research_planner', 'plan_research', ResearchQuestions, deps_type=str)
        self.agent.output_validator(keep_private)


@dataclass
class Browsing:
    """One researcher's budget and the pages it really read."""
    web: Web
    calls: int = 0
    pages: dict[str, str] = field(default_factory=dict)
    summaries: dict[str, str] = field(default_factory=dict)
    failed: list[str] = field(default_factory=list)  # Addresses that could not be read.

    def is_blocked(self, url: str) -> bool:
        """One bad link does not condemn a site; repeated failures there do."""
        host = urlsplit(url).netloc.casefold()
        same_site = sum(urlsplit(other).netloc.casefold() == host for other in self.failed)
        return url in self.failed or same_site >= constants.SITE_FAILURES

    def spend_call(self) -> bool:
        self.calls += 1
        return self.calls <= constants.MAX_WEB_CALLS


OUT_OF_CALLS = 'No tool calls left. Answer now with what you have.'


async def web_search(ctx: RunContext[Browsing], query: str) -> Any:
    """Search the public web. Returns titles, links and short descriptions."""
    if not ctx.deps.spend_call():
        return OUT_OF_CALLS
    results = await ctx.deps.web.search(query)
    if results is None:
        return 'Search failed.'
    ctx.deps.summaries.update({item['url']: item['description'] for item in results})
    return results


BLOCKED = 'This page cannot be read. Try another one; a search description may still be quoted.'


async def read_page(ctx: RunContext[Browsing], url: str) -> str:
    """Read one public web page as text."""
    if ctx.deps.is_blocked(url):
        return BLOCKED  # Costs no tool call.
    if not ctx.deps.spend_call():
        return OUT_OF_CALLS
    text = await ctx.deps.web.read(url)
    if text is None:
        ctx.deps.failed.append(url)
        return BLOCKED
    ctx.deps.pages[url] = text
    return text


def plain(text: str) -> str:
    """Compare quotes without Markdown links, emphasis or line breaks getting in the way."""
    text = re.sub(r'\[([^\]]*)\]\([^)]*\)', r'\1', text)
    return ' '.join(re.sub(r'[*_#`>|]', ' ', text).split()).casefold()


class Researcher(Step[Answer]):
    """The one place the model chooses its next step: what to search and read."""

    def __init__(self, model: Model) -> None:
        super().__init__(model, 'researcher', 'research', Answer, max_tokens=constants.RESEARCH_OUTPUT_TOKENS,
                         deps_type=Browsing, tools=(web_search, read_page))

    async def research(self, question: str, web: Web) -> tuple[Answer, Spend]:
        browsing = Browsing(web)
        result = await self.agent.run(question, deps=browsing,
            usage_limits=UsageLimits(request_limit=constants.RESEARCH_REQUEST_LIMIT),
            timeout=constants.RESEARCH_TIMEOUT_SECONDS)
        # Code, not the model, decides what counts: the quote must be on a page it read.
        checked = []
        for finding in result.output.findings:
            quote = plain(finding.quote)
            if quote in plain(browsing.pages.get(finding.url, '')):
                checked.append(finding)
            elif quote in plain(browsing.summaries.get(finding.url, '')):
                claim = constants.SUMMARY_CLAIM + finding.claim
                checked.append(finding.model_copy(update={'claim': claim[:constants.MAX_CLAIM_CHARS]}))
        answer = result.output.model_copy(update={'findings': checked})
        return answer, Spend.of(self.model_name, result.usage)


async def research_all(researcher: Researcher, questions: list[str], web: Web,
                       done: Callable[[str, dict[str, Any], dict[str, Any]], Awaitable[None]]) -> list[str]:
    """Research in parallel, saving each answer as it arrives. Return the questions that failed."""
    async def one(question: str) -> str:
        try:
            with tracing.span('researcher', kind='agent', inputs=question) as span:
                answer, spend = await researcher.research(question, web)
                span.set_attribute('research.findings', len(answer.findings))
                tracing.output(span, answer.model_dump())
        except Exception:
            return question  # One failed researcher must not lose the others' paid work.
        await done(question, answer.model_dump(), asdict(spend))
        return ''

    return [question for question in await asyncio.gather(*map(one, questions)) if question]
