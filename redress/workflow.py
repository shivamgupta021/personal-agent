"""Code owns the order: questions, research, your plan approval, email, your approval, Gmail draft."""

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager, AbstractContextManager
from dataclasses import asdict
import re
from typing import Any, Protocol

from pydantic_ai.models import Model

from gmail.errors import DraftOutcomeUnknown, GmailError
from redress import constants
from redress.gmail_draft import GmailDrafts
from redress.orchestrator import Orchestrator
from redress.plan import Plan, PlanWriter
from redress.research import ResearchPlanner, Researcher, research_all
from redress.runs import Run, RunStore
from redress.web import Web
from redress.writer import Email, EmailWriter

COMPLAINT, QUESTIONS, EMAIL, APPROVAL, DRAFT = '1_complaint', '1_questions', '2_email', '3_approval', '4_draft'
RESEARCH, PLAN = '2_research', '2_plan'


class Customer(Protocol):
    """Everything the workflow needs from the person, whether on a terminal or Telegram."""

    def ask(self, questions: list[str]) -> str: ...
    def say(self, message: str) -> None: ...
    def review_plan(self, plan: str, can_change: bool) -> str:
        """Return "y" to approve, "" to stop, or the changes wanted."""
    def approve(self, recipient: str, email: Email) -> bool: ...


class ComplaintWorkflow:
    def __init__(self, store: RunStore, model: Callable[[], AbstractAsyncContextManager[Model]],
                 web: Callable[[], AbstractAsyncContextManager[Web]],
                 drafts: Callable[[], AbstractContextManager[GmailDrafts]], customer: Customer) -> None:
        self.store = store
        self.model = model
        self.web = web
        self.drafts = drafts
        self.customer = customer

    def start(self, complaint: str, recipient: str = '') -> Run:
        complaint, recipient = complaint.strip(), recipient.strip()
        if not complaint or len(complaint) > constants.MAX_COMPLAINT_CHARS:
            raise ValueError(f'Describe the complaint in 1 to {constants.MAX_COMPLAINT_CHARS} characters.')
        if recipient and not re.fullmatch(r'[^\s@<>,;]+@[^\s@<>,;]+\.[^\s@<>,;]+', recipient):
            raise ValueError('Give one email address, or leave it blank.')
        run = self.store.create()
        run.write(COMPLAINT, {'complaint': complaint, 'recipient': recipient})
        return run

    async def resume(self, run: Run) -> str:
        """Run whatever stages are missing; finished stages are never paid for twice."""
        request = run.read(COMPLAINT)
        if request is None:
            raise LookupError('This run has no complaint saved.')
        approved = run.read(APPROVAL)
        if approved is None:
            saved = run.read(EMAIL)
            if saved is None:
                follow_up = await self.gather_details(run, request['complaint'])
                findings = await self.research(run, request['complaint'], follow_up)
                plan = await self.agree_plan(run, request, follow_up, findings)
                if plan is None:
                    return 'Plan not approved. No email was written.'
                used = {i for ground in plan.grounds for i in ground.finding_ids}
                async with self.model() as model:
                    email, spend = await EmailWriter(model).write({'complaint': request['complaint'],
                        'follow_up': follow_up, 'plan': plan.model_dump(include={'situation', 'ask_for', 'grounds'}),
                        'sources': [f for f in findings if f['id'] in used]})
                saved = {'email': email.model_dump(), 'spend': asdict(spend),
                         'recipient': request['recipient'] or plan.send_to}
                run.write(EMAIL, saved)
            recipient = saved.get('recipient', request['recipient'])
            if not self.customer.approve(recipient, Email.model_validate(saved['email'])):
                return 'Not approved. Nothing was saved to Gmail.'
            # The approved copy is what gets drafted, even if earlier files change.
            approved = {'recipient': recipient, **saved['email']}
            run.write(APPROVAL, approved)
        return self.save_draft(run, approved)

    async def research(self, run: Run, complaint: str, follow_up: list[dict[str, object]]) -> list[dict[str, Any]]:
        """Return the checked findings, numbered so the plan can cite them."""
        state = run.read(RESEARCH)
        if state is None:
            async with self.model() as model:
                questions, spend = await ResearchPlanner(model).plan(complaint, follow_up)
            state = {'questions': questions, 'answers': {}, 'spend': [asdict(spend)], 'complete': False}
            run.write(RESEARCH, state)
        if not state['complete']:
            self.customer.say('\nResearching:\n' + '\n'.join(f'- {q}' for q in state['questions']))

            async def done(question: str, answer: dict[str, Any], spend: dict[str, Any]) -> None:
                state['answers'][question] = answer
                state['spend'].append(spend)
                run.write(RESEARCH, state)

            waiting = [q for q in state['questions'] if q not in state['answers']]
            async with self.model() as model, self.web() as web:
                failed = await research_all(Researcher(model), waiting, web, done)
                if not web.successes:
                    # Forget these empty answers so a resume researches again.
                    for question in waiting:
                        state['answers'].pop(question, None)
                    run.write(RESEARCH, state)
                    raise RuntimeError('Research could not reach the web. Check that Firecrawl is running, then resume.')
            state['complete'] = True
            run.write(RESEARCH, state)
            if failed:
                self.customer.say(f'{len(failed)} research question(s) failed and are left out.')
        found = [f for q in state['questions'] for f in state['answers'].get(q, {}).get('findings', [])]
        return [{'id': number, **finding} for number, finding in enumerate(found, 1)]

    async def agree_plan(self, run: Run, request: dict[str, str], follow_up: list[dict[str, object]],
                         findings: list[dict[str, Any]]) -> Plan | None:
        """Show the plan until you approve it, stop, or run out of changes."""
        state = run.read(PLAN) or {'versions': [], 'changes': [], 'approved': False, 'spend': []}
        while True:
            versions, changes = state['versions'], state['changes']
            if len(versions) == len(changes):  # A first plan, or a change not yet applied.
                async with self.model() as model:
                    plan, spend = await PlanWriter(model).write({
                        'complaint': request['complaint'], 'follow_up': follow_up, 'findings': findings,
                        'previous_plan': versions[-1] if versions else None, 'changes': changes})
                versions.append(plan.model_dump())
                state['spend'].append(asdict(spend))
                run.write(PLAN, state)
            plan = Plan.model_validate(versions[-1])
            if state['approved']:
                return plan
            can_change = len(changes) < constants.MAX_PLAN_CHANGES
            reply = self.customer.review_plan(plan.render(findings, request['recipient']), can_change).strip()
            if not reply:
                return None
            if reply.casefold() == 'y':
                state['approved'] = True
            elif can_change:
                if len(reply) > constants.MAX_COMPLAINT_CHARS:
                    raise ValueError('That is too long. Resume the run and shorten it.')
                changes.append(reply)
            else:
                return None
            run.write(PLAN, state)

    async def gather_details(self, run: Run, complaint: str) -> list[dict[str, object]]:
        """Ask until the orchestrator has enough or the round limit is reached."""
        state = run.read(QUESTIONS) or {'rounds': [], 'ready': False, 'missing': [], 'spend': []}
        rounds = state['rounds']
        while not state['ready']:
            if not rounds or rounds[-1]['answer'] is not None:
                can_ask = len(rounds) < constants.MAX_QUESTION_ROUNDS
                # The session closes before waiting on you, so nothing is held open.
                async with self.model() as model:
                    decision, spend = await Orchestrator(model).decide(complaint, rounds, can_ask=can_ask)
                state['spend'].append(asdict(spend))
                state['missing'] = decision.missing
                if can_ask and decision.questions:
                    rounds.append({'questions': decision.questions, 'answer': None})
                else:
                    state['ready'] = True
                run.write(QUESTIONS, state)
            if not state['ready']:
                answer = self.customer.ask(rounds[-1]['questions']).strip()
                if len(answer) > constants.MAX_COMPLAINT_CHARS:
                    raise ValueError('That answer is too long. Resume the run and shorten it.')
                rounds[-1]['answer'] = answer
                run.write(QUESTIONS, state)
        self.customer.say('\nOkay, preparing your plan.')
        return list(rounds)

    def save_draft(self, run: Run, approved: dict[str, str]) -> str:
        if not run.claim(DRAFT, {'status': 'attempting'}):
            previous = run.read(DRAFT) or {}
            if previous.get('status') == 'created':
                return 'This run already has a Gmail draft. Nothing was created.'
            return ('An earlier attempt was not confirmed. Check Gmail Drafts. If it is not there, '
                    f'delete {run.directory / (DRAFT + ".json")} and resume.')
        try:
            with self.drafts() as drafts:
                identifier = drafts.create(approved['recipient'], approved['subject'], approved['body'])
        except DraftOutcomeUnknown:
            run.write(DRAFT, {'status': 'unknown'})
            raise
        except GmailError:
            run.remove(DRAFT)  # Nothing was created, so a retry is safe.
            raise
        run.write(DRAFT, {'status': 'created', 'draft_id': identifier})
        return 'Saved to Gmail Drafts. Nothing was sent.'
