# Both scopes are what an existing connection was granted; changing them forces a new consent.
SCOPES = ('https://www.googleapis.com/auth/gmail.readonly', 'https://www.googleapis.com/auth/gmail.compose')
HTTP_TIMEOUT_SECONDS = 20
CONSENT_TIMEOUT_SECONDS = 180
API_URL = 'https://gmail.googleapis.com/gmail/v1/users/me'
PROFILE_URL = API_URL + '/profile'
TOKEN_URL = 'https://oauth2.googleapis.com/token'
REVOKE_URL = 'https://oauth2.googleapis.com/revoke'
AUTH_URLS = ('https://accounts.google.com/o/oauth2/auth', 'https://accounts.google.com/o/oauth2/v2/auth')
KEYCHAIN_SERVICE = 'personal-agent.gmail'
