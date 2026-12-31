"""Files that a run writes on this Mac. A full disk loses nothing, and stops nothing."""

from __future__ import annotations

import contextlib
import errno
from collections.abc import Iterator
from pathlib import Path


@contextlib.contextmanager
def full_disk_is_fine() -> Iterator[None]:
    try:
        yield
    except OSError as e:
        if e.errno != errno.ENOSPC:
            raise


class LogFile:
    """``<out>/progress.jsonl``. What doesn't fit on a full disk is written with a later line."""

    def __init__(self, path: Path):
        self.file = path.open("ab", buffering=0)
        self.unsaved = b""

    def add(self, line: str) -> None:
        self.unsaved += line.encode() + b"\n"
        with full_disk_is_fine():
            while self.unsaved:
                self.unsaved = self.unsaved[self.file.write(self.unsaved) :]
