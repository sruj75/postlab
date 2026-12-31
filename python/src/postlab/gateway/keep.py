"""What a run needs to go on at another Mac (SPEC-movable-runs): a copy of its state, and every call
since, in order. The calls hold the examples, so the folder is readable only by this user, and it's
deleted when the run ends.
"""

from __future__ import annotations

import contextlib
import os
import shutil
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO


@dataclass
class _Part:
    """The calls between two copies: one file."""

    number: int
    path: Path
    file: BinaryIO
    calls: list[tuple[str, int]] = field(default_factory=list)  # kind, bytes
    whole: bool = True


class Keep:
    def __init__(self, folder: Path):
        self.folder = folder
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(mode=0o700, parents=True)
        self.copy: Path | None = None  # a state's files, all there
        self._made = 0
        self._parts = [self._part()]

    def _part(self) -> _Part:
        self._made += 1
        path = self.folder / f"calls-{self._made}"
        file = os.open(path, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
        return _Part(self._made, path, open(file, "r+b", buffering=0))

    def add(self, kind: str, body: bytes) -> None:
        """A call that counted."""
        part = self._parts[-1]
        try:
            left = memoryview(body)
            while left:
                left = left[part.file.write(left) :]
            part.calls.append((kind, len(body)))
        except OSError:  # a full disk: only a newer copy helps
            part.whole = False

    @property
    def whole(self) -> bool:
        return all(part.whole for part in self._parts)

    def since(self) -> Iterator[tuple[str, bytes]]:
        """The calls since the copy, or since the beginning."""
        for part in list(self._parts):
            with part.path.open("rb") as f:
                for kind, size in list(part.calls):
                    yield kind, f.read(size)

    def mark(self) -> int:
        """A copy is being made of this very moment."""
        self._parts.append(self._part())
        return self._made

    def copied(self, mark: int, folder: Path) -> None:
        """It's here, whole. What was before it isn't needed any more."""
        before, self.copy = self.copy, folder
        for part in self._parts:
            if part.number < mark:
                part.file.close()
                part.path.unlink(missing_ok=True)
        self._parts = [part for part in self._parts if part.number >= mark]
        if before is not None:
            shutil.rmtree(before, ignore_errors=True)

    def close(self) -> None:
        for part in self._parts:
            with contextlib.suppress(OSError):
                part.file.close()
        shutil.rmtree(self.folder, ignore_errors=True)
