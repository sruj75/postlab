"""``python -m postlab.link``: the app's helper process, driven the way the app drives it."""

import base64
import json
import signal
import socket
import subprocess
import sys
import threading
import time

import httpx
import iroh
import pytest

from postlab.net import endpoint
from postlab.net.people import People


class Link:
    def __init__(self, *extra, relay="off", under=()):
        self.proc = subprocess.Popen(
            [*under, sys.executable, "-I", "-m", "postlab.link", "--relay", relay, *extra],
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


# Everybody we know. Two helpers on this Mac, each a program of its own, as in the app.


class Friend:
    """Somebody's helper, that can be killed, frozen and started again."""

    def __init__(self, tmp_path, **how):
        self.how = how  # it's started
        identity = endpoint.new_identity()
        self.id = str(iroh.SecretKey.from_bytes(identity).public())
        self.file = tmp_path / self.id
        self.file.write_text(base64.urlsafe_b64encode(identity).decode().rstrip("="))
        self.file.chmod(0o600)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.start()

    def start(self):
        bind = f"127.0.0.1:{self.port}"
        self.link = Link("--identity-file", str(self.file), "--bind", bind, **self.how)
        self.events, self.ready = [], threading.Condition()
        threading.Thread(target=self._listen, args=(self.link.proc,), daemon=True).start()

    def _listen(self, proc):
        for line in proc.stdout:
            with self.ready:
                self.events.append((time.monotonic(), json.loads(line)))
                self.ready.notify_all()

    def knows(self, *friends):
        self.send("peers", macs={f.id: [f"127.0.0.1:{f.port}"] for f in friends})

    def send(self, cmd, **more):
        self.link.send({"cmd": cmd, **more})

    def hears(self, event, timeout=5.0, since=0.0, **what):
        """The first event like this one after ``since``, and when it came."""
        wanted = {"event": event, **what}

        def found():
            return next(
                ((t, e) for t, e in self.events if t > since and wanted.items() <= e.items()), None
            )

        with self.ready:
            assert self.ready.wait_for(found, timeout), f"no {wanted} in {self.events}"
            return found()

    def signal(self, name):
        self.link.proc.send_signal(name)
        return time.monotonic()


@pytest.fixture
def make_friend(tmp_path):
    made = []

    def make(**how):
        made.append(Friend(tmp_path, **how))
        return made[-1]

    yield make
    for friend in made:
        friend.link.proc.kill()
        friend.link.proc.wait(5)


@pytest.fixture
def friends(make_friend):
    a, b = make_friend(), make_friend()
    a.knows(b)
    b.knows(a)
    a.hears("peer", id=b.id, there=True, kind="direct", timeout=10)
    b.hears("peer", id=a.id, there=True, timeout=10)
    return a, b


def test_two_helpers_tell_each_other_how_they_are_and_carry_messages(friends):
    a, b = friends
    a.send("say", id=b.id, state={"chip": "Apple M2", "name": "ünï\u2028"})
    b.hears("state", id=a.id, state={"chip": "Apple M2", "name": "ünï\u2028"})
    a.send("send", id=b.id, n=3, sealed="c2VhbGVk")
    b.hears("message", id=a.id, n=3, sealed="c2VhbGVk")
    b.send("took", id=a.id, n=3, how="saved")
    a.hears("took", id=b.id, n=3, how="saved")


def test_a_stranger_reaches_the_app_and_hears_its_answer(make_friend):
    a, b = make_friend(), make_friend()
    b.send("ask", id=a.id, n=9, sealed="c2VhbGVk", addresses=[f"127.0.0.1:{a.port}"])
    _, asked = a.hears("stranger", id=b.id, sealed="c2VhbGVk", timeout=10)
    a.send("answer", n=asked["n"], how="ended")
    b.hears("took", id=a.id, n=9, how="ended")


def test_a_killed_one_is_gone_within_seconds_and_back_at_once(friends):
    a, b = friends
    a.send("say", id=b.id, state={"n": 1})
    killed = b.signal(signal.SIGKILL)
    gone, _ = a.hears("peer", id=b.id, there=False, since=killed)
    assert 2 < gone - killed < 5
    b.start()
    began = time.monotonic()
    b.knows(a)
    b.hears("state", id=a.id, state={"n": 1})
    back, _ = a.hears("peer", id=b.id, there=True, since=gone)
    assert back - began < 3


def test_one_that_starts_again_before_it_was_missed_is_back_at_once(friends):
    a, b = friends
    a.send("say", id=b.id, state={"n": 1})
    b.signal(signal.SIGKILL)
    b.link.proc.wait(5)
    b.start()
    began = time.monotonic()
    b.knows(a)
    heard, _ = b.hears("state", id=a.id, state={"n": 1})
    assert heard - began < 2


@pytest.mark.parametrize("asleep_s", [8, 38])
def test_a_frozen_one_is_gone_and_back_by_itself(friends, asleep_s):
    # Like a Mac that slept without having said so. 38 s is longer than iroh keeps a connection.
    a, b = friends
    frozen = b.signal(signal.SIGSTOP)
    gone, _ = a.hears("peer", id=b.id, there=False, since=frozen)
    assert gone - frozen < 5
    time.sleep(asleep_s - (time.monotonic() - frozen))
    awake = b.signal(signal.SIGCONT)
    back, _ = a.hears("peer", id=b.id, there=True, since=awake)
    assert back - awake < 5
    b.hears("peer", id=a.id, there=True, since=awake)


def test_goodbye_before_sleep_and_everybody_again_after(friends):
    a, b = friends
    asked = time.monotonic()
    b.send("sleep")
    said, _ = b.hears("asleep", since=asked)
    gone, _ = a.hears("peer", id=b.id, there=False, since=asked)
    assert max(said, gone) - asked < 1
    b.send("wake")
    back, _ = a.hears("peer", id=b.id, there=True, since=gone)
    assert back - gone < 2


def test_quitting_says_goodbye(friends):
    a, b = friends
    quit_at = time.monotonic()
    b.link.proc.stdin.close()
    gone, _ = a.hears("peer", id=b.id, there=False, since=quit_at)
    assert gone - quit_at < 1 and b.link.proc.wait(5) == 0


# macOS lets it send nothing directly, except to look up names.
NOTHING_DIRECT = '(version 1)(allow default)(deny network-outbound (remote udp "*:*"))'
NOTHING_DIRECT += '(allow network-outbound (remote udp "*:53"))'


@pytest.mark.relay
def test_through_a_relay_its_seen_to_be_there_and_to_be_gone(make_friend):
    a = make_friend(relay="public")
    b = make_friend(relay="public", under=["sandbox-exec", "-p", NOTHING_DIRECT])
    a.send("peers", macs={b.id: []})
    b.send("peers", macs={a.id: []})
    a.hears("peer", id=b.id, there=True, kind="relay", timeout=30)
    b.hears("peer", id=a.id, there=True, kind="relay", timeout=30)
    time.sleep(12)  # beats have to be noticed on both sides
    for friend in (a, b):
        assert not [e for _, e in friend.events if e["event"] == "peer" and not e["there"]]
    b.signal(signal.SIGSTOP)
    frozen = time.monotonic()
    gone, _ = a.hears("peer", id=b.id, there=False, since=frozen, timeout=6)
    b.signal(signal.SIGCONT)
    a.hears("peer", id=b.id, there=True, since=gone, timeout=10)
    print(f"gone after {gone - frozen:.1f} s")
