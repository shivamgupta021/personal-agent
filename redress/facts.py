"""A check with no model: every figure in the email must come from something real."""

import re

MONTHS = ('january', 'february', 'march', 'april', 'may', 'june', 'july', 'august',
          'september', 'october', 'november', 'december')
_MONTH = r'(?:jan|feb|mar|apr|may|june?|july?|aug|sept?|oct|nov|dec)(?:uary|ruary|ch|il|ust|ember|ober)?'


_SCALES = {'k': 1_000, 'thousand': 1_000, 'lakh': 100_000, 'lakhs': 100_000}


def _tidy(text: str) -> str:
    text = re.sub(r'(?<=\d),(?=\d)', '', text)  # 1,20,000 -> 120000
    # 10K and 10,000 are the same figure.
    text = re.sub(r'\b(\d+(?:\.\d+)?)\s*(k|thousand|lakhs?)\b',
                  lambda m: str(round(float(m[1]) * _SCALES[m[2].casefold()])), text, flags=re.IGNORECASE)
    return re.sub(r'(?<=\d)(st|nd|rd|th)\b', '', text, flags=re.IGNORECASE)


def _numbers(text: str) -> set[str]:
    found = set()
    for number in re.findall(r'\d+(?:\.\d+)?', text):
        whole, _, fraction = number.partition('.')
        fraction = fraction.rstrip('0')
        found.add((whole.lstrip('0') or '0') + ('.' + fraction if fraction else ''))
    return found


def _codes(text: str) -> set[str]:
    return {c.casefold() for c in re.findall(r'\b(?=[\w-]*\d)(?=[\w-]*[A-Za-z])[\w-]{4,}\b', text)}


def _addresses(text: str) -> set[str]:
    return {a.casefold().rstrip('.,)') for a in re.findall(r'https?://\S+|[^\s<>(),;]+@[^\s<>(),;]+\.\w+', text)}


def _month(word: str) -> str:
    return next(month for month in MONTHS if month.startswith(word.casefold()[:3]))


def unsupported(email: str, evidence: str) -> list[str]:
    """Return what the email states that the evidence does not."""
    email, evidence = _tidy(email), _tidy(evidence)
    problems = [f'The number {n} is not in your details or the sources.'
                for n in sorted(_numbers(email) - _numbers(evidence))]
    problems += [f'The reference {c} is not in your details or the sources.'
                 for c in sorted(_codes(email) - _codes(evidence))]
    problems += [f'The address {a} is not in your details or the sources.'
                 for a in sorted(_addresses(email) - _addresses(evidence))]
    stated = {_month(m[0] or m[1]) for m in re.findall(
        rf'\b\d{{1,2}}\s+({_MONTH})\b|\b({_MONTH})\s+\d', email, re.IGNORECASE)}
    known = {_month(m) for m in re.findall(rf'\b{_MONTH}\b', evidence, re.IGNORECASE)}
    # Dates written as numbers: day/month/year, or year-month-day.
    numeric = re.findall(r'\b\d{1,2}[/.-](\d{1,2})[/.-]\d{2,4}\b|\b\d{4}-(\d{1,2})-\d{1,2}\b', evidence)
    known |= {MONTHS[int(a or b) - 1] for a, b in numeric if 1 <= int(a or b) <= 12}
    problems += [f'The month {m.title()} is not in your details or the sources.' for m in sorted(stated - known)]
    return problems
