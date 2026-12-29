"""Two iroh endpoints on this machine, no relay and no lookup: nothing here uses the internet."""

import contextlib
import hashlib
import http.server
import threading
import time

import pytest

from postlab.net import endpoint
from postlab.net.accept import Acceptor
from postlab.net.dial import Dialer


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def _reply(self, body: bytes):
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.server.requests.append(self.path)
        if self.path.startswith("/bytes/"):
            return self._reply(bytes(range(256)) * (int(self.path[7:]) // 256))
        if self.path == "/slow":  # headers and one byte now, the rest much later
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"a")
            self.wfile.flush()
            self.server.release.wait(20)
            with contextlib.suppress(OSError):
                self.wfile.write(b"b")
            return None
        return self._reply(b"ok")

    def do_POST(self):
        self.server.requests.append(self.path)
        left, digest = int(self.headers["Content-Length"]), hashlib.sha256()
        while left:
            data = self.rfile.read(min(left, 1 << 20))
            digest.update(data)
            left -= len(data)
        self._reply(digest.hexdigest().encode())


@pytest.fixture
def upstream():
    """Stands in for the engine's HTTP server."""
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    server.requests, server.release = [], threading.Event()
    threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
    yield server
    server.release.set()
    server.shutdown()
    server.server_close()


class Host:
    """A host's iroh side in front of ``port``. ``restart()`` keeps its identity."""

    def __init__(self, port: int, **limits):
        self.port, self.limits, self.identity = port, limits, endpoint.new_identity()
        self.start()

    def start(self):
        self.endpoint = endpoint.run(
            endpoint.bind(identity=self.identity, relay="off", alpns=[endpoint.ALPN])
        ).result(10)
        self.id = str(self.endpoint.id())
        self.addresses = self.endpoint.addr().direct_addresses()
        self.acceptor = Acceptor(self.endpoint, self.port, **self.limits)
        self.task = endpoint.run(self.acceptor.run())

    def stop(self):
        endpoint.run(self.acceptor.close()).result(10)


@pytest.fixture
def make_host(upstream):
    hosts = []

    def make(port=None, **limits):
        hosts.append(Host(port or upstream.server_port, **limits))
        return hosts[-1]

    yield make
    for host in hosts:
        host.stop()


@pytest.fixture
def make_dialer():
    dialers = []

    def make(**how):
        seen = []
        dialers.append(Dialer(relay="off", on_path=lambda **path: seen.append(path), **how))
        dialers[-1].seen = seen
        return dialers[-1]

    yield make
    for d in dialers:
        endpoint.run(d.shutdown()).result(10)


@pytest.fixture
def dialer(make_dialer):
    return make_dialer()


@pytest.fixture
def tunnel(make_host, dialer):
    """(host, dialer, local port) of a working tunnel to ``upstream``."""
    host = make_host()
    port = endpoint.run(dialer.open(host.id, addresses=host.addresses)).result(10)
    return host, dialer, port


def eventually(check, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(0.02)
    return False
