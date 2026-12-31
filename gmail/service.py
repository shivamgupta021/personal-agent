"""One Gmail account: sign in once, keep the token in the Mac Keychain, create drafts.

There is deliberately no way to send here.
"""

import base64
import json
from email.message import EmailMessage
from email.policy import SMTP
from functools import partial
from pathlib import Path

import httpx2
import requests
from google.auth.exceptions import GoogleAuthError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from keyring.backends.macOS import Keyring
from keyring.errors import KeyringError

from gmail import constants
from gmail.errors import DraftOutcomeUnknown, GmailError

RECONNECT = 'Run: uv run python account.py gmail-connect'


class GmailAccount:
    def __init__(self, name: str) -> None:
        self.name = name  # The Keychain entry this checkout's sign-in is filed under.
        self.keychain = Keyring()

    def connect(self, client_file: Path) -> str:
        try:
            flow = InstalledAppFlow.from_client_secrets_file(
                str(client_file), scopes=list(constants.SCOPES), autogenerate_code_verifier=True)
            credentials = flow.run_local_server(port=0, timeout_seconds=constants.CONSENT_TIMEOUT_SECONDS,
                                                prompt='consent')
        except Exception:
            raise GmailError('Google sign-in did not finish. Check the OAuth file and try again.') from None
        if not credentials.refresh_token:
            raise GmailError('Google gave no lasting access. ' + RECONNECT)
        email = self._address(credentials.token)
        self._save(email, credentials)
        return f'Connected Gmail: {email}.'

    def status(self) -> str:
        if self._saved() is None:
            return 'Gmail is not connected.'
        email, _ = self._session()
        return f'Gmail connected: {email}.'

    def disconnect(self) -> str:
        saved = self._saved()
        if saved is None:
            return 'Gmail is not connected.'
        credentials = Credentials.from_authorized_user_info(json.loads(saved['credentials']))
        try:
            revoked = requests.post(constants.REVOKE_URL, data={'token': credentials.refresh_token},
                                    timeout=constants.HTTP_TIMEOUT_SECONDS).status_code == 200
        except requests.RequestException:
            revoked = False
        try:
            self.keychain.delete_password(constants.KEYCHAIN_SERVICE, self.name)
        except KeyringError:
            raise GmailError('The Keychain entry could not be removed. Unlock Keychain and retry.') from None
        if revoked:
            return 'Gmail disconnected. Drafts were not deleted.'
        return 'Removed from this Mac, but Google did not confirm. Remove the app in your Google account.'

    def create_draft(self, http: httpx2.Client, recipient: str, subject: str, body: str) -> str:
        """Return the draft ID. DraftOutcomeUnknown means Google may already have it."""
        email, token = self._session()
        message = EmailMessage(policy=SMTP)
        message['From'], message['Subject'] = email, subject
        if recipient:
            message['To'] = recipient
        message.set_content(body)
        raw = base64.urlsafe_b64encode(message.as_bytes()).decode()
        unknown = DraftOutcomeUnknown('Google did not confirm the draft. Check Gmail Drafts before trying again.')
        try:
            response = http.post(constants.API_URL + '/drafts', json={'message': {'raw': raw}},
                                 headers={'Authorization': f'Bearer {token}'}, follow_redirects=False)
        except httpx2.HTTPError:
            raise unknown from None
        if response.status_code >= 500 or response.status_code in (408, 429):
            raise unknown
        if response.status_code not in (200, 201):
            raise GmailError('Google rejected the draft. ' + RECONNECT)
        try:
            identifier = response.json()['id']
        except (ValueError, KeyError, TypeError):
            raise unknown from None
        if not isinstance(identifier, str) or not identifier:
            raise unknown
        return identifier

    def _session(self) -> tuple[str, str]:
        """The connected address and a usable access token, refreshed if it expired."""
        saved = self._saved()
        if saved is None:
            raise GmailError('Gmail is not connected. ' + RECONNECT)
        credentials = Credentials.from_authorized_user_info(json.loads(saved['credentials']))
        if not credentials.valid:
            try:
                credentials.refresh(partial(Request(), timeout=constants.HTTP_TIMEOUT_SECONDS))
            except GoogleAuthError:
                raise GmailError('Google did not renew the Gmail sign-in. ' + RECONNECT) from None
            self._save(saved['email'], credentials)
        return saved['email'], credentials.token

    def _address(self, token: str) -> str:
        try:
            response = requests.get(constants.PROFILE_URL, headers={'Authorization': f'Bearer {token}'},
                                    timeout=constants.HTTP_TIMEOUT_SECONDS)
            response.raise_for_status()
            return str(response.json()['emailAddress'])
        except (requests.RequestException, ValueError, KeyError):
            raise GmailError('Connected, but Gmail did not answer. Check the Gmail API is enabled.') from None

    def _saved(self) -> dict[str, str] | None:
        try:
            raw = self.keychain.get_password(constants.KEYCHAIN_SERVICE, self.name)
        except KeyringError:
            raise GmailError('Keychain could not be read. Unlock it and retry.') from None
        return json.loads(raw) if raw else None

    def _save(self, email: str, credentials: Credentials) -> None:
        try:
            self.keychain.set_password(constants.KEYCHAIN_SERVICE, self.name,
                                       json.dumps({'email': email, 'credentials': credentials.to_json()}))
        except KeyringError:
            raise GmailError('Keychain could not be written. Unlock it and retry.') from None
