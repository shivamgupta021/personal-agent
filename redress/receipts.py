"""Turn a receipt file into text, locally. The text is evidence, never instructions."""

import re
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from redress import constants

SUFFIXES = ('.pdf', '.png', '.jpg', '.jpeg', '.txt')


def read_receipts(paths: list[Path]) -> list[dict[str, str]]:
    if len(paths) > constants.MAX_RECEIPTS:
        raise ValueError(f'Attach at most {constants.MAX_RECEIPTS} receipts.')
    return [read_receipt(path) for path in paths]


def read_receipt(path: Path) -> dict[str, str]:
    path = path.expanduser()
    if path.suffix.casefold() not in SUFFIXES:
        raise ValueError(f'{path.name}: use a PDF, PNG, JPEG or text file.')
    if not path.is_file() or path.stat().st_size > constants.MAX_RECEIPT_BYTES:
        raise ValueError(f'{path.name}: not found, or larger than 5 MB.')
    try:
        with TemporaryDirectory() as directory:
            text = _extract(path.resolve(), Path(directory))
    except FileNotFoundError:
        raise ValueError('Install the reading tools first: brew install poppler tesseract') from None
    except (subprocess.SubprocessError, UnicodeError):
        raise ValueError(f'{path.name}: could not be read.') from None
    text = text.strip()
    if not text:
        raise ValueError(f'{path.name}: no readable text. Try a clearer image.')
    if len(text) > constants.MAX_RECEIPT_CHARS:
        text = text[:constants.MAX_RECEIPT_CHARS] + '\n[Rest of the file was not read.]'
    return {'name': path.name, 'text': text}


def _run(*args: str) -> str:
    done = subprocess.run(args, capture_output=True, check=True, timeout=constants.EXTRACT_TIMEOUT_SECONDS)
    return done.stdout.decode('utf-8', errors='replace')


def _extract(path: Path, work: Path) -> str:
    suffix = path.suffix.casefold()
    if suffix == '.txt':
        return path.read_text()
    if suffix != '.pdf':
        return _run('tesseract', str(path), 'stdout', '-l', 'eng')
    text = _run('pdftotext', '-l', str(constants.MAX_RECEIPT_PAGES), '-layout', str(path), '-')
    if re.search(r'\w', text):
        return text
    # A scanned PDF has no text layer, so read its pages as images.
    _run('pdftoppm', '-l', str(constants.MAX_RECEIPT_PAGES), '-scale-to', '1800', '-png', str(path), str(work / 'page'))
    return '\n'.join(_run('tesseract', str(page), 'stdout', '-l', 'eng') for page in sorted(work.glob('page*.png')))
