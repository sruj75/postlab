"""The renter's side: a localhost port per host, and one iroh connection behind it."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Callable, Sequence

import iroh

from postlab.tunnel import endpoint
from postlab.tunnel.streams import ERRORS, pump


async def watch_paths(conn: iroh.Connection, report: Callable[[str, int | None], None]) -> None:
    """Says how the other side is reached, now and whenever that changes: "direct", "relay", and
    "none" once the connection is over."""
    changed = asyncio.Event()

    class Callback(iroh.PathChangeCallback):
        async def on_change(self, paths):
            changed.set()

    handle = conn.watch_paths(Callback())
    closed = asyncio.ensure_future(conn.closed())
    closed.add_done_callback(lambda _: changed.set())
    try:
        while not closed.done():
            changed.clear()
            for path in conn.paths():
                if path.is_selected:
                    report("relay" if path.is_relay else "direct", path.rtt_ms)
            await changed.wait()
        report("none", None)
    finally:
        closed.cancel()
        del handle  # stops the callback


class _Link:
    """One host. Dials when first needed, and again whenever the connection has died."""

    def __init__(self, owner: Dialer, host_id: str):
        self.owner, self.host_id = owner, host_id
        self.addresses: list[str] = []
        self.server: asyncio.Server | None = None
        self.conn: iroh.Connection | None = None
        self._dial: asyncio.Task | None = None
        self._clients: set[asyncio.Task] = set()

    async def connection(self) -> iroh.Connection:
        if self.conn is not None and self.conn.close_reason() is None:
            return self.conn
        if self._dial is None or self._dial.done():
            self._dial = asyncio.create_task(self._connect())
        return await asyncio.shield(self._dial)  # everyone waiting shares one attempt

    async def _connect(self) -> iroh.Connection:
        ep = await self.owner.endpoint()
        addr = iroh.EndpointAddr(iroh.EndpointId.from_string(self.host_id), None, self.addresses)
        async with asyncio.timeout(self.owner.dial_timeout_s):
            self.conn = await ep.connect(addr, endpoint.ALPN)
        return self.conn

    async def client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.current_task()
        self._clients.add(task)
        try:
            bi = await (await self.connection()).open_bi()
            await pump(reader, writer, bi, answers="peer")
        except ERRORS:
            pass  # cut off below, and the next one dials again
        finally:
            self._clients.discard(task)
            if not writer.is_closing():
                writer.transport.abort()

    async def close(self) -> None:
        if self.server:
            self.server.close()
        tasks = [*self._clients, *filter(None, [self._dial])]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if self.conn:
            self.conn.close(0, b"")


class Dialer:
    def __init__(
        self,
        relay: str = "public",
        dial_timeout_s: float = 20.0,
        identity: bytes | None = None,
        alpns: Sequence[bytes] = (),
        at: str | None = None,
        using: iroh.Endpoint | None = None,
    ):
        """``using``: an endpoint that's there already. Else it makes one. ``identity``: what hosts
        know this Mac by. Without it, a new one each time. ``alpns``: what others may contact it
        for, which ``peers.py`` answers. ``at``: a fixed address, for tests."""
        self.relay, self.dial_timeout_s, self._identity = relay, dial_timeout_s, identity
        self._alpns, self._at = alpns, at
        self._using = using
        self._links: dict[str, _Link] = {}
        self._endpoint: asyncio.Task | None = None

    async def endpoint(self) -> iroh.Endpoint:
        if self._using is not None:
            return self._using
        if self._endpoint is None or (self._endpoint.done() and self._endpoint.exception()):
            self._endpoint = asyncio.create_task(
                endpoint.bind(self._identity, self.relay, self._alpns, self._at)
            )
        return await asyncio.shield(self._endpoint)

    @property
    def id(self) -> str:
        """This Mac's, once the endpoint is there."""
        return str(self._endpoint.result().id())

    async def open(self, host_id: str, port: int = 0, addresses: Sequence[str] = ()) -> int:
        """The localhost port that leads to this host. Opening it again keeps its port.
        ``addresses`` are only needed with the relay off, where IDs can't be looked up."""
        link = self._links.get(host_id)
        if link is None:
            link = _Link(self, host_id)
            link.server = await asyncio.start_server(link.client, "127.0.0.1", port)
            self._links[host_id] = link
        link.addresses = list(addresses)
        return link.server.sockets[0].getsockname()[1]

    @property
    def opened(self) -> set[str]:
        return set(self._links)

    async def connection(self, host_id: str) -> iroh.Connection:
        """After ``open``."""
        return await self._links[host_id].connection()

    def connected(self, host_id: str) -> iroh.Connection | None:
        link = self._links.get(host_id)
        return link.conn if link is not None else None

    def addresses(self) -> list[str]:
        return self._using.addr().direct_addresses() if self._using is not None else []

    async def drop(self, host_id: str) -> None:
        """Drop the connection but keep the port; the next request dials again."""
        link = self._links.get(host_id)
        if link and link.conn:
            link.conn.close(0, b"")

    async def close(self, host_id: str) -> None:
        if link := self._links.pop(host_id, None):
            await link.close()

    async def shutdown(self) -> None:
        for host_id in list(self._links):
            await self.close(host_id)
        if self._endpoint:
            with contextlib.suppress(TimeoutError, *ERRORS):
                async with asyncio.timeout(1):  # for longer it only waits for who's gone already
                    await (await self._endpoint).close()
