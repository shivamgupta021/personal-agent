"""Where the saved sign-ins live. Gmail and ChatGPT, both local to this machine."""

import hashlib
import os
from pathlib import Path

from gmail.client import GoogleClient
from gmail.credentials import KeychainStore
from gmail.errors import GmailError
from gmail.service import GmailService
from subscriptions.service import SubscriptionService

ROOT = Path(__file__).resolve().parents[1]


def gmail_connection() -> GmailService:
    owner = os.getenv('TELEGRAM_OWNER_ID', '')
    if not owner.isdigit():
        raise GmailError('Set TELEGRAM_OWNER_ID in .env; the saved Gmail connection is filed under it.')
    directory = ROOT / '.local' / 'gmail' / owner
    account = hashlib.sha256(str(ROOT).encode()).hexdigest()[:16] + ':' + owner
    return GmailService(KeychainStore(directory, account), GoogleClient(), directory)


def subscription() -> SubscriptionService:
    return SubscriptionService(ROOT / '.local' / 'chatgpt')
