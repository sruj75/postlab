"""A script that uses PostLab, and when it's over."""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from postlab._parent import alive

# The SDK says every 10 s that the script is there. In time.monotonic(), which stops while this
# Mac sleeps: that time doesn't count.
SILENT_S = 5 * 60.0  # then the run is over
NOT_ASKED = "Nobody asked it anything for 5 minutes."


@dataclass
class Script:
    """What Tinker calls a session: one ``ServiceClient`` in the user's code."""

    id: str
    name: str | None
    metadata: dict[str, str]
    pid: int | None = None
    only_asks: bool = False  # it isn't one: somebody asks a model that no run is training
    seen: float = field(default_factory=time.monotonic)

    def is_there(self) -> None:
        self.seen = time.monotonic()

    def silent_for(self) -> float:
        return time.monotonic() - self.seen

    def why_over(self) -> str | None:
        """None: as far as we know it's still running."""
        if self.pid is not None and not alive(self.pid):
            return "The script ended."
        if self.silent_for() > SILENT_S:
            return NOT_ASKED if self.only_asks else "The script went silent for 5 minutes."
        return None
