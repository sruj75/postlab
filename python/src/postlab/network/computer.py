"""The Macs of one run: which ones it has, which can't have it, and why it waits for one."""

from __future__ import annotations

import asyncio
from typing import Any, Protocol

from postlab.network.helping import Helper
from postlab.network.pick import Need
from postlab.network.team import Hand, Team


class User(Protocol):
    """What Network has to know of a run, and asks of it."""

    base_model: str

    def need(self) -> Need: ...

    def only_on(self) -> str | None:
        """The one Mac that has the saved state it starts from."""

    async def begin(self, team: Team) -> None: ...

    async def do_again(self) -> int:
        """What it did since its last copy. Returns the steps."""

    async def keep_all(self) -> None:
        """What it did on its Mac comes here, before it leaves it."""

    @property
    def quiet_s(self) -> float | None:
        """Since its last call was answered. None: one is under way."""

    def belongs_with(self, other: Any) -> bool:
        """The same script has both, so if one waits for the other's Mac, it waits forever."""

    def goes_on_from(self, other: Any) -> bool: ...

    async def gives_up(self, quiet_s: float) -> bool:
        """Ends if it's over without having said so, or was only asked, and not for so long."""

    def lost(self, hand: Hand) -> None: ...

    def tell(self, event: Any) -> None:
        """For its page."""

    def is_at(self, mac: str, mac_id: str) -> None: ...


class Computer:
    def __init__(self, user: User) -> None:
        self.user = user
        self.order = asyncio.Lock()  # one call of the run at a time, and none while it moves
        self.team: Team | None = None
        self.macs: list[str] = []  # the IDs of those that it can't do without
        self.session_id = ""  # on the first of them
        self.helpers: dict[str, Helper] = {}  # other Macs that work for it, by their ID
        self.waits_for: str | None = None  # why it has no Mac now
        self.lent = False  # its Mac, to another run
        self.not_there: dict[str, str] = {}  # Macs that won't do for it, and what they said
        self.over: str | None = None  # why the run has ended
        self._ending = asyncio.Event()  # the same, to wait for

    def stop(self, why: str) -> None:
        self.over = why
        self._ending.set()

    async def stopped(self) -> None:
        await self._ending.wait()
