"""Who may use this Mac, and who is calling right now (SPEC-connections: How it's built).

The app says which Macs belong to whom. iroh proves which Mac is calling, and ``accept.py`` notes
the person behind each local connection it opens to the engine. So the engine knows who's asking
without anything in the request that could be made up.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping


class People:
    def __init__(self) -> None:
        self._macs: Mapping[str, str] = {}  # a Mac's iroh ID: its person's
        self._ports: dict[int, str] = {}  # the local port of a connection to the engine: a person
        self._changed: list[Callable[[], None]] = []

    def set(self, macs: Mapping[str, str]) -> None:
        """The whole list. Whoever isn't on it any more is cut off at once."""
        self._macs = dict(macs)
        for changed in self._changed:
            changed()

    def on_change(self, changed: Callable[[], None]) -> None:
        self._changed.append(changed)

    def of(self, mac: str) -> str | None:
        return self._macs.get(mac)

    def __contains__(self, person: str) -> bool:
        return person in self._macs.values()

    def count(self) -> int:
        return len(set(self._macs.values()))

    # Set before a connection's first byte is sent, and gone before its port is free again.

    def calls_from(self, port: int, person: str) -> None:
        self._ports[port] = person

    def hung_up(self, port: int) -> None:
        self._ports.pop(port, None)

    def at(self, port: int) -> str | None:
        """None: a program on this Mac."""
        return self._ports.get(port)
