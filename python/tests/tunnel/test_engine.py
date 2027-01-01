"""The real engine process, reached over iroh by its identity (relay off: no internet)."""

import base64
import ipaddress
import json
import signal
import subprocess
import sys
import types

import httpx
import pytest

from postlab._keys import read_identity
from postlab.tunnel import endpoint, host, internet

from .conftest import eventually

KEY = "k" * 32


def private_file(path, text, mode=0o600):
    path.write_text(text)
    path.chmod(mode)
    return path


@pytest.fixture
def identity(tmp_path):
    raw = endpoint.new_identity()
    text = base64.urlsafe_b64encode(raw).decode().rstrip("=")
    return private_file(tmp_path / "identity", text)


@pytest.fixture
def start_engine(tmp_path, identity):
    key = private_file(tmp_path / "key", KEY)
    procs = []

    def start(*extra):
        proc = subprocess.Popen(
            [sys.executable, "-I", "-m", "postlab.engine", "--key-file", str(key)]
            + ["--port", "0", "--identity-file", str(identity), "--relay", "off", *extra],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        procs.append(proc)
        events = {}
        while not {"engine_ready", "network"} <= events.keys():
            line = proc.stdout.readline()
            assert line, proc.stderr.read()
            events[json.loads(line)["event"]] = json.loads(line)
        return proc, events

    yield start
    for proc in procs:
        proc.kill()
        proc.wait(10)


def reach(dialer, network):
    port = endpoint.run(dialer.open(network["endpoint_id"], addresses=network["addresses"])).result(
        5
    )
    return f"http://127.0.0.1:{port}/v1"


def test_the_engine_is_reached_by_its_id_and_still_wants_the_key(start_engine, dialer):
    _, events = start_engine()
    network = events["network"]
    assert network["online"] is False and network["relay"] is None  # the relay is off here
    url = reach(dialer, network)
    assert httpx.get(f"{url}/health").json()["ok"] is True
    assert httpx.get(f"{url}/info").status_code == 401
    wrong = {"Authorization": "Bearer " + "x" * 32}
    assert httpx.get(f"{url}/info", headers=wrong).status_code == 401
    right = {"Authorization": f"Bearer {KEY}"}
    assert httpx.get(f"{url}/info", headers=right).json()["busy"] is False


def test_with_connections_only_named_macs_get_in_and_without_the_key(
    start_engine, dialer, make_dialer
):
    proc, events = start_engine("--connections")
    here = {
        "base_url": f"http://127.0.0.1:{events['engine_ready']['port']}/v1",
        "headers": {"Authorization": f"Bearer {KEY}"},
    }
    friend = make_dialer(identity=endpoint.new_identity())
    mac = str(endpoint.run(friend.endpoint()).result(10).id())
    with httpx.Client(**here) as app:
        with pytest.raises(httpx.TransportError):
            httpx.get(f"{reach(friend, events['network'])}/health")
        assert app.put("/people", json={"macs": {mac: "rahul-id"}}).is_success
        url = reach(friend, events["network"])
        assert httpx.get(f"{url}/info").json()["busy"] is False
        assert httpx.put(f"{url}/people", json={"macs": {}}).status_code == 404
        with pytest.raises(httpx.TransportError):
            httpx.get(f"{reach(dialer, events['network'])}/health", headers=here["headers"])
        assert app.put("/people", json={"macs": {}}).is_success
        with pytest.raises(httpx.TransportError):
            httpx.get(f"{url}/info")
    proc.terminate()
    out, err = proc.communicate(timeout=10)
    assert "rahul-id" not in out + err and mac not in out + err


def test_same_identity_same_id_after_a_restart(start_engine):
    first, events = start_engine()
    first.terminate()
    first.wait(10)
    _, again = start_engine()
    assert again["network"]["endpoint_id"] == events["network"]["endpoint_id"]


def test_stopping_the_engine_tells_the_renter_at_once(start_engine, dialer):
    proc, events = start_engine()
    url = reach(dialer, events["network"])
    assert httpx.get(f"{url}/health").status_code == 200
    conn = dialer._links[events["network"]["endpoint_id"]].conn
    assert conn.close_reason() is None
    proc.send_signal(signal.SIGTERM)
    assert eventually(lambda: conn.close_reason() is not None, 3)
    proc.wait(5)


def test_secrets_are_never_printed(start_engine, dialer, identity):
    proc, events = start_engine()
    httpx.get(f"{reach(dialer, events['network'])}/info")
    proc.terminate()
    out, err = proc.communicate(timeout=10)
    text = json.dumps(events) + out + err
    raw = read_identity(identity)
    for secret in (KEY, identity.read_text(), raw.hex()):
        assert secret not in text


def test_without_an_identity_there_is_no_iroh(tmp_path):
    key = private_file(tmp_path / "key", KEY)
    code = (
        "import sys, postlab.engine.__main__ as m\n"
        "m._Server.run = lambda self, sockets: print('iroh' in sys.modules)\n"
        f"m.main(['--key-file', {str(key)!r}, '--port', '0'])\n"
    )
    out = subprocess.check_output([sys.executable, "-I", "-c", code], text=True)
    assert out.strip() == "False"


@pytest.mark.parametrize("text", ["", "short", "!" * 43, "A" * 60])
def test_a_bad_identity_file_is_refused(tmp_path, text):
    with pytest.raises(SystemExit):
        read_identity(private_file(tmp_path / "i", text))


def test_an_identity_file_others_can_read_is_refused(identity):
    identity.chmod(0o644)
    with pytest.raises(SystemExit):
        read_identity(identity)


def test_a_failed_start_is_reported_and_tried_again(monkeypatch, upstream):
    """No network at launch: say so, keep trying, and come up when it works."""
    real, calls, seen = endpoint.bind, [], []

    async def flaky(**kw):
        calls.append(1)
        if len(calls) < 3:
            raise OSError("no network")
        return await real(**kw)

    monkeypatch.setattr(endpoint, "bind", flaky)
    monkeypatch.setattr(host, "RETRY_S", 0.05)
    raw = endpoint.new_identity()
    h = host.Host(raw, upstream.server_port, relay="off", on_network=lambda **n: seen.append(n))
    h.start()
    assert eventually(lambda: len(seen) == 2)
    h.stop()
    assert len(calls) == 3
    assert seen[0]["online"] is False and seen[0]["addresses"] == []
    assert seen[0]["endpoint_id"] == seen[1]["endpoint_id"] and seen[1]["addresses"]


def test_losing_the_network_is_said_even_while_iroh_calls_its_relay_connected(
    monkeypatch, upstream
):
    """Two Macs, 2026-12-24: a host with no network still said "Reachable from anywhere"."""
    relay = types.SimpleNamespace(url="https://relay.example/", is_connected=True)
    monkeypatch.setattr(host.iroh.Endpoint, "home_relay_status", lambda self: [relay])
    changes = []

    async def network_change(self):
        changes.append(1)

    monkeypatch.setattr(host.iroh.Endpoint, "network_change", network_change)
    monkeypatch.setattr(internet, "LOOK_S", 0.02)
    path = ["10.0.0.5"]
    monkeypatch.setattr(internet, "routes", lambda: tuple(path))
    seen = []
    h = host.Host(
        endpoint.new_identity(),
        upstream.server_port,
        relay="off",
        on_network=lambda **n: seen.append(n["online"]),
    )
    h.start()
    assert eventually(lambda: seen == [True])
    path.clear()
    assert eventually(lambda: seen == [True, False])
    path.append("172.20.10.2")  # a hotspot
    assert eventually(lambda: seen == [True, False, True])
    h.stop()
    assert len(changes) == 2


def test_routes_are_this_macs_own_addresses():
    for address in internet.routes():
        assert not ipaddress.ip_address(address).is_loopback
        assert not ipaddress.ip_address(address).is_link_local


@pytest.mark.relay
def test_public_relay_brings_the_host_online(start_engine):
    proc, _ = start_engine("--relay", "public")
    while (event := json.loads(proc.stdout.readline())).get("online") is not True:
        pass
    assert event["event"] == "network" and event["relay"].startswith("https://")
