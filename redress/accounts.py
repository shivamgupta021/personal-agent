"""Where the saved sign-ins live. Gmail and ChatGPT, both local to this machine."""

import hashlib
from pathlib import Path

from gmail.service import GmailAccount
from subscriptions.service import SubscriptionService

ROOT = Path(__file__).resolve().parents[1]


def gmail_account() -> GmailAccount:
    return GmailAccount(hashlib.sha256(str(ROOT).encode()).hexdigest()[:16])


def subscription() -> SubscriptionService:
    return SubscriptionService(ROOT / '.local' / 'chatgpt')
