"""Command line entry: turn a complaint into an approved, unsent Gmail draft."""

import argparse
import asyncio
import hashlib
import os
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import httpx2
from dotenv import load_dotenv

from gmail.client import GoogleClient
from gmail.constants import HTTP_TIMEOUT_SECONDS
from gmail.credentials import KeychainStore
from gmail.errors import GmailError
from gmail.service import GmailService
from redress.gmail_draft import GmailDrafts
from redress.runs import RunStore
from redress.workflow import EMAIL, ComplaintWorkflow
from redress.writer import Email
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


def approve(recipient: str, email: Email) -> bool:
    print(f'\nTo: {recipient or "(add it in Gmail)"}\nSubject: {email.subject}\n\n{email.body}\n')
    return input('Save this as a Gmail draft? [y/N] ').strip().lower() == 'y'


def read_complaint() -> str:
    print('Describe the complaint. Finish with a line containing only a full stop.')
    return '\n'.join(iter(input, '.'))


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--file', type=Path, help='read the complaint from a text file')
    parser.add_argument('--to', help="the company's email address")
    parser.add_argument('--resume', metavar='RUN_ID', help='continue an earlier run')
    options = parser.parse_args()
    load_dotenv(ROOT / '.env', override=False)
    os.environ.setdefault('PYDANTIC_AI_NO_BANNER', '1')
    subscription = SubscriptionService(ROOT / '.local' / 'chatgpt')
    store = RunStore(ROOT / '.local' / 'runs')
    workflow = ComplaintWorkflow(store, subscription.model, gmail_drafts, approve)
    if options.resume:
        run = store.open(options.resume)
    else:
        complaint = options.file.read_text() if options.file else read_complaint()
        recipient = options.to if options.to is not None else input("Company's email (Enter to skip): ")
        run = workflow.start(complaint, recipient)
    print(f'Run {run.id}. To continue later: uv run python complaint.py --resume {run.id}')
    try:
        print(await workflow.resume(run))
    finally:
        saved = run.read(EMAIL)
        if saved:
            spend = saved['spend']
            cost = 'unknown' if spend['cost_usd'] is None else f'${spend["cost_usd"]:.4f}'
            print(f'Tokens: {spend["input_tokens"]} in, {spend["output_tokens"]} out ({spend["model"]}). '
                  f'Estimated cost: {cost}.')


if __name__ == '__main__':
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, EOFError):
        sys.exit('\nStopped.')
    except (GmailError, ValueError, LookupError, RuntimeError, OSError) as error:
        sys.exit(str(error))
    except Exception as error:
        sys.exit(f'The run failed ({type(error).__name__}). Finished stages are saved; resume it.')
