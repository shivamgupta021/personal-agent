"""One folder per run, one JSON file per finished stage, so a run can resume."""

import json
import os
import re
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import uuid4


class Run:
    def __init__(self, directory: Path) -> None:
        self.directory = directory

    @property
    def id(self) -> str:
        return self.directory.name

    def read(self, stage: str) -> dict[str, Any] | None:
        path = self.directory / f'{stage}.json'
        if not path.exists():
            return None
        data: dict[str, Any] = json.loads(path.read_text())
        return data

    def write(self, stage: str, data: dict[str, Any]) -> None:
        """Replace the file in one step, so a crash never leaves half a stage."""
        descriptor, temporary = tempfile.mkstemp(dir=self.directory)
        try:
            with os.fdopen(descriptor, 'w') as file:
                json.dump(data, file, indent=2, ensure_ascii=False)
            os.replace(temporary, self.directory / f'{stage}.json')
        finally:
            Path(temporary).unlink(missing_ok=True)

    def claim(self, stage: str, data: dict[str, Any]) -> bool:
        """Create a stage only if absent; used before an action that must not repeat."""
        try:
            descriptor = os.open(self.directory / f'{stage}.json', os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            return False
        with os.fdopen(descriptor, 'w') as file:
            json.dump(data, file)
        return True

    def remove(self, stage: str) -> None:
        (self.directory / f'{stage}.json').unlink(missing_ok=True)


class RunStore:
    """Runs hold personal details, so folders are readable by the owner only."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def create(self) -> Run:
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        directory = self.root / f'{datetime.now():%Y%m%d-%H%M%S}-{uuid4().hex[:6]}'
        directory.mkdir(mode=0o700)
        return Run(directory)

    def open(self, identifier: str) -> Run:
        directory = self.root / identifier
        if not re.fullmatch(r'[0-9a-f-]+', identifier) or not directory.is_dir():
            raise LookupError(f'No run named {identifier}.')
        return Run(directory)
