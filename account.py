"""Sign in to the two services the assistant uses, or check and remove a sign-in."""

import argparse
import asyncio
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

from gmail.errors import GmailError
from redress.accounts import ROOT, gmail_connection, subscription


def run(options: argparse.Namespace) -> str:
    if options.command == 'chatgpt-login':
        asyncio.run(subscription().login())
        return ''
    if options.command == 'chatgpt-models':
        return '\n'.join(asyncio.run(subscription().list_models()))
    service = gmail_connection()
    if options.command == 'gmail-status':
        return service.status()
    if options.command == 'gmail-disconnect':
        return service.disconnect()
    client_file = os.getenv('GMAIL_CLIENT_FILE', '')
    if not client_file:
        raise GmailError('Set GMAIL_CLIENT_FILE in .env to your Google Desktop OAuth JSON file.')
    return service.connect(ROOT / Path(client_file).expanduser(), options.email,
                           replace_account=options.replace_account, compose=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    for name in ('chatgpt-login', 'chatgpt-models', 'gmail-status', 'gmail-disconnect'):
        commands.add_parser(name)
    connect = commands.add_parser('gmail-connect')
    connect.add_argument('--email', required=True, help='the Gmail account you expect to connect')
    connect.add_argument('--replace-account', action='store_true')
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
