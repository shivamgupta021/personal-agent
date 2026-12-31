"""The command-line conversation. One press of Enter sends what you typed."""

import os
import re
import select
import sys
import termios

from redress import constants
from redress.writer import Email

YES = ('y', 'yes')
STOP = ('stop', 'q', 'quit')
SKIP = ('', 'n', 'no', 'none', 'skip', 'idk', "don't know", 'dont know', 'not sure')


def read_answer(prompt: str = '> ') -> str:
    """Read like any terminal program, but keep a pasted block of lines together."""
    first = input(prompt)
    rest = _pasted_rest() if sys.stdin.isatty() else []
    return '\n'.join([first, *rest]).strip()


def _pasted_rest() -> list[str]:
    """Take what a paste left waiting, including a last line that has no newline."""
    descriptor = sys.stdin.fileno()
    saved = termios.tcgetattr(descriptor)
    unbuffered = termios.tcgetattr(descriptor)
    unbuffered[3] &= ~termios.ICANON  # Otherwise an unfinished line cannot be read.
    data = b''
    try:
        termios.tcsetattr(descriptor, termios.TCSANOW, unbuffered)
        while select.select([descriptor], [], [], 0.05)[0]:
            chunk = os.read(descriptor, 4096)
            if not chunk:
                break
            data += chunk
    finally:
        termios.tcsetattr(descriptor, termios.TCSANOW, saved)
    return data.decode('utf-8', errors='replace').splitlines()


def ask_complaint() -> str:
    print('What went wrong? Tell me in your own words.')
    while True:
        complaint = read_answer()
        if complaint and len(complaint) <= constants.MAX_COMPLAINT_CHARS:
            return complaint
        print(f'Please describe it in 1 to {constants.MAX_COMPLAINT_CHARS} characters.')


def ask_recipient() -> str:
    print("\nDo you have the company's support email? Type it, or press Enter and I'll look for it.")
    while True:
        reply = read_answer()
        if reply.casefold() in SKIP:
            return ''
        if re.fullmatch(constants.EMAIL_PATTERN, reply):
            return reply
        print("That doesn't look like an email address. Type it again, or press Enter to skip.")


class Terminal:
    def ask(self, questions: list[str]) -> str:
        print("\nA few quick questions. Press Enter to skip any you can't answer.")
        answers = []
        for question in questions:
            print(f'\n{question}')
            answers.append(read_answer() or '(skipped)')
        return '\n'.join(answers)

    def say(self, message: str) -> None:
        print(message)

    def review_plan(self, plan: str, can_change: bool) -> str:
        print(f'\n{plan}\n')
        return self._decide('Shall I go ahead and write the email?', can_change)

    def approve(self, recipient: str, email: Email, warnings: list[str], can_change: bool) -> str:
        print(f'\nTo: {recipient or "(add it in Gmail)"}\nSubject: {email.subject}\n\n{email.body}\n')
        if warnings:
            print('Please check these first:\n' + '\n'.join(f'- {w}' for w in warnings))
        return self._decide("Save this as a Gmail draft? It won't be sent.", can_change)

    def _decide(self, question: str, can_change: bool) -> str:
        """Return "y", "" to stop, or what to change. A stray Enter just asks again."""
        changes = ', tell me what to change,' if can_change else ' (no more changes left)'
        print(f'{question}\nType y for yes{changes} or type stop.')
        while True:
            reply = read_answer()
            if reply.casefold() in YES:
                return 'y'
            if reply.casefold() in STOP:
                return ''
            if can_change and reply.casefold() in ('n', 'no'):
                print('What should I change? Or type stop.')
            elif reply:
                return reply
