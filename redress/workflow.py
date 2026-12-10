"""Code owns the order: complaint, questions, email, your approval, Gmail draft."""

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager, AbstractContextManager
from dataclasses import asdict
import re

from pydantic_ai.models import Model

from gmail.errors import DraftOutcomeUnknown, GmailError
from redress import constants
from redress.gmail_draft import GmailDrafts
from redress.orchestrator import Orchestrator
from redress.runs import Run, RunStore
from redress.writer import Email, EmailWriter

COMPLAINT, QUESTIONS, EMAIL, APPROVAL, DRAFT = '1_complaint', '1_questions', '2_email', '3_approval', '4_draft'


class ComplaintWorkflow:
    def __init__(self, store: RunStore, model: Callable[[], AbstractAsyncContextManager[Model]],
                 drafts: Callable[[], AbstractContextManager[GmailDrafts]],
                 approve: Callable[[str, Email], bool],
                 ask: Callable[[list[str]], str], proceed: Callable[[list[str]], None]) -> None:
        self.store = store
        self.model = model
        self.drafts = drafts
        self.approve = approve
        self.ask = ask
        self.proceed = proceed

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
                async with self.model() as model:
                    email, spend = await EmailWriter(model).write(request['complaint'], follow_up)
                saved = {'email': email.model_dump(), 'spend': asdict(spend)}
                run.write(EMAIL, saved)
            if not self.approve(request['recipient'], Email.model_validate(saved['email'])):
                return 'Not approved. Nothing was saved to Gmail.'
            # The approved copy is what gets drafted, even if earlier files change.
            approved = {'recipient': request['recipient'], **saved['email']}
            run.write(APPROVAL, approved)
        return self.save_draft(run, approved)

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
                answer = self.ask(rounds[-1]['questions']).strip()
                if len(answer) > constants.MAX_COMPLAINT_CHARS:
                    raise ValueError('That answer is too long. Resume the run and shorten it.')
                rounds[-1]['answer'] = answer
                run.write(QUESTIONS, state)
        self.proceed(state['missing'])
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
