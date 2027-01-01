"""The host's side: streams from renters go to the engine's own HTTP port on localhost.

Anyone who learns a host's ID can dial it. With ``people``, a Mac that isn't on the list is turned
away before its first request, and the engine is told who each connection belongs to. Without, the
engine checks its key on every request, and this file only limits how much a stranger without
one can hold open.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from dataclasses import dataclass, field

import iroh

from postlab.tunnel.people import People
from postlab.tunnel.streams import CHUNK, ERRORS, cut, pump

# Of those that anybody can open. With ``people``, that's until it's known which Mac it is: every
# Mac that may use this one keeps one open, however many there are. One takes 0.17 MB and two files
# while it's used.
MAX_CONNECTIONS = 320
MAX_STREAMS = 32
MAX_HEADER_BYTES = 64 * 1024


@dataclass(eq=False)
class _Peer:
    conn: iroh.Connection | None = None  # None while it's still connecting
    mac: str = ""
    streams: set[asyncio.Task] = field(default_factory=set)
    last_used: float = field(default_factory=time.monotonic)


class Acceptor:
    def __init__(
        self,
        endpoint: iroh.Endpoint,
        port: int,
        header_s: float = 10.0,
        people: People | None = None,
    ):
        self._endpoint, self._port, self._header_s = endpoint, port, header_s
        self._people = people
        self._peers: dict[_Peer, asyncio.Task] = {}

    async def run(self) -> None:
        if self._people is not None:
            loop = asyncio.get_running_loop()
            self._people.on_change(lambda: loop.call_soon_threadsafe(self._turn_away))
        while (incoming := await self._endpoint.accept_next()) is not None:
            if not self._has_room():
                with contextlib.suppress(iroh.IrohError):
                    await incoming.refuse()
                continue
            peer = _Peer()
            self._peers[peer] = asyncio.create_task(self._serve(peer, incoming))

    async def close(self) -> None:
        tasks = list(self._peers.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await self._endpoint.close()

    def _turn_away(self) -> None:
        """Somebody was taken off the list: what they have open ends now."""
        for peer, task in list(self._peers.items()):
            if peer.mac and not self._people.lets_in(peer.mac):
                task.cancel()

    def _has_room(self) -> bool:
        if self._people is None:
            return len(self._peers) < MAX_CONNECTIONS or self._drop_idlest()
        unknown = [peer for peer in self._peers if not peer.mac]
        if len(unknown) >= MAX_CONNECTIONS:
            self._peers.pop(unknown[0]).cancel()  # whoever means it is through in a moment
        return True

    def _drop_idlest(self) -> bool:
        idle = [p for p in self._peers if p.conn is not None and not p.streams]
        if not idle:
            return False
        self._peers.pop(min(idle, key=lambda p: p.last_used)).cancel()
        return True

    async def _serve(self, peer: _Peer, incoming: iroh.Incoming) -> None:
        try:
            async with asyncio.timeout(10):
                peer.conn = await (await incoming.accept()).connect()
            peer.mac = str(peer.conn.remote_id())
            if self._people is not None and not self._people.lets_in(peer.mac):
                return
            while True:
                bi = await peer.conn.accept_bi()
                if len(peer.streams) >= MAX_STREAMS:
                    await cut(bi)
                    continue
                task = asyncio.create_task(self._stream(peer, bi))
                peer.streams.add(task)
                task.add_done_callback(lambda t: self._stream_done(peer, t))
        except ERRORS:
            pass  # they left, or never finished connecting
        finally:
            self._peers.pop(peer, None)
            for task in peer.streams:
                task.cancel()
            if peer.conn is not None:
                peer.conn.close(0, b"")

    @staticmethod
    def _stream_done(peer: _Peer, task: asyncio.Task) -> None:
        peer.streams.discard(task)
        peer.last_used = time.monotonic()

    async def _stream(self, peer: _Peer, bi: iroh.BiStream) -> None:
        try:
            async with asyncio.timeout(self._header_s):
                head = await self._header(bi.recv())
            reader, writer = await asyncio.open_connection("127.0.0.1", self._port)
        except ERRORS:
            await cut(bi)
            return
        if self._people is None:
            return await pump(reader, writer, bi, answers="local", head=head)
        port = writer.get_extra_info("sockname")[1]
        try:
            if not self._people.lets_in(peer.mac):  # taken off the list just now
                return writer.transport.abort()
            self._people.calls_from(port, peer.mac)
            await pump(reader, writer, bi, answers="local", head=head)
        finally:
            self._people.hung_up(port)

    @staticmethod
    async def _header(recv: iroh.RecvStream) -> bytes:
        """Everything up to at least the end of the first request's header."""
        head = b""
        while b"\r\n\r\n" not in head:
            data = await recv.read(CHUNK) if len(head) <= MAX_HEADER_BYTES else b""
            if not data:
                raise ConnectionError("not a request")
            head += data
        return head
