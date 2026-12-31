"""Create one unsent Gmail draft. This module deliberately has no way to send."""

import base64
from email.message import EmailMessage
from email.policy import SMTP

import httpx2

from gmail.constants import API_URL
from gmail.errors import DraftOutcomeUnknown, GmailError
from gmail.service import GmailService


class GmailDrafts:
    def __init__(self, connection: GmailService, http: httpx2.Client) -> None:
        self.connection = connection
        self.http = http

    def create(self, recipient: str, subject: str, body: str) -> str:
        """Return the draft ID. DraftOutcomeUnknown means Google may already have it."""
        with self.connection.connected() as connection:
            self.connection.validate(connection.credentials, require_compose=True)
            message = EmailMessage(policy=SMTP)
            message['From'], message['Subject'] = connection.email, subject
            if recipient:
                message['To'] = recipient
            message.set_content(body)
            raw = base64.urlsafe_b64encode(message.as_bytes()).decode()
            unknown = DraftOutcomeUnknown('Google did not confirm the draft. Check Gmail Drafts before trying again.')
            try:
                response = self.http.post(API_URL + '/drafts', json={'message': {'raw': raw}},
                    headers={'Authorization': f'Bearer {connection.credentials.token}'}, follow_redirects=False)
                if response.status_code >= 500 or response.status_code in (408, 429):
                    raise unknown
                if response.status_code not in (200, 201):
                    raise GmailError('Google rejected the draft. Check the Gmail connection and its permissions.')
                identifier = response.json()['id']
            except GmailError:
                raise
            except Exception:
                raise unknown from None
            if not isinstance(identifier, str) or not identifier:
                raise unknown
            return identifier
