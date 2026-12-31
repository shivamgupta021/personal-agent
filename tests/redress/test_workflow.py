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
from pydantic_ai.messages import ModelMessage, ModelResponse, ToolCallPart
from pydantic_ai.models import Model
from pydantic_ai.models.function import AgentInfo, FunctionModel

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
        self.questions: list[list[str]] = []  # What the orchestrator wants to ask, call by call.
        self.asked: list[list[str]] = []
        self.replies: list[str] = []
        self.written_from: dict[str, Any] = {}
        self.workflow = ComplaintWorkflow(RunStore(root), self.model, self.drafts, self.approve,
                                          self.ask, lambda missing: None)

    @asynccontextmanager
    async def model(self) -> AsyncIterator[Model]:
        self.model_sessions += 1
        yield FunctionModel(self.reply)

    def reply(self, messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        tool = info.output_tools[0]
        if 'questions' in tool.parameters_json_schema['properties']:
            output: dict[str, Any] = {'questions': self.questions.pop(0) if self.questions else []}
        else:
            self.written_from = json.loads(str(messages[0].parts[-1].content))  # type: ignore[union-attr]
            output = {'subject': 'Refund\nplease', 'body': 'I paid 500 and got nothing.'}
        return ModelResponse(parts=[ToolCallPart(tool.name, output)])

    def ask(self, questions: list[str]) -> str:
        self.asked.append(questions)
        if not self.replies:
            raise KeyboardInterrupt
        return self.replies.pop(0)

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
    assert (harness.model_sessions, len(harness.requests)) == (2, 1)


def test_rejected_draft_can_be_retried(tmp_path: Path) -> None:
    harness = Harness(tmp_path, 403, 200)
    run = harness.workflow.start('Broken kettle.')
    with pytest.raises(GmailError):
        asyncio.run(harness.workflow.resume(run))

    assert 'Saved to Gmail' in asyncio.run(harness.workflow.resume(run))
    assert harness.model_sessions == 2


def test_unconfirmed_draft_is_never_retried(tmp_path: Path) -> None:
    harness = Harness(tmp_path, 500)
    run = harness.workflow.start('Broken kettle.')
    with pytest.raises(DraftOutcomeUnknown):
        asyncio.run(harness.workflow.resume(run))

    assert 'not confirmed' in asyncio.run(harness.workflow.resume(run))
    assert len(harness.requests) == 1


def test_answers_reach_the_writer_and_rounds_are_capped(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    harness.questions = [['Which airline?'], ['How much?'], ['Anything else?']]
    harness.replies = ['Acme Air', '500']

    asyncio.run(harness.workflow.resume(harness.workflow.start('Flight cancelled.')))

    assert harness.asked == [['Which airline?'], ['How much?']]
    assert [item['answer'] for item in harness.written_from['follow_up']] == ['Acme Air', '500']


def test_stopping_at_a_question_resumes_without_asking_the_model_again(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    harness.questions = [['Which airline?']]
    run = harness.workflow.start('Flight cancelled.')
    with pytest.raises(KeyboardInterrupt):
        asyncio.run(harness.workflow.resume(run))
    assert harness.model_sessions == 1

    harness.replies = ['Acme Air']
    asyncio.run(harness.workflow.resume(run))

    assert harness.asked == [['Which airline?'], ['Which airline?']]
    assert harness.model_sessions == 3


@pytest.mark.parametrize('complaint,recipient', [(' ', ''), ('Fine', 'a@b.co, c@d.co')])
def test_bad_input_is_refused(tmp_path: Path, complaint: str, recipient: str) -> None:
    with pytest.raises(ValueError):
        Harness(tmp_path).workflow.start(complaint, recipient)
