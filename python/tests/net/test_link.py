"""``python -m postlab.link``: the app's helper process, driven the way the app drives it."""

import base64
import json
import socket
import subprocess
import sys

import httpx
import iroh
import pytest

from postlab.net import endpoint
from postlab.net.people import People


class Link:
    def __init__(self, *extra):
        self.proc = subprocess.Popen(
            [sys.executable, "-I", "-m", "postlab.link", "--relay", "off", *extra],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.paths = []

    def send(self, line):
        self.proc.stdin.write((line if isinstance(line, str) else json.dumps(line)) + "\n")
        self.proc.stdin.flush()

    def next(self, *events):
        while line := self.proc.stdout.readline():
            event = json.loads(line)
            if event["event"] == "path":
                self.paths.append(event)
            if event["event"] in events:
                return event
        raise AssertionError(self.proc.stderr.read())

    def open(self, host, port=0):
        self.send({"cmd": "open", "id": host.id, "port": port, "addresses": host.addresses})
        return self.next("link_open", "link_error")


@pytest.fixture
def link():
    link = Link()
    yield link
    link.proc.kill()
    link.proc.wait(5)


def ok(port):
    return httpx.get(f"http://127.0.0.1:{port}", timeout=5).text == "ok"


def test_open_two_hosts_and_see_their_paths(link, make_host):
    one, two = make_host(), make_host()
    a, b = link.open(one), link.open(two)
    assert (a["id"], b["id"]) == (one.id, two.id) and a["port"] != b["port"]
    assert ok(a["port"]) and ok(b["port"])
    first, second = link.next("path"), link.next("path")
    assert {first["id"], second["id"]} == {one.id, two.id}
    assert first["kind"] == second["kind"] == "direct" and first["rtt_ms"] >= 0


def test_close_then_open_on_the_same_port(link, make_host):
    host = make_host()
    port = link.open(host)["port"]
    link.send({"cmd": "close", "id": host.id})
    assert link.next("link_closed")["id"] == host.id
    with pytest.raises(OSError):
        socket.create_connection(("127.0.0.1", port), timeout=1)
    assert link.open(host, port)["port"] == port
    assert ok(port)


def test_a_new_helper_takes_over_the_old_ones_port(link, make_host):
    host = make_host()
    port = link.open(host)["port"]
    assert ok(port)
    link.proc.kill()
    link.proc.wait(5)
    again = Link()
    try:
        assert again.open(host, port)["port"] == port
        assert ok(port)
    finally:
        again.proc.kill()
        again.proc.wait(5)


def test_a_taken_port_is_an_error_and_the_helper_carries_on(link, make_host):
    host = make_host()
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        error = link.open(host, taken.getsockname()[1])
    assert error["event"] == "link_error" and error["id"] == host.id
    assert ok(link.open(host)["port"])


@pytest.mark.parametrize(
    "line",
    ["not json", "[]", "{}", '{"cmd":"fly"}', '{"cmd":"open","id":"zz"}']
    + ['{"cmd":"open"}', '{"cmd":"open","id":"%s","port":"x"}' % ("a" * 64)],
)
def test_bad_lines_are_errors_and_the_helper_carries_on(link, make_host, line):
    link.send(line)
    assert link.next("link_error")["message"]
    assert ok(link.open(make_host())["port"])


def test_only_this_mac_can_use_the_ports(link, make_host):
    port = link.open(make_host())["port"]
    out = subprocess.run(
        ["lsof", "-nP", "-a", "-p", str(link.proc.pid), "-iTCP", "-sTCP:LISTEN", "-Fn"],
        capture_output=True,
        text=True,
    ).stdout
    assert [ln for ln in out.splitlines() if ln[0] == "n"] == [f"n127.0.0.1:{port}"]


def test_it_ends_when_the_app_closes_its_stdin(link, make_host):
    ok(link.open(make_host())["port"])
    link.proc.stdin.close()
    assert link.proc.wait(5) == 0


def test_it_ends_with_the_app():
    app = subprocess.Popen(["/bin/sleep", "30"])
    link = Link("--parent-pid", str(app.pid))
    app.kill()
    app.wait()
    assert link.proc.wait(10) == 0


def test_an_unreachable_host_is_reported_as_no_path(link):
    nobody = str(iroh.SecretKey.generate().public())
    link.send({"cmd": "open", "id": nobody, "addresses": []})
    port = link.next("link_open")["port"]
    with pytest.raises(httpx.TransportError):
        httpx.get(f"http://127.0.0.1:{port}", timeout=30)
    assert link.next("path")["kind"] == "none"


def test_hosts_know_a_link_by_its_identity_file(make_host, tmp_path):
    identity = endpoint.new_identity()
    file = tmp_path / "identity"
    file.write_text(base64.urlsafe_b64encode(identity).decode().rstrip("="))
    file.chmod(0o600)
    people = People()
    people.set({str(iroh.SecretKey.from_bytes(identity).public()): "rahul"})
    host = make_host(people=people)
    known, unknown = Link("--identity-file", str(file)), Link()
    try:
        assert ok(known.open(host)["port"])
        with pytest.raises(httpx.TransportError):
            ok(unknown.open(host)["port"])
    finally:
        for link in (known, unknown):
            link.proc.kill()
            link.proc.wait(5)
