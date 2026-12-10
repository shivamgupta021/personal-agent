"""The thin workflow through its public interface, with a fake model and fake Google."""

import asyncio
import base64
import json
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from email import message_from_bytes
from email.policy import default
from pathlib import Path
from typing import Any

import httpx2
import pytest
from pydantic_ai.models import Model
from pydantic_ai.models.test import TestModel

from gmail.credentials import Connection
from gmail.errors import DraftOutcomeUnknown, GmailError
from redress.gmail_draft import GmailDrafts
from redress.runs import RunStore
from redress.workflow import ComplaintWorkflow
from redress.writer import Email


class FakeConnection:
    @contextmanager
    def connected(self) -> Iterator[Connection]:
        credentials: Any = type('Credentials', (), {'token': 'test-token'})()
        yield Connection('me@example.com', credentials)

    def validate(self, credentials: object, *, require_compose: bool = False) -> None:
        pass


class Harness:
    def __init__(self, root: Path, *statuses: int) -> None:
        self.statuses = list(statuses or (200,))
        self.requests: list[httpx2.Request] = []
        self.model_sessions = 0
        self.answer = True
        self.workflow = ComplaintWorkflow(RunStore(root), self.model, self.drafts, self.approve)

    @asynccontextmanager
    async def model(self) -> AsyncIterator[Model]:
        self.model_sessions += 1
        yield TestModel(custom_output_args={'subject': 'Refund\nplease', 'body': 'I paid 500 and got nothing.'})

    @contextmanager
    def drafts(self) -> Iterator[GmailDrafts]:
        def respond(request: httpx2.Request) -> httpx2.Response:
            self.requests.append(request)
            return httpx2.Response(self.statuses.pop(0), json={'id': 'draft-1'})
        connection: Any = FakeConnection()
        with httpx2.Client(transport=httpx2.MockTransport(respond)) as http:
            yield GmailDrafts(connection, http)

    def approve(self, recipient: str, email: Email) -> bool:
        return self.answer


def test_approved_email_becomes_one_unsent_draft(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    run = harness.workflow.start('I paid 500 and got nothing.', 'help@shop.example')

    assert 'Nothing was sent' in asyncio.run(harness.workflow.resume(run))
    assert 'already has' in asyncio.run(harness.workflow.resume(run))

    [request] = harness.requests
    assert request.url.path.endswith('/users/me/drafts')
    message = message_from_bytes(base64.urlsafe_b64decode(json.loads(request.content)['message']['raw']), policy=default)
    assert (message['To'], message['Subject']) == ('help@shop.example', 'Refund please')


def test_declined_email_is_kept_and_not_written_again(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    run = harness.workflow.start('Broken kettle.')
    harness.answer = False
    asyncio.run(harness.workflow.resume(run))
    assert not harness.requests

    harness.answer = True
    asyncio.run(harness.workflow.resume(run))
    assert (harness.model_sessions, len(harness.requests)) == (1, 1)


def test_rejected_draft_can_be_retried(tmp_path: Path) -> None:
    harness = Harness(tmp_path, 403, 200)
    run = harness.workflow.start('Broken kettle.')
    with pytest.raises(GmailError):
        asyncio.run(harness.workflow.resume(run))

    assert 'Saved to Gmail' in asyncio.run(harness.workflow.resume(run))
    assert harness.model_sessions == 1


def test_unconfirmed_draft_is_never_retried(tmp_path: Path) -> None:
    harness = Harness(tmp_path, 500)
    run = harness.workflow.start('Broken kettle.')
    with pytest.raises(DraftOutcomeUnknown):
        asyncio.run(harness.workflow.resume(run))

    assert 'not confirmed' in asyncio.run(harness.workflow.resume(run))
    assert len(harness.requests) == 1


@pytest.mark.parametrize('complaint,recipient', [(' ', ''), ('Fine', 'a@b.co, c@d.co')])
def test_bad_input_is_refused(tmp_path: Path, complaint: str, recipient: str) -> None:
    with pytest.raises(ValueError):
        Harness(tmp_path).workflow.start(complaint, recipient)
