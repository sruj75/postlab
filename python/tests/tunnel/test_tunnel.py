"""The tunnel carries HTTP byte for byte, survives a dead connection, and holds its limits."""

import asyncio
import hashlib
import socket
import time
from concurrent.futures import ThreadPoolExecutor

import httpx
import iroh
import pytest

from postlab.tunnel import accept, endpoint
from postlab.tunnel.dial import Dialer

from .conftest import eventually


@pytest.mark.parametrize("size", [0, 1, 32 * 2**20])
def test_uploads_arrive_exactly(tunnel, size):
    body = (b"0123456789abcdef" * (size // 16 + 1))[:size]
    r = httpx.post(f"http://127.0.0.1:{tunnel[2]}/up", content=body, timeout=60)
    assert r.text == hashlib.sha256(body).hexdigest()


@pytest.mark.parametrize("size", [0, 256, 32 * 2**20])
def test_downloads_arrive_exactly(tunnel, size):
    r = httpx.get(f"http://127.0.0.1:{tunnel[2]}/bytes/{size}", timeout=60)
    assert r.content == bytes(range(256)) * (size // 256)


def test_eight_requests_at_once_dont_mix(tunnel):
    bodies = [bytes([n]) * (200_000 + n) for n in range(8)]
    with ThreadPoolExecutor(8) as pool:
        got = pool.map(
            lambda b: httpx.post(f"http://127.0.0.1:{tunnel[2]}/", content=b, timeout=60).text,
            bodies,
        )
    assert list(got) == [hashlib.sha256(b).hexdigest() for b in bodies]


def test_one_kept_alive_connection_serves_many_requests(tunnel):
    with httpx.Client(base_url=f"http://127.0.0.1:{tunnel[2]}") as client:
        assert [client.get("/").text for _ in range(20)] == ["ok"] * 20


def test_a_client_that_stops_sending_still_gets_its_answer(tunnel):
    with socket.create_connection(("127.0.0.1", tunnel[2]), timeout=5) as s:
        s.sendall(b"GET / HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n")
        s.shutdown(socket.SHUT_WR)
        answer = b""
        while data := s.recv(4096):
            answer += data
    assert answer.endswith(b"\r\n\r\nok")


def test_a_dead_connection_ends_requests_at_once_and_the_next_one_reconnects(tunnel):
    host, dialer, port = tunnel
    url = f"http://127.0.0.1:{port}"
    with httpx.stream("GET", f"{url}/slow", timeout=30) as r:
        chunks = r.iter_raw()
        assert next(chunks) == b"a"
        began = time.monotonic()
        endpoint.run(dialer.drop(host.id)).result(5)
        with pytest.raises(httpx.TransportError):
            next(chunks)
        assert time.monotonic() - began < 2
    assert httpx.get(url, timeout=10).text == "ok"


def test_a_restarted_host_is_reached_again_on_the_same_port(tunnel):
    host, dialer, port = tunnel
    assert httpx.get(f"http://127.0.0.1:{port}").text == "ok"
    host.stop()
    host.start()  # same identity, new address
    endpoint.run(dialer.open(host.id, addresses=host.addresses)).result(5)
    assert eventually(lambda: _ok(port), 10)


def _ok(port):
    try:
        return httpx.get(f"http://127.0.0.1:{port}", timeout=5).text == "ok"
    except httpx.TransportError:
        return False


def test_an_unreachable_host_fails_the_request_instead_of_hanging():
    dialer = Dialer(relay="off", dial_timeout_s=0.5)
    nobody = str(iroh.SecretKey.generate().public())
    port = endpoint.run(dialer.open(nobody, addresses=["127.0.0.1:9"])).result(5)
    began = time.monotonic()
    with pytest.raises(httpx.TransportError):
        httpx.get(f"http://127.0.0.1:{port}", timeout=10)
    assert time.monotonic() - began < 3
    endpoint.run(dialer.shutdown()).result(5)


def test_requests_to_an_unreachable_host_share_one_dial():
    """The app asks every 15 s; dials one after another would pile up behind an offline host."""
    dialer = Dialer(relay="off", dial_timeout_s=0.6)
    nobody = str(iroh.SecretKey.generate().public())
    port = endpoint.run(dialer.open(nobody, addresses=["127.0.0.1:9"])).result(5)
    began = time.monotonic()
    with ThreadPoolExecutor(6) as pool:
        assert list(pool.map(lambda _: _ok(port), range(6))) == [False] * 6
    assert time.monotonic() - began < 2  # one after another: 3.6 s
    endpoint.run(dialer.shutdown()).result(5)


def test_close_frees_the_port_and_it_can_be_asked_for_again(tunnel):
    host, dialer, port = tunnel
    endpoint.run(dialer.close(host.id)).result(5)
    with pytest.raises(OSError):
        socket.create_connection(("127.0.0.1", port), timeout=1)
    again = endpoint.run(dialer.open(host.id, port=port, addresses=host.addresses)).result(5)
    assert again == port and _ok(port)


def test_two_hosts_at_once(tunnel, make_host):
    _, dialer, port = tunnel
    other = make_host()
    second = endpoint.run(dialer.open(other.id, addresses=other.addresses)).result(5)
    assert second != port and _ok(port) and _ok(second)


# Limits on strangers: a raw iroh client, with no Dialer in between.


async def _raw(host, alpn=endpoint.ALPN):
    ep = await endpoint.bind(relay="off")
    addr = iroh.EndpointAddr(iroh.EndpointId.from_string(host.id), None, host.addresses)
    return ep, await asyncio.wait_for(ep.connect(addr, alpn), 5)


async def _ask(conn, data=b"GET / HTTP/1.1\r\nHost: x\r\n\r\n"):
    bi = await conn.open_bi()
    await bi.send().write_all(data)
    return bi


async def _first_bytes(bi, timeout=5):
    return await asyncio.wait_for(bi.recv().read(4096), timeout)


def test_an_unknown_protocol_is_refused(make_host):
    host = make_host()
    with pytest.raises(iroh.IrohError):
        endpoint.run(_raw(host, b"something/else")).result(10)


def test_half_a_request_header_never_reaches_the_engine_and_is_closed(make_host, upstream):
    host = make_host(header_s=0.3)

    async def go():
        ep, conn = await _raw(host)
        bi = await _ask(conn, b"GET / HTTP/1.1\r\nHost:")
        with pytest.raises(iroh.IrohError):
            await _first_bytes(bi)
        assert (await _first_bytes(await _ask(conn))).startswith(b"HTTP/1.1 200")  # still usable
        await ep.close()

    endpoint.run(go()).result(15)
    assert upstream.requests == ["/"]


def test_a_huge_header_is_closed(make_host, upstream):
    host = make_host()

    async def go():
        ep, conn = await _raw(host)
        with pytest.raises(iroh.IrohError):
            await _first_bytes(await _ask(conn, b"GET /" + b"a" * 200_000))
        await ep.close()

    endpoint.run(go()).result(15)
    assert upstream.requests == []


def test_a_huge_header_that_comes_in_one_piece_isnt_waited_for():
    class OnePiece:
        async def read(self, _):
            if self.pieces:
                return self.pieces.pop()
            await asyncio.Event().wait()

    recv = OnePiece()
    recv.pieces = [b"GET /" + b"a" * 200_000]
    with pytest.raises(ConnectionError):
        asyncio.run(asyncio.wait_for(accept.Acceptor._header(recv), 1))


def test_a_33rd_stream_is_refused(make_host, upstream):
    host = make_host()

    async def go():
        ep, conn = await _raw(host)
        slow = b"GET /slow HTTP/1.1\r\nHost: x\r\n\r\n"
        busy = [await _ask(conn, slow) for _ in range(32)]
        for bi in busy:
            assert (await _first_bytes(bi)).startswith(b"HTTP/1.1 200")
        with pytest.raises(iroh.IrohError):
            await _first_bytes(await _ask(conn))
        await ep.close()

    endpoint.run(go()).result(30)


def test_one_too_many_replaces_the_idlest_but_never_a_busy_one(make_host, upstream, monkeypatch):
    monkeypatch.setattr(accept, "MAX_CONNECTIONS", 8)
    host = make_host()

    async def go():
        clients = [await _raw(host) for _ in range(8)]
        conns = [c for _, c in clients]
        for conn in conns:  # each has been used once; the first is now idle longest
            assert (await _first_bytes(await _ask(conn))).startswith(b"HTTP/1.1 200")
        slow = b"GET /slow HTTP/1.1\r\nHost: x\r\n\r\n"
        await _first_bytes(await _ask(conns[0], slow))  # ...and now it's busy
        clients.append(await _raw(host))
        assert (await _first_bytes(await _ask(clients[-1][1]))).startswith(b"HTTP/1.1 200")
        assert conns[0].close_reason() is None
        await asyncio.wait_for(conns[1].closed(), 5)
        alive = [c for _, c in clients if c.close_reason() is None]
        assert len(alive) == 8
        for conn in alive[1:]:
            await _first_bytes(await _ask(conn, slow))
        with pytest.raises((iroh.IrohError, TimeoutError)):  # all eight are busy
            _, extra = await _raw(host)
            await _first_bytes(await _ask(extra))
        for ep, _ in clients:
            await ep.close()

    endpoint.run(go()).result(40)
