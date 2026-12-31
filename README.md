# Personal Agent

Describe a complaint about a company. The assistant asks for what is missing,
researches your options, shows you a plan, writes the email and saves it as a
**Gmail draft**. It never sends anything.

It is a command-line app for one person on macOS. A Telegram interface is not
built yet.

## How it works

```text
You: complaint + receipts
 │
 ▼
Orchestrator ──► asks questions (at most 2 rounds)
        │        (asks for a receipt first, when one would help)
 │
 ▼
Research planner ──► 2-3 questions ──► researchers, in parallel
 │
 ▼
Plan writer ──► you approve or change it (at most 3 changes)
 │
 ▼
Email writer ──► fact check (code) ──► evaluator ──► revise (at most 2)
 │
 ▼
You approve or give feedback (at most 3 rounds) ──► Gmail draft
```

Code decides the order of steps. Only the researchers choose their own next
move, within a fixed number of web calls. Every stage is saved under
`.local/runs/<run id>/`, so a run can be resumed.

| Path | What it holds |
| --- | --- |
| `complaint.py` | The command you run |
| `account.py` | ChatGPT and Gmail sign-ins |
| `redress/` | The workflow, agents, web tools and checks |
| `redress/prompts/` | Every agent's instructions |
| `redress/constants.py` | Every limit |
| `gmail/`, `subscriptions/` | Saved sign-ins |

## Setup

You need Python 3.12+, [uv](https://docs.astral.sh/uv/), a ChatGPT
subscription, Google Chrome, Node.js, and a [Tavily](https://tavily.com) API
key (`TAVILY_API_KEY` in `.env`).

```sh
brew install poppler tesseract   # to read receipts
npm install -g agent-browser     # to read web pages
uv sync
cp .env.example .env
uv run python account.py chatgpt-login
```

For Gmail, enable the Gmail API in Google Cloud, create a **Desktop app** OAuth
client, set `GMAIL_CLIENT_FILE` in `.env` to its JSON file and
`TELEGRAM_OWNER_ID` to any number (the saved sign-in is filed under it), then:

```sh
uv run python account.py gmail-connect --email you@example.com
```

## Use

```sh
uv run python complaint.py
uv run python complaint.py --receipt invoice.pdf --to support@company.example
uv run python complaint.py --resume RUN_ID
```

## Web access

| Job | Done by |
| --- | --- |
| Read a page | [agent-browser](https://agent-browser.dev), a hidden Chrome on your machine |
| Search, and read a page the browser could not | Tavily |

Search queries, and the addresses of pages the browser could not read, are sent
to Tavily.

## Traces

With Langfuse keys in `.env`, each run is one trace. Prompts, replies, receipts
and emails are recorded only if both `LANGFUSE_CAPTURE_CONTENT` and
`LANGFUSE_CAPTURE_PRIVATE_CONTENT` are `true`.

## Limits

- Some company and government sites block automated reading. The assistant does
  not try to get around that. It may rely on a search engine's summary, and says
  so. Check the links before you rely on a claim.
- It is not legal advice.
