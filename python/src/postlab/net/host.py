"""Keeps a host reachable: binds its iroh endpoint, serves it, and says how it's doing."""

from __future__ import annotations

import asyncio
import contextlib
import socket
from collections.abc import Callable

import iroh

from postlab.net import endpoint
from postlab.net.accept import Acceptor
from postlab.net.people import People
from postlab.net.tunnel import ERRORS

RETRY_S = 5.0
LOOK_S = 2.0  # how often to look whether this Mac still has a network
OnNetwork = Callable[..., None]  # on_network(endpoint_id=, online=, relay=, addresses=)


def routes() -> tuple[str, ...]:
    """This Mac's own addresses towards the internet, or nothing without a network. Connecting a
    UDP socket only picks a route: it sends nothing."""
    found = []
    for family, somewhere in ((socket.AF_INET, "192.0.2.1"), (socket.AF_INET6, "2001:db8::1")):
        with contextlib.suppress(OSError), socket.socket(family, socket.SOCK_DGRAM) as s:
            s.connect((somewhere, 9))
            found.append(s.getsockname()[0])
    # macOS always has link-local routes, through interfaces of its own that lead nowhere.
    return tuple(a for a in found if not a.startswith(("fe80:", "169.254.", "127.", "::1")))


class Host:
    def __init__(
        self,
        identity: bytes,
        port: int,
        relay: str,
        on_network: OnNetwork,
        people: People | None = None,
    ):
        self._identity, self._port, self._relay, self._people = identity, port, relay, people
        self._on_network = on_network
        self._id = str(iroh.SecretKey.from_bytes(identity).public())
        self._acceptor: Acceptor | None = None
        self._task = None

    def start(self) -> None:
        endpoint.allow_many_files()
        self._task = endpoint.run(self._run())

    def stop(self, timeout: float = 2.0) -> None:
        """Says goodbye, so renters see the host go at once instead of after a timeout."""
        with contextlib.suppress(TimeoutError, *ERRORS):
            endpoint.run(self._close()).result(timeout)

    async def _close(self) -> None:
        self._task.cancel()
        if self._acceptor:
            await self._acceptor.close()

    async def _run(self) -> None:
        said_offline = False
        while True:
            try:
                ep = await endpoint.bind(
                    identity=self._identity, relay=self._relay, alpns=[endpoint.ALPN]
                )
                break
            except ERRORS:
                if not said_offline:
                    self._say(None)
                said_offline = True
                await asyncio.sleep(RETRY_S)
        self._acceptor = Acceptor(ep, self._port, people=self._people)
        await self._watch_relay(ep)

    async def _watch_relay(self, ep: iroh.Endpoint) -> None:
        said: list[str | None] = []
        path = routes()

        def check() -> None:
            # iroh can go on calling its relay connected for a minute after the network is gone.
            up = (s.url for s in ep.home_relay_status() if s.is_connected)
            relay = next(up, None) if path else None
            if said != [relay]:
                said[:] = [relay]
                self._say(ep, relay)

        class Callback(iroh.HomeRelayCallback):
            async def on_change(self, statuses):
                check()

        async def look() -> None:
            nonlocal path
            while True:
                await asyncio.sleep(LOOK_S)
                if (now := routes()) != path:
                    path = now
                    with contextlib.suppress(*ERRORS):
                        await ep.network_change()  # so it reconnects now, not when it notices
                check()

        handle = ep.watch_home_relay(Callback())
        check()
        looking = asyncio.create_task(look())
        try:
            await self._acceptor.run()
        finally:
            looking.cancel()
            del handle  # stops the callback

    def _say(self, ep: iroh.Endpoint | None, relay: str | None = None) -> None:
        self._on_network(
            endpoint_id=self._id,
            online=relay is not None,
            relay=relay,
            addresses=ep.addr().direct_addresses() if ep else [],
        )
