"""Code owns the order: questions, research, your plan approval, email, your approval, Gmail draft."""

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import asdict
from pathlib import Path
import re
from typing import Any, Protocol

import httpx2
from pydantic_ai.models import Model

from gmail.constants import HTTP_TIMEOUT_SECONDS
from gmail.errors import DraftOutcomeUnknown, GmailError
from gmail.service import GmailAccount
from redress import constants
from redress.drafting import best, finished, improve
from redress.orchestrator import Orchestrator
from redress.plan import Plan, PlanWriter
from redress.research import ResearchPlanner, Researcher, research_all
from redress.receipts import read_receipts
from redress.runs import Run, RunStore
from redress.tracing import tracing
from redress.web import Web
from redress.writer import Email

COMPLAINT, QUESTIONS, EMAILS, APPROVAL, DRAFT = '1_complaint', '1_questions', '2_emails', '3_approval', '4_draft'
RESEARCH, PLAN = '2_research', '2_plan'


class Customer(Protocol):
    """Everything the workflow needs from the person, whether on a terminal or Telegram."""

    def ask(self, questions: list[str]) -> str: ...
    def ask_receipts(self) -> list[Path]: ...
    def say(self, message: str) -> None: ...
    def review_plan(self, plan: str, can_change: bool) -> str:
        """Return "y" to approve, "" to stop, or the changes wanted."""
    def approve(self, recipient: str, email: Email, warnings: list[str], can_change: bool) -> str:
        """Return "y" to save it as a draft, "" to stop, or what to change."""


class ComplaintWorkflow:
    def __init__(self, store: RunStore, model: Callable[[], AbstractAsyncContextManager[Model]],
                 web: Callable[[], AbstractAsyncContextManager[Web]],
                 gmail: GmailAccount, customer: Customer) -> None:
        self.store = store
        self.model = model
        self.web = web
        self.gmail = gmail
        self.customer = customer
        self.trace_id = ''

    def start(self, complaint: str, recipient: str = '', receipts: list[Path] | None = None) -> Run:
        complaint, recipient, receipts = complaint.strip(), recipient.strip(), receipts or []
        if not complaint or len(complaint) > constants.MAX_COMPLAINT_CHARS:
            raise ValueError(f'Describe the complaint in 1 to {constants.MAX_COMPLAINT_CHARS} characters.')
        if recipient and not re.fullmatch(constants.EMAIL_PATTERN, recipient):
            raise ValueError('Give one email address, or leave it blank.')
        read = read_receipts(receipts)
        run = self.store.create()
        run.write(COMPLAINT, {'complaint': complaint, 'recipient': recipient, 'receipts': read})
        return run

    async def resume(self, run: Run) -> str:
        """Run whatever stages are missing; finished stages are never paid for twice."""
        request = run.read(COMPLAINT)
        if request is None:
            raise LookupError('This run has no complaint saved.')
        with tracing.span('complaint.run', kind='chain', inputs=request, **{
                'langfuse.session.id': run.id, 'langfuse.trace.name': 'complaint'}) as span:
            context = span.get_span_context()
            self.trace_id = format(context.trace_id, '032x') if context.is_valid else ''
            outcome = await self._resume(run, request)
            tracing.output(span, outcome)
            return outcome

    async def _resume(self, run: Run, request: dict[str, Any]) -> str:
        approved = run.read(APPROVAL)
        if approved is None:
            state = run.read(EMAILS)
            if state is None:
                state = await self.prepare(run, request)
                if state is None:
                    return 'Plan not approved. No email was written.'
            approved = await self.agree_email(run, state)
            if approved is None:
                return 'Not approved. Nothing was saved to Gmail.'
            run.write(APPROVAL, approved)
        return self.save_draft(run, approved)

    async def prepare(self, run: Run, request: dict[str, Any]) -> dict[str, Any] | None:
        """Questions, research and the approved plan: everything the email is written from."""
        case = {'complaint': request['complaint'], 'receipts': request.get('receipts', [])}
        with tracing.span('stage.questions', kind='chain', inputs=case) as span:
            case['follow_up'] = await self.gather_details(run, request, case)
            tracing.output(span, case['follow_up'])
        with tracing.span('stage.research', kind='chain', inputs=case) as span:
            findings = await self.research(run, case)
            tracing.output(span, {'questions': (run.read(RESEARCH) or {}).get('questions'), 'findings': findings})
        with tracing.span('stage.plan', kind='chain', inputs=findings) as span:
            plan = await self.agree_plan(run, case, request['recipient'], findings)
            span.set_attribute('plan.approved', plan is not None)
            state = run.read(PLAN) or {}
            tracing.output(span, {'versions': state.get('versions'), 'changes': state.get('changes'),
                                  'approved': plan is not None})
        if plan is None:
            return None
        used = {i for ground in plan.grounds for i in ground.finding_ids}
        state = {'material': {'case': case,
                              'plan': plan.model_dump(include={'situation', 'ask_for', 'grounds'}),
                              'sources': [f for f in findings if f['id'] in used]},
                 'plan_changes': (run.read(PLAN) or {}).get('changes', []),
                 'recipient': (run.read(PLAN) or {}).get('recipient') or request['recipient'] or plan.send_to,
                 'rounds': [{'feedback': '', 'attempts': []}], 'spend': []}
        run.write(EMAILS, state)
        return state

    async def agree_email(self, run: Run, state: dict[str, Any]) -> dict[str, str] | None:
        """Show the reviewed email until you accept it, stop, or run out of feedback rounds."""
        while True:
            rounds, material = state['rounds'], state['material']
            current = rounds[-1]
            if not finished(current['attempts']):
                with tracing.span('stage.email', kind='chain',
                        inputs={**material, 'feedback': current['feedback']}) as span:
                    # What a figure may come from: never the model's own plan wording.
                    case = material['case']
                    evidence = '\n'.join([case['complaint'], *(r['text'] for r in case['receipts']),
                        *(item['answer'] for item in case['follow_up']), *state['plan_changes'],
                        *(item['feedback'] for item in rounds),
                        *(text for s in material['sources'] for text in (s['quote'], s['url']))])
                    previous = best(rounds[-2]['attempts'])['email'] if len(rounds) > 1 else None
                    async with self.model() as model:
                        await improve(model, material, evidence, current['feedback'], previous,
                                      current['attempts'], state['spend'], lambda: run.write(EMAILS, state))
                    span.set_attribute('email.versions', len(current['attempts']))
                    tracing.output(span, current['attempts'])
            chosen = best(current['attempts'])
            warnings = list(chosen['fact_problems'])
            if chosen['review']['score'] < constants.PASSING_SCORE:
                warnings += chosen['review']['problems']
            can_change = len(rounds) <= constants.MAX_FEEDBACK_ROUNDS
            reply = self.customer.approve(state['recipient'], Email.model_validate(chosen['email']),
                                          warnings, can_change).strip()
            if reply.casefold() == 'y':
                # The approved copy is what gets drafted, even if earlier files change.
                return {'recipient': state['recipient'], **chosen['email']}
            if not reply or not can_change:
                return None
            if len(reply) > constants.MAX_COMPLAINT_CHARS:
                raise ValueError('That is too long. Resume the run and shorten it.')
            rounds.append({'feedback': reply, 'attempts': []})
            run.write(EMAILS, state)

    async def research(self, run: Run, case: dict[str, Any]) -> list[dict[str, Any]]:
        """Return the checked findings, numbered so the plan can cite them."""
        state = run.read(RESEARCH)
        if state is None:
            async with self.model() as model:
                private = '\n'.join([case['complaint'], *(r['text'] for r in case['receipts']),
                                     *(item['answer'] for item in case['follow_up'])])
                planned, spend = await ResearchPlanner(model).run(case, deps=private)
            questions = planned.research_questions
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
                # Nothing to show for this attempt: no web at all, or every researcher failed.
                if waiting and (not web.successes or len(failed) == len(waiting)):
                    # Forget these empty answers so a resume researches again.
                    for question in waiting:
                        state['answers'].pop(question, None)
                    run.write(RESEARCH, state)
                    raise RuntimeError('Research failed. Check your connection, TAVILY_API_KEY and model usage, then resume.')
            state['complete'] = True
            run.write(RESEARCH, state)
            if failed:
                self.customer.say(f'{len(failed)} research question(s) failed and are left out.')
        found = [f for q in state['questions'] for f in state['answers'].get(q, {}).get('findings', [])]
        return [{'id': number, **finding} for number, finding in enumerate(found, 1)]

    async def agree_plan(self, run: Run, case: dict[str, Any], recipient: str,
                         findings: list[dict[str, Any]]) -> Plan | None:
        """Show the plan until you approve it, stop, or run out of changes."""
        state = run.read(PLAN) or {'versions': [], 'changes': [], 'approved': False, 'spend': []}
        while True:
            versions, changes = state['versions'], state['changes']
            if len(versions) == len(changes):  # A first plan, or a change not yet applied.
                async with self.model() as model:
                    plan, spend = await PlanWriter(model).run({
                        **case, 'findings': findings,
                        'previous_plan': versions[-1] if versions else None, 'changes': changes})
                versions.append(plan.model_dump())
                state['spend'].append(asdict(spend))
                run.write(PLAN, state)
            plan = Plan.model_validate(versions[-1])
            if state['approved']:
                return plan
            can_change = len(changes) < constants.MAX_PLAN_CHANGES
            shown = plan.render(findings, state.get('recipient') or recipient)
            reply = self.customer.review_plan(shown, can_change).strip()
            if not reply:
                return None
            if reply.casefold() == 'y':
                state['approved'] = True
            elif re.fullmatch(constants.EMAIL_PATTERN, reply):  # Where to send it; the plan stands.
                state['recipient'] = reply
            elif can_change:
                if len(reply) > constants.MAX_COMPLAINT_CHARS:
                    raise ValueError('That is too long. Resume the run and shorten it.')
                changes.append(reply)
            else:
                return None
            run.write(PLAN, state)

    async def gather_details(self, run: Run, request: dict[str, Any],
                             case: dict[str, Any]) -> list[dict[str, object]]:
        """Ask until the orchestrator has enough or the round limit is reached."""
        state = run.read(QUESTIONS) or {'rounds': [], 'ready': False, 'missing': [], 'spend': [],
                                        'receipt_asked': bool(case['receipts'])}
        rounds = state['rounds']
        while not state['ready']:
            if not rounds or rounds[-1]['answer'] is not None:
                can_ask = len(rounds) < constants.MAX_QUESTION_ROUNDS
                # The session closes before waiting on you, so nothing is held open.
                async with self.model() as model:
                    decision, spend = await Orchestrator(model).run({**case, 'follow_up': rounds, 'can_ask': can_ask})
                state['spend'].append(asdict(spend))
                state['missing'] = decision.missing
                if decision.receipt_helps and not state.get('receipt_asked'):
                    receipts = self.ask_for_receipts()
                    state['receipt_asked'] = True
                    if receipts:  # Decide again, so nothing the receipt shows is asked.
                        case['receipts'] = request['receipts'] = receipts
                        run.write(COMPLAINT, request)
                        run.write(QUESTIONS, state)
                        continue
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

    def ask_for_receipts(self) -> list[dict[str, str]]:
        while True:
            try:
                receipts = read_receipts(self.customer.ask_receipts())
                if receipts:
                    self.customer.say('Read ' + ', '.join(r['name'] for r in receipts) + '.')
                return receipts
            except (ValueError, OSError) as error:
                self.customer.say(f'{error}\nTry again, or press Enter to skip.')

    def save_draft(self, run: Run, approved: dict[str, str]) -> str:
        if not run.claim(DRAFT, {'status': 'attempting'}):
            previous = run.read(DRAFT) or {}
            if previous.get('status') == 'created':
                return 'This run already has a Gmail draft. Nothing was created.'
            return ('An earlier attempt was not confirmed. Check Gmail Drafts. If it is not there, '
                    f'delete {run.directory / (DRAFT + ".json")} and resume.')
        try:
            with tracing.span('gmail.create_draft', kind='tool', inputs=approved), \
                    httpx2.Client(timeout=HTTP_TIMEOUT_SECONDS) as http:
                identifier = self.gmail.create_draft(
                    http, approved['recipient'], approved['subject'], approved['body'])
        except DraftOutcomeUnknown:
            run.write(DRAFT, {'status': 'unknown'})
            raise
        except GmailError:
            run.remove(DRAFT)  # Nothing was created, so a retry is safe.
            raise
        run.write(DRAFT, {'status': 'created', 'draft_id': identifier})
        return 'Saved to Gmail Drafts. Nothing was sent.'
