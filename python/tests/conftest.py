"""Shared fixture: a real engine (tiny model) on a random localhost port, in a thread."""

import contextlib
import os
import socket
import threading
import time

import pytest
import uvicorn

from postlab.engine.app import create_app

from .engine.conftest import tiny_factory

KEY = "sdk-test-key-0123456789"


@pytest.fixture(autouse=True)
def private_home(tmp_path_factory, monkeypatch):
    """Tests (and engines they spawn) never write to the real ~/Library. HF cache stays shared."""
    real_hf = os.environ.get("HF_HOME", os.path.expanduser("~/.cache/huggingface"))
    monkeypatch.setenv("HF_HOME", real_hf)
    monkeypatch.setenv("HOME", str(tmp_path_factory.mktemp("home")))


@contextlib.contextmanager
def serve_engine(sessions_dir=None, app=None):
    """Run an engine (or any ASGI app) until the block exits.

    A second call on the same ``sessions_dir`` is an engine restart.
    """
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    if app is None:
        app = create_app(KEY, tiny_factory(), sessions_dir=sessions_dir)
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.01)
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(5)


@pytest.fixture
def engine_url(tmp_path):
    with serve_engine(tmp_path / "sessions") as url:
        yield url
