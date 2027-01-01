"""The gateway in front of a real engine (tiny model), and the official ``tinker`` SDK."""

import asyncio
import contextlib
import copy
import json
import socket
import threading
import time

import httpx
import pytest
import tinker

from postlab.engine.app import create_app as engine_app
from postlab.engine.part import cut
from postlab.gateway.api import create_app
from postlab.network import Network
from postlab.network.network import NoMacNow
from postlab.network.place import Place
from postlab.network.team import Hand
from postlab.runs.runs import Runs

from ..conftest import KEY, SLOW, EngineServer, hang_up
from ..engine.conftest import tiny_factory

Place.in_a_test = True
TOKEN = "tml-postlab-test-0123456789"
BASE = "unsloth/tiny-bnb-4bit"


class Gateway:
    def __init__(self, engine, jobs):
        self.engine, self.jobs = engine, jobs
        self.events = []
        self.network = Network(jobs.with_name("speeds.json"))
        self.network.find, self.network.rooms_gb = self.find, self.rooms_gb
        self.runs = Runs(self.network, jobs, lambda **event: self.events.append(event))
        self.runs.getting_help = True  # no Mac helps
        app = create_app(lambda: TOKEN, self.runs)
        self.recordings = app.state.recordings
        self.server = EngineServer(app=app)
        self.url = self.server.url

    async def find(self, _need, _only, _said_no):
        self.loop = asyncio.get_running_loop()
        return [Hand(Place(self.engine.url, KEY, "Asha's MacBook", "mac-1"))]

    async def rooms_gb(self):
        return [2.0]

    def stop_run(self):
        """**Stop** in the app."""
        self.loop.call_soon_threadsafe(self.runs.stop, self.runs.active.journal.id)

    def client(self, **kw):
        return tinker.ServiceClient(base_url=self.url, api_key=TOKEN, **kw)

    def progress(self, kind=None):
        """The newest run's events."""
        folder = max(self.jobs.glob("*/progress.jsonl"), key=lambda f: f.stat().st_mtime_ns)
        events = [json.loads(line) for line in folder.read_text().splitlines()]
        return [e for e in events if kind in (None, e["event"])]


class Wire:
    """The way to a Mac, which can be cut: its connections break, and new ones are refused."""

    def __init__(self, port):
        self.to, self.open = port, []
        self.server = socket.create_server(("127.0.0.1", 0))
        self.port = self.server.getsockname()[1]
        threading.Thread(target=self._accept, args=(self.server,), daemon=True).start()

    def _accept(self, server):
        while True:
            try:
                a, _ = server.accept()
            except OSError:
                return
            b = socket.create_connection(("127.0.0.1", self.to))
            for s in (a, b):
                s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            self.open += [a, b]
            for x, y in ((a, b), (b, a)):
                threading.Thread(target=self._copy, args=(x, y), daemon=True).start()

    @staticmethod
    def _copy(x, y):
        with contextlib.suppress(OSError):
            while data := x.recv(65536):
                y.sendall(data)
        hang_up(x, y)

    def cut(self):
        hang_up(self.server, *self.open)
        self.open = []

    def mend(self):
        self.server = socket.create_server(("127.0.0.1", self.port))
        threading.Thread(target=self._accept, args=(self.server,), daemon=True).start()


def tiny_copies(count=2):
    """The same tiny model for every Mac. Making it needs PyTorch's seed, and there's one of that
    per process, while here several Macs are in one."""
    model, tokenizer = tiny_factory(count=count)("")

    def factory(_, layers=None):
        mine = copy.deepcopy(model)
        return mine if layers is None else cut(mine, layers), tokenizer

    return factory


class Leaves:
    """An engine whose Mac goes away at the ``nth`` call of a kind: before it, during it, or after
    it, when the answer is lost."""

    def __init__(self, folder, layers=2):
        self.app = engine_app(KEY, tiny_copies(layers), sessions_dir=folder)
        self.state = self.app.state
        self.call, self.nth, self.moment, self.cut = None, 1, "before", lambda: None
        self.wrote = 0  # groups of answers

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["path"] == "/v1/answers":
            self.wrote += 1
        if scope["type"] != "http" or not self.call or not scope["path"].endswith(self.call):
            return await self.app(scope, receive, send)
        self.nth -= 1
        if self.nth != 0:
            return await self.app(scope, receive, send)
        if self.moment == "before":
            return self.cut()

        async def nowhere(_):
            pass

        doing = asyncio.create_task(self.app(scope, receive, nowhere))
        if self.moment == "after":
            await asyncio.wait([doing])
        self.cut()
        await asyncio.wait([doing])


class Macs(Gateway):
    """Several Macs that come and go. ``find`` picks as Network does."""

    def __init__(self, folder, count):
        self.apps = [Leaves(folder / f"mac-{i}") for i in range(count)]
        self.engines = [EngineServer(app=app) for app in self.apps]
        self.online = set(range(count))
        self.wires = [Wire(e.port) for e in self.engines]
        super().__init__(None, folder / "jobs")

    async def find(self, need, only, _said_no):
        self.loop = asyncio.get_running_loop()
        no = {*need.taken, *need.not_on}
        helping = []
        for i in sorted(self.online):
            mac, engine = f"mac-{i}", self.engines[i].engine
            if only not in (None, mac) or mac in no or engine.loading:
                continue
            if engine.session is None:
                return [Hand(self.place(i))]
            if engine.session.request.helping:
                helping.append(i)  # it gives way, but an idle one is better
        if helping:
            return [Hand(self.place(helping[0]))]
        raise NoMacNow("Every Mac is busy or gone.")

    def place(self, i):
        return Place(f"http://127.0.0.1:{self.wires[i].port}", KEY, f"Mac {i}", f"mac-{i}")

    def leave(self, i):
        """For good, or until it's back. Its engine doesn't know."""
        self.online.discard(i)
        self.wires[i].cut()

    def back(self, i):
        self.wires[i].mend()
        self.online.add(i)

    def owner_is_back(self, i):
        """Its app tells its engine."""
        self.online.discard(i)
        server = self.engines[i]
        server.engine.store.owner = lambda _: "a friend"
        r = httpx.put(
            f"http://127.0.0.1:{server.port}/v1/offer",
            json={"available": False, "room_gb": 1.0},
            headers={"Authorization": f"Bearer {KEY}"},
        )
        assert r.status_code == 200, r.text

    def leaves_at(self, i, call, nth, moment):
        app = self.apps[i]
        app.cut = lambda: self.leave(i)
        app.call, app.nth, app.moment = call, nth, moment

    def busy(self):
        return [i for i, e in enumerate(self.engines) if e.engine.session is not None]

    def close(self):
        self.server.stop()
        for wire in self.wires:
            wire.cut()
        for engine in self.engines:
            engine.stop()


def until(what, seconds=10):
    end = time.monotonic() + seconds * SLOW
    while not what():
        assert time.monotonic() < end, "it never happened"
        time.sleep(0.02)


@pytest.fixture
def quickly(monkeypatch):
    """The same waits, only shorter."""
    monkeypatch.setattr("postlab.network.network.SAME_MAC_S", 0.3)
    monkeypatch.setattr("postlab.network.network.WAIT_S", 0.1)
    monkeypatch.setattr("postlab.network.network.QUIET_S", 0.5)
    monkeypatch.setattr("postlab.network.place.RETRY_BUDGET_S", 0.3)


@pytest.fixture
def macs(tmp_path, quickly):
    made = []

    def make(count):
        made.append(Macs(tmp_path, count))
        return made[-1]

    yield make
    for one in made:
        one.close()


@pytest.fixture
def gateway(tmp_path):
    engine = EngineServer(tmp_path / "sessions")
    g = Gateway(engine, tmp_path / "jobs")
    yield g
    g.server.stop()
    engine.stop()
