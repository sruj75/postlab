"""This Mac, kept for a moment for a run that needs several at once (SPEC-planner: Taking several at
once). Its gateway gets a yes from all of them, or lets all go again. A yes runs out by itself, so
a PostLab that crashed keeps nobody from using this Mac.
"""

from __future__ import annotations

import time
from collections.abc import Callable

from postlab._types import HOLD_S
from postlab.engine.errors import APIError


class Hold:
    """Only the event loop changes it. ``ticket``: which attempt of which run."""

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._for: tuple[str, str] | None = None  # the person, and their ticket
        self._until = 0.0

    @property
    def on(self) -> bool:
        return self._for is not None and self._clock() < self._until

    def check(self, person: str, ticket: str | None) -> None:
        if self.on and self._for != (person, ticket):
            raise APIError(409, "busy", "This host is about to start a run.")

    def take(self, person: str, ticket: str) -> None:
        self.check(person, ticket)
        self._for, self._until = (person, ticket), self._clock() + HOLD_S

    def let_go(self, person: str, ticket: str | None) -> None:
        if self._for == (person, ticket):
            self._for = None
