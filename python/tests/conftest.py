"""Shared fixture: a real engine (tiny model) on a random localhost port, in a thread."""

import socket
import threading
import time

import pytest
import uvicorn

from postlab.engine.app import create_app

from .engine.conftest import tiny_factory

KEY = "sdk-test-key-0123456789"


@pytest.fixture
def engine_url():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    config = uvicorn.Config(create_app(KEY, tiny_factory()), log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.01)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(5)
