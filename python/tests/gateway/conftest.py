"""The gateway in front of a real engine (tiny model), and the official ``tinker`` SDK."""

import asyncio
import json

import pytest
import tinker

from postlab.gateway.api import create_app
from postlab.gateway.place import Place
from postlab.gateway.runs import Runs

from ..conftest import KEY, EngineServer

TOKEN = "tml-postlab-test-0123456789"
BASE = "unsloth/tiny-bnb-4bit"


class Gateway:
    def __init__(self, engine, jobs):
        self.engine, self.jobs = engine, jobs
        self.events = []
        self.runs = Runs(self.find_place, jobs, lambda **event: self.events.append(event))
        self.server = EngineServer(app=create_app(lambda: TOKEN, self.runs, self.room_gb))
        self.url = self.server.url

    async def find_place(self, _run, _only, _refused):
        self.loop = asyncio.get_running_loop()
        return Place(self.engine.url, KEY, "Asha's MacBook", "mac-1")

    async def room_gb(self):
        return 2.0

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


@pytest.fixture
def gateway(tmp_path):
    engine = EngineServer(tmp_path / "sessions")
    g = Gateway(engine, tmp_path / "jobs")
    yield g
    g.server.stop()
    engine.stop()
