"""A run's saved states, and who samples from them (SPEC-movable-runs)."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from postlab.runs.script import Script

if TYPE_CHECKING:
    from postlab.runs.run import Run

Kind = Literal["weights", "sampler_weights", "external_weights"]


def now() -> datetime:
    return datetime.now(UTC)


@dataclass(eq=False)
class Saved:
    """A saved state. ``kind`` is Tinker's word in the path."""

    run: Run
    kind: Kind
    name: str
    metadata: dict[str, str] | None
    on: dict[str, str] = field(default_factory=dict)  # Macs that have it: the engine's own path
    here: Path | None = None  # on this Mac, whole
    time: datetime = field(default_factory=now)
    expires: datetime | None = None
    size: int | None = None  # in bytes, once it's here

    @property
    def path(self) -> str:
        return f"tinker://{self.run.id}/{self.kind}/{self.name}"

    @property
    def folder(self) -> Path:
        """Where it comes to on this Mac."""
        return self.run.folder_of(self.kind, self.name)

    @property
    def coming(self) -> asyncio.Task | None:
        """What brings the states of its run."""
        return self.run.computer.moving.bringing

    @property
    def there(self) -> bool:
        return bool(self.on or self.here)


@dataclass(eq=False)
class Sampler:
    """What a ``SamplingClient`` asks: the model as it was saved, or untrained."""

    id: str
    script: Script
    base_model: str
    run: Run | None = None
    saved: Saved | None = None
    path: str | None = None
    gone: str | None = None  # why it no longer works
    at: Run | None = None  # the one whose Mac it asks
    newest: bool = False  # always the weights that the run saved last this way ("inflight")

    @property
    def now(self) -> Sampler:
        """Whose weights an answer that begins now is written with."""
        return self.saved.run.newest if self.newest and self.saved is not None else self
