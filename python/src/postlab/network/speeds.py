"""How fast each Mac trains each model, and sends to the others, measured on the user's own runs
(SPEC-movable-runs, SPEC-planner). It stays on this Mac."""

from __future__ import annotations

import contextlib
import os
from pathlib import Path

from pydantic import BaseModel

from postlab import models

NEWEST = 0.2  # how much the newest step counts


class _Known(BaseModel):
    speeds: dict[str, dict[str, float]] = {}  # tokens a second, by Mac (its ID) and model
    links: dict[str, float] = {}  # bytes a second to other Macs, by Mac


class Speeds:
    """Models go by the name of their file, whatever the script calls them."""

    def __init__(self, file: Path) -> None:
        self.file, self._known = file, _Known()
        with contextlib.suppress(OSError, ValueError):
            self._known = _Known.model_validate_json(file.read_bytes())

    def of(self, mac: str, base_model: str) -> float | None:
        """With a model it hasn't trained yet: as with those that it has, by their size."""
        speeds, file = self._known.speeds.get(mac, {}), models.file_for(base_model)
        if file in speeds:
            return speeds[file]
        if (this := models.weights_gb(file)) is None:
            return None
        sizes = {name: models.weights_gb(name) for name in speeds}
        likely = [speeds[name] * gb / this for name, gb in sizes.items() if gb is not None]
        return sum(likely) / len(likely) if likely else None

    def link(self, mac: str) -> float | None:
        return self._known.links.get(mac)

    def saw(self, mac: str, base_model: str, tokens: float, seconds: float) -> None:
        """A step there took this many seconds of computing."""
        if tokens > 0 and seconds > 0:
            speeds = self._known.speeds.setdefault(mac, {})
            _blend(speeds, models.file_for(base_model), tokens / seconds)

    def saw_link(self, mac: str, bytes_per_s: float) -> None:
        if bytes_per_s > 0:
            _blend(self._known.links, mac, bytes_per_s)

    def keep(self) -> None:
        """For the next time. Without it, Macs are judged by their memory again."""
        new = self.file.with_suffix(".new")
        with contextlib.suppress(OSError):
            new.write_text(self._known.model_dump_json())
            os.replace(new, self.file)


def _blend(known: dict[str, float], key: str, new: float) -> None:
    before = known.setdefault(key, new)
    known[key] = before + (new - before) * NEWEST
