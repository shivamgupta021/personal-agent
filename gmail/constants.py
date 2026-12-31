# Compose is enough to create drafts and to read the account's own address.
SCOPES = ('https://www.googleapis.com/auth/gmail.compose',)
HTTP_TIMEOUT_SECONDS = 20
CONSENT_TIMEOUT_SECONDS = 180
API_URL = 'https://gmail.googleapis.com/gmail/v1/users/me'
PROFILE_URL = API_URL + '/profile'
REVOKE_URL = 'https://oauth2.googleapis.com/revoke'
KEYCHAIN_SERVICE = 'personal-agent.gmail'
