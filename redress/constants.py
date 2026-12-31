"""Every limit for the complaint workflow."""
from typing import Final


MAX_COMPLAINT_CHARS = 8_000
MAX_SUBJECT_CHARS = 200
MAX_BODY_CHARS = 6_000
MAX_OUTPUT_TOKENS = 2_000
VALIDATION_RETRIES = 1
REQUEST_LIMIT = 2
MODEL_TIMEOUT_SECONDS = 60.0

MAX_QUESTION_ROUNDS = 2
MAX_QUESTIONS_PER_ROUND = 5
MAX_MISSING_ITEMS = 6

MIN_RESEARCH_QUESTIONS = 2
MAX_RESEARCH_QUESTIONS = 3
SITE_FAILURES = 2  # After this many unreadable pages, a site is left alone.
MAX_WEB_CALLS = 8  # Per researcher; after this its tools only say "answer now".
RESEARCH_REQUEST_LIMIT = 12
RESEARCH_TIMEOUT_SECONDS = 180.0
RESEARCH_OUTPUT_TOKENS = 2_500
MAX_FINDINGS_PER_QUESTION = 5
MIN_QUOTE_CHARS = 20
MAX_CLAIM_CHARS = 500
SUMMARY_CLAIM = 'Search summary only, page not opened: '
SEARCH_RESULTS = 5
PAGE_CHARS = 20_000
TAVILY_URL = 'https://api.tavily.com'
MIN_PAGE_CHARS = 1_000  # Shorter is usually an error line or only a menu.
WEB_TIMEOUT_SECONDS = 45.0

MAX_PLAN_CHANGES = 3

MAX_RECEIPTS = 3
MAX_RECEIPT_BYTES = 5 * 1024 * 1024
MAX_RECEIPT_PAGES = 5
MAX_RECEIPT_CHARS = 6_000
EXTRACT_TIMEOUT_SECONDS = 60

PASSING_SCORE = 8
MAX_REVISIONS = 2  # Per round, after the first version.
MAX_FEEDBACK_ROUNDS = 3

# Ask for a summary of the model's reasoning, so a trace shows why it did something.
REASONING_SUMMARY: Final = 'detailed'

# A code right after one of these words is the customer's own, never a product model.
REFERENCE_LABEL = (r'\b(?:order|booking|invoice|pnr|reference|ref|ticket|transaction|serial|account)'
                   r'(?:\s*(?:no|number|id|code))?\.?\s*(?:is\s+)?[:#-]*\s*')
EMAIL_PATTERN = r'[^\s@<>,;]+@[^\s@<>,;]+\.[^\s@<>,;]+'
