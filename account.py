"""Sign in to the two services the assistant uses, or check and remove a sign-in."""

import argparse
import asyncio
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

from gmail.errors import GmailError
from redress.accounts import ROOT, gmail_account, subscription


def run(options: argparse.Namespace) -> str:
    if options.command == 'chatgpt-login':
        asyncio.run(subscription().login())
        return ''
    if options.command == 'chatgpt-models':
        return '\n'.join(asyncio.run(subscription().list_models()))
    account = gmail_account()
    if options.command == 'gmail-status':
        return account.status()
    if options.command == 'gmail-disconnect':
        return account.disconnect()
    client_file = os.getenv('GMAIL_CLIENT_FILE', '')
    if not client_file:
        raise GmailError('Set GMAIL_CLIENT_FILE in .env to your Google Desktop OAuth JSON file.')
    return account.connect(ROOT / Path(client_file).expanduser())


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    for name in ('chatgpt-login', 'chatgpt-models', 'gmail-connect', 'gmail-status', 'gmail-disconnect'):
        commands.add_parser(name)
    options = parser.parse_args()
    load_dotenv(ROOT / '.env', override=False)
    print(run(options))


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        sys.exit('\nStopped.')
    except (GmailError, RuntimeError, OSError) as error:
        sys.exit(str(error))
