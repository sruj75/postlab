"""Who gets this Mac when it's free again and several people wait: whoever used it least in the last
7 days, all their Macs counted together (SPEC-movable-runs). It decides by itself, so nobody runs a
queue. Those who wait ask every few seconds, so for a moment it only listens.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import time
from collections.abc import Callable
from pathlib import Path

from postlab.engine.errors import APIError

LISTENS_S = 3.0  # a gateway asks every 2 s
WEEK_S = 7 * 24 * 3600


class Turns:
    """``file`` keeps who used it over a restart."""

    def __init__(self, file: Path | None = None, clock: Callable[[], float] = time.time):
        self._file, self._clock = file, clock
        self._uses: list[tuple[str, float, float]] = []  # whose, from, until
        if file is not None:
            with contextlib.suppress(OSError, ValueError, TypeError):
                uses = json.loads(file.read_text())
                self._uses = [(str(who), float(a), float(b)) for who, a, b in uses]
        self._now: tuple[str, float] | None = None
        self._free_since = -LISTENS_S
        self._asked: list[str] = []

    def began(self, person: str) -> None:
        self._now = person, self._clock()

    def ended(self) -> None:
        if self._now is None:
            return
        (person, began), self._now = self._now, None
        now = self._clock()
        self._uses = [u for u in self._uses if u[2] > now - WEEK_S] + [(person, began, now)]
        self._free_since, self._asked = time.monotonic(), []
        if self._file is None:
            return
        with contextlib.suppress(OSError):  # a full disk: it's fair again after the next run
            new = self._file.with_suffix(".new")
            new.write_text(json.dumps(self._uses))
            os.replace(new, self._file)

    def used(self, person: str) -> float:
        """Seconds, in the last 7 days."""
        since = self._clock() - WEEK_S
        return sum(b - max(a, since) for who, a, b in self._uses if who == person and b > since)

    async def wait(self, person: str) -> None:
        """Returns if it's theirs. It has just got free, or this returns at once."""
        left = self._free_since + LISTENS_S - time.monotonic()
        if left <= 0:
            return
        asked = self._asked
        if person not in asked:
            asked.append(person)
        await asyncio.sleep(left)
        if min(asked, key=self.used) != person:
            raise APIError(409, "busy", "Somebody who used this Mac less goes first.")
