"""From this Mac to the others that train a run with it (SPEC-connections: One run on many Macs).

They needn't be connected with each other. The run's owner is connected with all of them, and has
told each who the others are."""

from __future__ import annotations

import asyncio
import os
from collections.abc import Collection
from concurrent.futures import Future
from typing import TYPE_CHECKING

from postlab.engine.mail import NoWay
from postlab.tunnel import endpoint
from postlab.tunnel.dial import Dialer
from postlab.tunnel.streams import ERRORS

if TYPE_CHECKING:
    import iroh

    from postlab import _types as types

DIRECT_S = 10.0  # until then a direct way is found, or there's none
LOOK_S = 0.1
# iroh's free relays aren't there for gigabytes. Only tests on Macs that never get a direct way.
THROUGH_RELAY = "POSTLAB_THROUGH_RELAY"


class Ways:
    def __init__(self) -> None:
        self._dialer: Dialer | None = None
        self._never_direct: set[str] = set()

    def begin(self, ep: iroh.Endpoint) -> None:
        """Once this Mac can be reached itself. It's the one the others know."""
        self._dialer = Dialer(using=ep)

    # From the engine's own loop

    async def url(self, to: types.Member) -> str:
        """Where it can be asked. Raises ``NoWay``, or a ConnectionError that may pass."""
        try:
            port = await asyncio.wrap_future(endpoint.run(self._open(to)))
        except ERRORS as e:
            raise ConnectionError(type(e).__name__) from e
        return f"http://127.0.0.1:{port}"

    def addresses(self) -> list[str]:
        """This Mac's, for those who can't look it up."""
        return self._dialer.addresses() if self._dialer else []

    def about(self, to: types.Member) -> str:
        """For the log. No addresses, and not who it is."""
        conn = self._dialer.connected(to.mac) if self._dialer else None
        if conn is None:
            return "Not connected"
        paths = [
            f"{'relay' if p.is_relay else 'direct'}{' (used)' if p.is_selected else ''}"
            f" {p.rtt_ms} ms, {p.stats.udp_tx_bytes} bytes out, {p.stats.lost_packets} of"
            f" {p.stats.udp_tx_datagrams} lost, {p.stats.cwnd} at once, {p.stats.current_mtu} each"
            for p in conn.paths()
        ]
        return "; ".join(paths) or "No path"

    def keep(self, macs: Collection[str]) -> Future:
        """And no others."""
        return endpoint.run(self._keep(set(macs)))

    # On the network's

    async def _open(self, to: types.Member) -> int:
        if self._dialer is None:
            raise ConnectionError("no network yet")
        port = await self._dialer.open(to.mac, addresses=to.addresses)
        conn = await self._dialer.connection(to.mac)
        if to.mac not in self._never_direct:
            try:
                await _direct(conn)
            except NoWay:
                if not os.environ.get(THROUGH_RELAY):
                    raise
                self._never_direct.add(to.mac)  # it isn't waited for again
        return port

    async def _keep(self, macs: set[str]) -> None:
        if self._dialer is not None:
            for mac in self._dialer.opened - macs:
                await self._dialer.close(mac)


async def _direct(conn: iroh.Connection) -> None:
    """It often begins through a relay, while a direct way is looked for."""
    for _ in range(round(DIRECT_S / LOOK_S)):
        if any(path.is_selected and not path.is_relay for path in conn.paths()):
            return
        await asyncio.sleep(LOOK_S)
    raise NoWay
