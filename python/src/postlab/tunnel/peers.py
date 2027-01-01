"""One connection to each Mac we know: how it's doing, messages, and that it's still there
(SPEC-connections: From Mac to Mac). And a door where strangers can leave one message.

The app decides who is known, what each of them is told and what a message means. This file only
carries it. Between two that know each other goes one JSON object a line:

    {"hello": {"start": "…", "dial": 3}}     first, both ways
    {"state": {…}}                           how this Mac is doing, or null: nothing to say
    {"message": 7, "sealed": "…"}            for the app there
    {"took": 7, "how": "saved"}              what became of it: saved, ended, used or later
    {"bye": 1}                               going to sleep, or quitting

A line with none of these is passed over, so two versions can talk.

Whoever made the connection also sends an empty packet every second. The other side's network
answers it by itself, so both see that packets still arrive without waking up for each of them.
With 50 Macs that costs a tenth of what a line each way did.
"""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import json
import random
import secrets
import time
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from typing import Any

import iroh

from postlab.tunnel import internet
from postlab.tunnel.dial import Dialer, watch_paths
from postlab.tunnel.streams import ERRORS

PEOPLE = b"postlab/people/1"
INVITE = b"postlab/invite/1"
ALPNS = (PEOPLE, INVITE)

BEAT_S = 1.0
MISSED = 3  # beats without a packet, and it's gone
TIDY = 60  # beats, after which the packets that came are thrown away
AGAIN_S = 60.0  # whoever is off comes by themselves; this is for what was missed
ASK_AGAIN_S = 30.0
SLOWLY = 20  # times as long, for what nobody waits for any more
DIAL_S = 20.0
HELLO_S = 5.0
STRANGER_S = 10.0
MOST_STRANGERS = 5
MOST_OF_ONE = 3  # at the door at once, from a Mac we know
MOST_UNKNOWN = 64  # connections that haven't said yet who they are
MOST_LINE = 8 * 1024
MOST_SEALED = 5500  # 4 KB in base64
HOW = ("saved", "ended", "used", "later")

OnEvent = Callable[..., None]  # on_event(event=…, …), as `postlab.link` prints them


class _Lines:
    """What the other side says. Anything but short JSON objects is an error."""

    def __init__(self, recv: iroh.RecvStream):
        self._recv, self._had = recv, b""

    async def next(self) -> dict[str, Any]:
        while b"\n" not in self._had:
            data = await self._recv.read(MOST_LINE) if len(self._had) <= MOST_LINE else b""
            if not data:
                raise ConnectionError("not a line")
            self._had += data
        line, _, self._had = self._had.partition(b"\n")
        try:
            said = json.loads(line) if len(line) <= MOST_LINE else None
        except (ValueError, RecursionError):
            said = None
        if not isinstance(said, dict):
            raise ConnectionError("not ours")
        return said


def _line(said: Mapping[str, Any]) -> bytes:
    return json.dumps(said, separators=(",", ":")).encode() + b"\n"


def _sealed(said: Mapping[str, Any]) -> tuple[int, str]:
    n, sealed = said["message"], said.get("sealed")
    if type(n) is not int or not isinstance(sealed, str) or not 0 < len(sealed) <= MOST_SEALED:
        raise ConnectionError("not a message")
    return n, sealed


class _Talk:
    """An open connection with a Mac we know."""

    def __init__(self, conn: iroh.Connection, bi: iroh.BiStream, lines: _Lines, dialled: bool):
        self.conn, self.lines, self.dialled = conn, lines, dialled
        self._stream, self._out, self._more = bi.send(), deque[bytes](), asyncio.Event()
        self.began, self.task = time.monotonic(), None
        self._heard, self._missed = 0, 0

    def send(self, said: Mapping[str, Any]) -> None:
        self.send_raw(_line(said))

    def send_raw(self, line: bytes) -> None:
        self._out.append(line)
        self._more.set()

    async def write(self) -> None:
        while True:
            while self._out:
                await self._stream.write_all(self._out.popleft())
            self._more.clear()
            await self._more.wait()

    def beat(self) -> None:
        """Hangs up if nothing has come for a while. It counts beats, not seconds, so a moment in
        which this Mac was stuck isn't held against the other."""
        with contextlib.suppress(*ERRORS):
            if self.dialled:
                self.conn.send_datagram(b"")
            heard = self.conn.stats().udp_rx_datagrams
            self._missed = 0 if heard != self._heard else self._missed + 1
            self._heard = heard
            if self._missed >= MISSED:
                self.conn.close(1, b"")

    async def tidy(self) -> None:
        with contextlib.suppress(*ERRORS):
            async with asyncio.timeout(0.05):
                while True:
                    await self.conn.read_datagram()


class _Ask:
    """A message for somebody who may not know us."""

    def __init__(self, mac: str, n: int, sealed: str, addresses: Sequence[str]):
        self.id, self.n, self.sealed, self.addresses = mac, n, sealed, addresses
        self.now = asyncio.Event()
        self.task: asyncio.Task | None = None


class _Known:
    """A Mac we know, connected or not."""

    def __init__(self, mac: str, addresses: Sequence[str]):
        self.id, self.addresses = mac, list(addresses)
        self.state: Mapping[str, Any] | None = None  # what it's told of us
        self.talk: _Talk | None = None
        self.dial: asyncio.Task | None = None
        self.said_hello = False  # on the connection we're making
        self.heard = ("", 0)  # its last start, and its last dial that we know of
        self.again, self.wait = asyncio.Event(), 0.0
        self.task: asyncio.Task | None = None


class Peers:
    def __init__(
        self,
        dialer: Dialer,
        on_event: OnEvent,
        beat_s: float = BEAT_S,
        again_s: float = AGAIN_S,
        ask_again_s: float = ASK_AGAIN_S,
    ):
        """``dialer`` has the endpoint, made with ``ALPNS``."""
        self._dialer, self._on = dialer, on_event
        self._beat_s, self._again_s, self._ask_again_s = beat_s, again_s, ask_again_s
        self._known: dict[str, _Known] = {}
        self._start, self._dials = secrets.token_hex(8), itertools.count(1)
        self._last_dial = 0
        self._unknown: dict[asyncio.Task, None] = {}  # the oldest first
        self._strangers: dict[int, asyncio.Future[str]] = {}
        self._at_door: list[str] = []  # the Macs of those
        # From anywhere, so an answer meant for before a restart fits nobody. JSON's limit is 2^53.
        self._numbers = itertools.count(secrets.randbits(50))
        self._asks: dict[int, _Ask] = {}
        self._asleep = False
        self._always: list[asyncio.Task] = []

    # What the app says. All of it on the network loop.

    def know(self, macs: Mapping[str, Sequence[str]]) -> None:
        """Every Mac we know, with addresses only if they can't be looked up. Whoever isn't on it
        any more is cut off at once."""
        for mac in [mac for mac in self._known if mac not in macs]:
            self._forget(self._known.pop(mac))
        for mac, addresses in macs.items():
            if (known := self._known.get(mac)) is None:
                known = self._known[mac] = _Known(mac, addresses)
                known.task = asyncio.create_task(self._keep(known))
            known.addresses = list(addresses)

    def say(self, mac: str, state: Mapping[str, Any] | None) -> None:
        if (known := self._known.get(mac)) is not None:
            known.state = state
            if known.talk:
                known.talk.send({"state": state})

    def send(self, mac: str, n: int, sealed: str) -> None:
        """If it's there. If not, the app says it again once it is."""
        if (known := self._known.get(mac)) is not None and known.talk:
            known.talk.send({"message": n, "sealed": sealed})

    def took(self, mac: str, n: int, how: str) -> None:
        if (known := self._known.get(mac)) is not None and known.talk:
            known.talk.send({"took": n, "how": how})

    def ask(
        self, mac: str, n: int, sealed: str, addresses: Sequence[str] = (), slowly: bool = False
    ) -> None:
        """Leaves a message with somebody who may not know us, as soon as they're there."""
        self.stop_asking(n)
        ask = self._asks[n] = _Ask(mac, n, sealed, addresses)
        again_s = self._ask_again_s * (SLOWLY if slowly else 1)
        ask.task = asyncio.create_task(self._ask(ask, again_s))

    def stop_asking(self, n: int) -> None:
        if ask := self._asks.pop(n, None):
            ask.task.cancel()

    def answer(self, n: int, how: str) -> None:
        """What became of a stranger's message."""
        if (waiting := self._strangers.get(n)) is not None and not waiting.done():
            waiting.set_result(how)

    async def sleep(self) -> None:
        """Says goodbye to everybody, and stays quiet until ``wake``."""
        self._asleep = True
        talks = [known.talk for known in self._known.values() if known.talk]
        for talk in talks:
            talk.send({"bye": 1})
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(0.5):  # they close it when they've read it
                await asyncio.gather(*(talk.conn.closed() for talk in talks))
        for known in self._known.values():
            self._end(known)

    async def wake(self) -> None:
        """Old connections lead nowhere, so all are new."""
        with contextlib.suppress(*ERRORS):
            await (await self._dialer.endpoint()).network_change()
        self._asleep, self._start = False, secrets.token_hex(8)
        for known in self._known.values():
            self._end(known)
            known.wait = 0.0
        self._contact_all()

    async def close(self) -> None:
        await self.sleep()
        for n in list(self._asks):
            self.stop_asking(n)
        for known in self._known.values():
            self._forget(known)
        self._known.clear()
        for task in [*self._unknown, *self._always]:
            task.cancel()

    # Whoever comes in

    async def run(self) -> None:
        while True:
            try:
                ep = await self._dialer.endpoint()
                break
            except ERRORS:
                await asyncio.sleep(5)
        self._on(event="listening", id=self._me())
        self._always = [asyncio.create_task(go) for go in (self._beat(), self._follow(ep))]
        while (incoming := await ep.accept_next()) is not None:
            if len(self._unknown) >= MOST_UNKNOWN:
                next(iter(self._unknown)).cancel()  # whoever means it is through in a moment
            task = asyncio.create_task(self._let_in(incoming))
            self._unknown[task] = None
            task.add_done_callback(lambda t: self._unknown.pop(t, None))

    async def _let_in(self, incoming: iroh.Incoming) -> None:
        conn = None
        try:
            async with asyncio.timeout(HELLO_S):
                conn = await (await incoming.accept()).connect()
                mac = str(conn.remote_id())
                for ask in self._asks.values():
                    if ask.id == mac:
                        ask.now.set()  # they're there
                if conn.alpn() == PEOPLE and await self._greet(conn):
                    conn = None  # it's a talk now
                    return
            if conn.alpn() == INVITE and self._has_room(mac):
                self._unknown.pop(asyncio.current_task(), None)  # it has its own limit from here
                await self._stranger(conn)
        except ERRORS:
            pass
        finally:
            if conn is not None:
                conn.close(1, b"")

    def _has_room(self, mac: str) -> bool:
        """At the door. Those we know don't wait for strangers, nor strangers for them."""
        if mac in self._known:
            return self._at_door.count(mac) < MOST_OF_ONE
        return sum(mac not in self._known for mac in self._at_door) < MOST_STRANGERS

    async def _greet(self, conn: iroh.Connection) -> bool:
        """True if this is now the connection with a Mac we know."""
        mac = str(conn.remote_id())
        if mac not in self._known or self._asleep:
            return False
        bi = await conn.accept_bi()
        lines = _Lines(bi.recv())
        heard = _hello(await lines.next())
        known = self._known.get(mac)
        if known is None or self._asleep:
            return False
        if known.heard[0] == heard[0] and heard[1] <= known.heard[1]:
            return False  # they've given it up for one that came after it
        if known.said_hello and self._me() < mac:
            return False  # both at once: the one the lower ID began stays
        known.heard = heard
        if known.dial:
            known.dial.cancel()
        self._begin(known, _Talk(conn, bi, lines, dialled=False))
        return True

    async def _stranger(self, conn: iroh.Connection) -> None:
        n, mac = next(self._numbers), str(conn.remote_id())
        self._at_door.append(mac)
        waiting = self._strangers[n] = asyncio.get_running_loop().create_future()
        try:
            async with asyncio.timeout(STRANGER_S):
                bi = await conn.accept_bi()
                said = await _Lines(bi.recv()).next()
                if "message" not in said:
                    return
                theirs, sealed = _sealed(said)
                self._on(event="stranger", n=n, id=mac, sealed=sealed)
                how = await waiting
                await bi.send().write_all(_line({"took": theirs, "how": how}))
                await bi.send().finish()
                await conn.closed()  # they close it when they've read it
        finally:
            del self._strangers[n]
            self._at_door.remove(mac)

    # Contacting others

    def _me(self) -> str:
        return self._dialer.id

    async def _keep(self, known: _Known) -> None:
        """Contacts it now, as soon as the connection is lost, and now and then while it's off."""
        while True:
            if known.talk is None and not self._asleep:
                known.dial = asyncio.create_task(self._contacted(known))
                await asyncio.wait({known.dial})  # it may be cancelled: they were faster
                known.dial, known.said_hello = None, False
                if known.talk is None:
                    known.wait = min(2 * known.wait or 1.0, self._again_s)
            while known.talk is not None:
                await asyncio.wait({known.talk.task})
            if known.wait or self._asleep:
                known.again.clear()
                with contextlib.suppress(TimeoutError):
                    async with asyncio.timeout(known.wait * random.uniform(0.8, 1.2) or None):
                        await known.again.wait()

    def _contact_all(self) -> None:
        """Now: whoever isn't there, and everybody who has yet to get a message."""
        for known in self._known.values():
            if known.talk is None:
                known.wait = 0.0
                known.again.set()
        for ask in self._asks.values():
            ask.now.set()

    async def _follow(self, ep: iroh.Endpoint) -> None:
        """On a new network iroh moves the connections, and those it can't move are soon missed.
        Whoever wasn't there may be in reach now."""
        before = internet.routes()
        async for routes in internet.watch(ep):
            if routes and routes != before and not self._asleep:
                for known in self._known.values():
                    if known.dial and not known.said_hello:
                        known.dial.cancel()  # it's trying on the old one
                self._contact_all()
            before = routes

    async def _connect(self, mac: str, addresses: Sequence[str], alpn: bytes) -> iroh.Connection:
        ep = await self._dialer.endpoint()
        addr = iroh.EndpointAddr(iroh.EndpointId.from_string(mac), None, list(addresses))
        async with asyncio.timeout(DIAL_S):
            return await ep.connect(addr, alpn)

    async def _contacted(self, known: _Known) -> None:
        self._last_dial = dial = next(self._dials)
        conn = None
        try:
            conn = await self._connect(known.id, known.addresses, PEOPLE)
            async with asyncio.timeout(HELLO_S):
                bi = await conn.open_bi()
                known.said_hello = True
                hello = {"hello": {"start": self._start, "dial": dial}}
                await bi.send().write_all(_line(hello))
                lines = _Lines(bi.recv())
                known.heard = _hello(await lines.next())
            self._begin(known, _Talk(conn, bi, lines, dialled=True))
            conn = None
        except ERRORS:
            pass  # it's off, or doesn't know us
        finally:
            if conn is not None:
                conn.close(1, b"")

    async def _ask(self, ask: _Ask, again_s: float) -> None:
        wait = 0.0
        while True:
            ask.now.clear()
            if not self._asleep and (how := await self._asked(ask)):
                del self._asks[ask.n]
                return self._on(event="took", id=ask.id, n=ask.n, how=how)
            wait = min(2 * wait or 1.0, again_s)
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(wait * random.uniform(0.8, 1.2)):
                    await ask.now.wait()

    async def _asked(self, ask: _Ask) -> str | None:
        conn = None
        try:
            dial = asyncio.create_task(self._connect(ask.id, ask.addresses, INVITE))
            hurry = asyncio.create_task(ask.now.wait())
            try:
                await asyncio.wait({dial, hurry}, return_when=asyncio.FIRST_COMPLETED)
                if not dial.done():
                    return None  # it's to try anew
                conn = dial.result()
            finally:
                dial.cancel()
                hurry.cancel()
            async with asyncio.timeout(STRANGER_S):
                bi = await conn.open_bi()
                await bi.send().write_all(_line({"message": ask.n, "sealed": ask.sealed}))
                how = (await _Lines(bi.recv()).next()).get("how")
            return how if how in HOW and how != "later" else None
        except ERRORS:
            return None
        finally:
            if conn is not None:
                conn.close(0, b"")

    # While connected

    async def _beat(self) -> None:
        """One for all connections, so that this Mac wakes up once a second and not for each."""
        for n in itertools.count(1):
            await asyncio.sleep(self._beat_s)
            talks = [known.talk for known in self._known.values() if known.talk]
            for talk in talks:
                talk.beat()
            if n % TIDY == 0:
                await asyncio.gather(*(talk.tidy() for talk in talks if not talk.dialled))

    def _begin(self, known: _Known, talk: _Talk) -> None:
        old, known.talk = known.talk, talk
        if old:
            old.task.cancel()
        if not talk.dialled:
            talk.send({"hello": {"start": self._start, "dial": self._last_dial}})
        talk.send({"state": known.state})
        talk.task = asyncio.create_task(self._talk(known, talk))
        known.again.set()

    async def _talk(self, known: _Known, talk: _Talk) -> None:
        # They're there, however they're reached: on the side that was called, iroh sometimes
        # never lists a path, though everything arrives.
        self._on(event="peer", id=known.id, there=True, kind=None, rtt_ms=None)
        kinds: list[str] = []

        def path(kind: str, rtt_ms: int | None) -> None:
            if kind != "none" and kinds != [kind]:
                kinds[:] = [kind]
                self._on(event="peer", id=known.id, there=True, kind=kind, rtt_ms=rtt_ms)

        work = [
            asyncio.create_task(talk.write()),
            asyncio.create_task(watch_paths(talk.conn, path)),
        ]
        for task in work:  # when writing fails, reading is about to
            task.add_done_callback(lambda t: t.cancelled() or t.exception())
        try:
            while True:
                said = await talk.lines.next()
                if "bye" in said:
                    known.wait = self._again_s  # they'll be back by themselves
                    break
                if self._hear(known, said):
                    await asyncio.sleep(0.01)  # so nobody can keep us busy with their news
        except ERRORS:
            # At once, unless it's one that only hangs up.
            known.wait = 0.0 if time.monotonic() - talk.began > 5 else max(known.wait, 1.0)
        finally:
            for task in work:
                task.cancel()
            talk.conn.close(0, b"")
            if known.talk is talk:
                known.talk = None
                self._on(event="peer", id=known.id, there=False)

    def _hear(self, known: _Known, said: Mapping[str, Any]) -> bool:
        if "state" in said:
            if not isinstance(said["state"], dict | None):
                raise ConnectionError("not a state")
            self._on(event="state", id=known.id, state=said["state"])
        elif "message" in said:
            n, sealed = _sealed(said)
            self._on(event="message", id=known.id, n=n, sealed=sealed)
        elif "took" in said:
            if type(said["took"]) is not int or said.get("how") not in HOW:
                raise ConnectionError("not an answer")
            self._on(event="took", id=known.id, n=said["took"], how=said["how"])
        else:
            return False
        return True

    def _end(self, known: _Known) -> None:
        if known.dial:
            known.dial.cancel()
        if known.talk:
            known.talk.task.cancel()

    def _forget(self, known: _Known) -> None:
        self._end(known)
        if known.task:
            known.task.cancel()


def _hello(said: Mapping[str, Any]) -> tuple[str, int]:
    match said.get("hello"):
        case {"start": str(start), "dial": int(dial)} if len(start) <= 64:
            return start, dial
    raise ConnectionError("no hello")
