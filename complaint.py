"""Command line entry: turn a complaint into an approved, unsent Gmail draft."""

import argparse
import asyncio
import hashlib
import os
import readline  # noqa: F401  # Arrow keys, and lines longer than the terminal limit.
import shlex
import sys
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path

import httpx2
from dotenv import load_dotenv

from gmail.client import GoogleClient
from gmail.constants import HTTP_TIMEOUT_SECONDS
from gmail.credentials import KeychainStore
from gmail.errors import GmailError
from gmail.service import GmailService
from redress.gmail_draft import GmailDrafts
from redress.runs import Run, RunStore
from redress.terminal import SKIP, Terminal, ask_complaint, ask_recipient, read_answer
from redress.tracing import tracing
from redress.web import Web
from redress.workflow import EMAILS, PLAN, QUESTIONS, RESEARCH, ComplaintWorkflow
from subscriptions.service import SubscriptionService

ROOT = Path(__file__).resolve().parent


@contextmanager
def gmail_drafts() -> Iterator[GmailDrafts]:
    owner = os.getenv('TELEGRAM_OWNER_ID', '')
    if not owner.isdigit():
        raise GmailError('Set TELEGRAM_OWNER_ID in .env; the saved Gmail connection is filed under it.')
    # Same location as the old application, so an existing connection keeps working.
    directory = ROOT / '.local' / 'gmail' / owner
    account = hashlib.sha256(str(ROOT).encode()).hexdigest()[:16] + ':' + owner
    service = GmailService(KeychainStore(directory, account), GoogleClient(), directory)
    with httpx2.Client(timeout=HTTP_TIMEOUT_SECONDS) as http:
        yield GmailDrafts(service, http)


@asynccontextmanager
async def web() -> AsyncIterator[Web]:
    key = os.getenv('FIRECRAWL_API_KEY', '')
    async with httpx2.AsyncClient(base_url=os.getenv('FIRECRAWL_BASE_URL', 'http://127.0.0.1:3002'),
                                  headers={'Authorization': f'Bearer {key}'} if key else {},
                                  follow_redirects=False) as client:
        yield Web(client)


def print_spend(run: Run) -> None:
    spends = [spend for stage in (QUESTIONS, RESEARCH, PLAN, EMAILS) for spend in (run.read(stage) or {}).get('spend', [])]
    if not spends:
        return
    costs = [spend['cost_usd'] for spend in spends]
    cost = 'unknown' if None in costs else f'${sum(costs):.4f}'
    print(f'Model requests: {sum(s["requests"] for s in spends)}. Tokens: {sum(s["input_tokens"] for s in spends)} in, '
          f'{sum(s["output_tokens"] for s in spends)} out. Estimated cost: {cost}.')


def new_run(workflow: ComplaintWorkflow, options: argparse.Namespace) -> Run:
    """Ask for whatever the options did not give, and ask again about a bad file."""
    complaint = options.file.read_text() if options.file else ask_complaint()
    recipient = options.to if options.to is not None else ask_recipient()
    if options.receipt is not None:
        return workflow.start(complaint, recipient, options.receipt)
    print('\nAny receipt or invoice? Drag the file here, or press Enter to skip.')
    while True:
        typed = read_answer()
        try:
            paths = [] if typed.casefold() in SKIP else [Path(part) for part in shlex.split(typed)]
            return workflow.start(complaint, recipient, paths)
        except (ValueError, OSError) as error:
            print(f'{error}\nTry again, or press Enter to skip.')


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--file', type=Path, help='read the complaint from a text file')
    parser.add_argument('--to', help="the company's email address; otherwise research looks for one")
    parser.add_argument('--receipt', type=Path, action='append', help='a receipt file; repeat for more')
    parser.add_argument('--resume', metavar='RUN_ID', help='continue an earlier run')
    options = parser.parse_args()
    load_dotenv(ROOT / '.env', override=False)
    os.environ.setdefault('PYDANTIC_AI_NO_BANNER', '1')
    if not tracing.configure():
        print('Tracing is off: set the two Langfuse keys in .env to turn it on.')
    elif not tracing.capture:
        print('Tracing is on without content. To record prompts and emails in your local Langfuse, set '
              'LANGFUSE_CAPTURE_CONTENT=true and LANGFUSE_CAPTURE_PRIVATE_CONTENT=true.')
    subscription = SubscriptionService(ROOT / '.local' / 'chatgpt')
    store = RunStore(ROOT / '.local' / 'runs')
    workflow = ComplaintWorkflow(store, subscription.model, web, gmail_drafts, Terminal())
    run = store.open(options.resume) if options.resume else new_run(workflow, options)
    print(f'Run {run.id}. To continue later: uv run python complaint.py --resume {run.id}')
    try:
        print(await workflow.resume(run))
    finally:
        print_spend(run)
        base = os.getenv('TELEGRAM_TRACE_BASE_URL', '').rstrip('/')
        if workflow.trace_id and tracing.provider:
            print(f'Trace: {base}/{workflow.trace_id}' if base else f'Trace id: {workflow.trace_id}')
        tracing.close()


if __name__ == '__main__':
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, EOFError):
        sys.exit('\nStopped.')
    except (GmailError, ValueError, LookupError, RuntimeError, OSError) as error:
        sys.exit(str(error))
    except Exception as error:
        sys.exit(f'The run failed ({type(error).__name__}). Finished stages are saved; resume it.')
