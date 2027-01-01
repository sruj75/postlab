"""Keeps a host reachable: binds its iroh endpoint, serves it, and says how it's doing."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Callable

import iroh

from postlab.tunnel import endpoint, internet
from postlab.tunnel.accept import Acceptor
from postlab.tunnel.people import People
from postlab.tunnel.streams import ERRORS
from postlab.tunnel.ways import Ways

RETRY_S = 5.0
OnNetwork = Callable[..., None]  # on_network(endpoint_id=, online=, relay=, addresses=)


class Host:
    def __init__(
        self,
        identity: bytes,
        port: int,
        relay: str,
        on_network: OnNetwork,
        people: People | None = None,
        ways: Ways | None = None,
    ):
        self._identity, self._port, self._relay, self._people = identity, port, relay, people
        self._on_network, self._ways = on_network, ways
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
        if self._ways is not None:
            self._ways.begin(ep)
        self._acceptor = Acceptor(ep, self._port, people=self._people)
        await self._watch_relay(ep)

    async def _watch_relay(self, ep: iroh.Endpoint) -> None:
        said: list[str | None] = []
        there = bool(internet.routes())

        def check() -> None:
            # iroh can go on calling its relay connected for a minute after the network is gone.
            up = (s.url for s in ep.home_relay_status() if s.is_connected)
            relay = next(up, None) if there else None
            if said != [relay]:
                said[:] = [relay]
                self._say(ep, relay)

        class Callback(iroh.HomeRelayCallback):
            async def on_change(self, statuses):
                check()

        async def look() -> None:
            nonlocal there
            async for routes in internet.watch(ep):
                there = bool(routes)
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
