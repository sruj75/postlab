"""Shared fixture: a real engine (tiny model) on a random localhost port, in a thread."""

import contextlib
import os
import socket
import sys
import threading
import time

import pytest
import uvicorn

from postlab import _types as types
from postlab._client import Engine
from postlab.engine.app import create_app
from postlab.engine.guards import IS_MAC

from .engine.conftest import datum, tiny_factory
from .stuck import Watch

KEY = "test-key-0123456789"
SLOW = 1 if IS_MAC else 4  # GitHub's computers do other people's work too: they get more time
BASE = "unsloth/tiny-bnb-4bit"
SMALL_MODEL = "unsloth/Qwen2.5-0.5B-Instruct-bnb-4bit"  # a real one, for the slow tests

ROLE = {"system": 1, "user": 2, "assistant": 3}
END = 4


class FakeTokenizer:
    """Chat template: [ROLE, *chars, END] per message; generation prompt appends [3]."""

    def apply_chat_template(self, messages, add_generation_prompt=False, tokenize=True, **_):
        out = []
        for m in messages:
            out += [ROLE[m["role"]], *[10 + ord(c) % 50 for c in m["content"]], END]
        return out + ([ROLE["assistant"]] if add_generation_prompt else [])

    def decode(self, ids, skip_special_tokens=False):
        return "".join(chr(97 + i % 26) for i in ids)


def write_key(tmp_path):
    tmp_path.mkdir(parents=True, exist_ok=True)
    key_file = tmp_path / "key"
    key_file.write_text(KEY)
    key_file.chmod(0o600)
    return key_file


def pytest_addoption(parser):
    parser.addoption("--shard", default="1/1", help="2/6: the second of six parts")
    parser.addoption("--stuck-after", type=int, help="seconds, after which a test is ended")


def pytest_configure(config):
    seconds = config.getoption("--stuck-after")
    config.watch = Watch(seconds) if seconds else None


@pytest.hookimpl(wrapper=True)
def pytest_runtest_protocol(item):
    timer = item.config.watch and item.config.watch(item.nodeid)
    try:
        return (yield)
    finally:
        if timer:
            timer.cancel()


def pytest_collection_modifyitems(config, items):
    """Every sixth test, beginning with the second. All parts together are all tests."""
    part, parts = map(int, config.getoption("--shard").split("/"))
    config.hook.pytest_deselected(items=[t for i, t in enumerate(items) if i % parts != part - 1])
    items[:] = items[part - 1 :: parts]


@pytest.hookimpl(trylast=True)
def pytest_unconfigure(config):
    """Clients and engines of earlier tests may still write to the log in threads of their own. If
    one does while Python ends, Python crashes, after all tests have passed."""
    if (session := config.pluginmanager.get_plugin("session")) is not None:
        sys.stdout.flush()
        os._exit(session.exitstatus)


@pytest.fixture(autouse=True)
def private_home(tmp_path_factory, monkeypatch):
    """Tests (and engines they spawn) never write to the real ~/Library. HF cache stays shared."""
    real_hf = os.environ.get("HF_HOME", os.path.expanduser("~/.cache/huggingface"))
    monkeypatch.setenv("HF_HOME", real_hf)
    monkeypatch.setenv("HOME", str(tmp_path_factory.mktemp("home")))


def hang_up(*sockets):
    """On Linux, closing one isn't enough while another thread waits for something from it."""
    for s in sockets:
        with contextlib.suppress(OSError):
            s.shutdown(socket.SHUT_RDWR)
        s.close()


class EngineServer:
    """An engine (or any ASGI app) in a thread. ``restart()`` keeps the port and the folder."""

    through_iroh = False  # client/conftest.py: ``url`` then leads through an iroh tunnel
    tunnel = None

    def __init__(self, sessions_dir=None, app=None, port=0):
        self.sessions_dir, self.app, self.port = sessions_dir, app, port
        self.start()

    def start(self):
        sock = socket.socket()
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", self.port))
        self.port = sock.getsockname()[1]
        app = self.app or create_app(KEY, tiny_factory(), sessions_dir=self.sessions_dir)
        self.engine = getattr(getattr(app, "state", None), "engine", None)
        self.server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
        self.thread = threading.Thread(
            target=self.server.run, kwargs={"sockets": [sock]}, daemon=True
        )
        self.thread.start()
        while not self.server.started:
            time.sleep(0.01)
        if self.through_iroh and self.tunnel is None:
            self.tunnel = Tunnel(self.port)

    def stop(self):
        self.server.should_exit = True
        self.thread.join(5)

    def restart(self):
        self.stop()
        self.start()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.tunnel.port if self.tunnel else self.port}"


class Tunnel:
    """A host endpoint in front of ``port`` and a renter's localhost port that leads to it."""

    def __init__(self, port):
        from postlab.tunnel import dial, endpoint

        from .tunnel.conftest import Host

        self.run, self.host, self.dialer = endpoint.run, Host(port), dial.Dialer(relay="off")
        self.port = self.run(self.dialer.open(self.host.id, addresses=self.host.addresses)).result(
            5
        )

    def close(self):
        self.run(self.dialer.shutdown()).result(10)
        self.host.stop()


@contextlib.contextmanager
def serve_engine(sessions_dir=None, app=None):
    """Run an engine until the block exits; a second call on the same folder is a restart."""
    server = EngineServer(sessions_dir, app)
    try:
        yield server.url
    finally:
        if server.tunnel:
            server.tunnel.close()
        server.stop()


@pytest.fixture
def engine_url(tmp_path):
    with serve_engine(tmp_path / "sessions") as url:
        yield url


@pytest.fixture
def engine(engine_url):
    return Engine(engine_url, KEY)


def begin(engine, **how):
    """A session's id."""
    ask = types.CreateSessionRequest(base_model=BASE, **{"rank": 4, "seed": 1, **how})
    return engine.post("/v1/sessions", ask, types.CreateSessionResponse).session_id


def gradients(engine, session):
    ask = types.ForwardBackwardRequest(data=[datum([1, 5, 9, 13, 17], 2)], loss_fn="cross_entropy")
    path = f"/v1/sessions/{session}/forward_backward"
    return engine.post(path, ask, types.ForwardBackwardOutput)


def step(engine, session, learning_rate=1e-2):
    ask = types.OptimStepRequest(adam_params=types.AdamParams(learning_rate=learning_rate))
    return engine.post(f"/v1/sessions/{session}/optim_step", ask, types.OptimStepResponse)


def save(engine, session):
    """The path of its adapter."""
    path = f"/v1/sessions/{session}/save_weights_for_sampler"
    return engine.post(path, types.SaveRequest(name="final"), types.SaveWeightsResponse).path
