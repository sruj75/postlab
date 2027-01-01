"""Only connected people's Macs get in, and the engine knows whose request it is."""

import asyncio
import contextlib
import socket
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor

import httpx
import iroh
import pytest
import uvicorn

from postlab.tunnel import accept, endpoint
from postlab.tunnel.people import People

from .conftest import eventually


def new_mac(make_dialer):
    """(a dialer that keeps its identity, its ID)"""
    d = make_dialer(identity=endpoint.new_identity())
    return d, str(endpoint.run(d.endpoint()).result(10).id())


def url_of(dialer, host):
    port = endpoint.run(dialer.open(host.id, addresses=host.addresses)).result(10)
    return f"http://127.0.0.1:{port}"


@pytest.fixture
def people():
    return People()


@pytest.fixture
def whose(people):
    """Answers each request with the person it's from. ``whose.held`` keeps /slow waiting."""
    held = threading.Event()

    async def app(scope, receive, send):
        if scope["type"] != "http":
            return
        who = people.at(scope["client"][1]) or "nobody"
        await asyncio.sleep(0.002)
        while scope["path"] == "/slow" and not held.is_set():
            await asyncio.sleep(0.02)
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": who.encode()})

    sock = socket.create_server(("127.0.0.1", 0))
    server = uvicorn.Server(uvicorn.Config(app, log_level="error", lifespan="off"))
    thread = threading.Thread(target=server.run, args=([sock],), daemon=True)
    thread.start()
    app.port, app.held = sock.getsockname()[1], held
    yield app
    held.set()
    server.should_exit = True
    thread.join(10)


def test_a_mac_is_known_by_the_same_id_after_a_restart(make_dialer):
    identity = endpoint.new_identity()
    one, two = (make_dialer(identity=identity) for _ in range(2))
    ids = {str(endpoint.run(d.endpoint()).result(10).id()) for d in (one, two)}
    assert len(ids) == 1


def test_a_stranger_never_reaches_the_engine(make_host, make_dialer, upstream, people):
    host = make_host(people=people)
    (friend, friends_mac), (stranger, _) = new_mac(make_dialer), new_mac(make_dialer)
    assert_closed(url_of(friend, host))  # nobody was named yet
    people.set({friends_mac: "rahul"})
    assert httpx.get(url_of(friend, host) + "/friend").text == "ok"
    assert_closed(url_of(stranger, host))
    assert upstream.requests == ["/friend"]


def assert_closed(url):
    with pytest.raises(httpx.TransportError):
        httpx.get(url, timeout=10)


def test_whoever_is_removed_is_cut_off_in_the_middle_of_a_request(
    make_host, make_dialer, whose, people
):
    host = make_host(whose.port, people=people)
    (rahul, a), (priya, b) = new_mac(make_dialer), new_mac(make_dialer)
    people.set({a: "rahul", b: "priya"})
    with ThreadPoolExecutor() as pool:
        cut = pool.submit(httpx.get, url_of(rahul, host) + "/slow", timeout=20)
        kept = pool.submit(httpx.get, url_of(priya, host) + "/slow", timeout=20)
        assert eventually(lambda: len(people._ports) == 2)
        people.set({b: "priya"})
        assert isinstance(cut.exception(5), httpx.TransportError)
        assert_closed(url_of(rahul, host))
        whose.held.set()
        assert kept.result(5).text == "priya"


def test_eight_people_at_once_are_never_mixed_up(make_host, make_dialer, whose, people):
    host = make_host(whose.port, people=people)
    macs = [new_mac(make_dialer) for _ in range(8)]
    people.set({mac: f"person {n}" for n, (_, mac) in enumerate(macs)})
    urls = [url_of(d, host) for d, _ in macs]

    def ask(n):
        got = set()
        for _ in range(6):  # new connections, and more than one request on each
            with httpx.Client(headers={"X-Person": "person 0"}) as c:
                got |= {c.get(urls[n]).text for _ in range(5)}
        return got

    with ThreadPoolExecutor(8) as pool:
        assert list(pool.map(ask, range(8))) == [{f"person {n}"} for n in range(8)]
    assert httpx.get(f"http://127.0.0.1:{whose.port}").text == "nobody"
    assert eventually(lambda: not people._ports)


def test_fifty_people_with_two_macs_each_while_some_come_and_go(
    make_host, make_dialer, whose, people
):
    host = make_host(whose.port, people=people)
    keys = [endpoint.new_identity() for _ in range(100)]
    macs = [str(iroh.SecretKey.from_bytes(key).public()) for key in keys]
    people.set({mac: f"person {n // 2}" for n, mac in enumerate(macs)})
    urls = [url_of(make_dialer(identity=key), host) for key in keys]
    with ThreadPoolExecutor(100) as pool, contextlib.ExitStack() as clients:
        # Everybody keeps a connection open, as PostLab does.
        kept = [clients.enter_context(httpx.Client(timeout=20)) for _ in macs]

        def ask(n):
            return kept[n].get(urls[n]).text == f"person {n // 2}"

        def come_and_go(n):
            """Gone without a word, and back at once, so its old connection is still there."""
            for _ in range(3):
                urls[n] = url_of(make_dialer(identity=keys[n]), host)
                kept[n] = clients.enter_context(httpx.Client(timeout=20))
                assert ask(n)
            return True

        assert all(pool.map(ask, range(100)))
        stay = {p.conn.stable_id() for p in host.acceptor._peers if p.mac in macs[20:]}
        assert len(stay) == 80
        busy = [pool.submit(ask, n) for n in range(20, 100) for _ in range(3)]
        assert all(pool.map(come_and_go, range(20)))
        assert all(asked.result(20) for asked in busy)
        # None of the others was put out to make room.
        assert stay <= {p.conn.stable_id() for p in host.acceptor._peers}


def test_there_can_be_as_many_known_macs_as_there_are(
    make_host, make_dialer, whose, people, monkeypatch
):
    monkeypatch.setattr(accept, "MAX_CONNECTIONS", 4)
    host = make_host(whose.port, people=people)
    macs = [new_mac(make_dialer) for _ in range(12)]
    people.set({mac: f"person {n}" for n, (_, mac) in enumerate(macs)})
    with contextlib.ExitStack() as clients:
        for n, (dialer, _) in enumerate(macs):
            client = clients.enter_context(httpx.Client(timeout=20))
            assert client.get(url_of(dialer, host)).text == f"person {n}"
        assert len({p.mac for p in host.acceptor._peers}) == 12  # nobody was put out


def test_whoever_doesnt_say_who_they_are_makes_room_for_the_next(people, monkeypatch):
    monkeypatch.setattr(accept, "MAX_CONNECTIONS", 4)
    ended = []

    class Silent:
        def __init__(self, n):
            self.n = n

        async def accept(self):
            try:
                await asyncio.Event().wait()
            finally:
                ended.append(self.n)

    class Endpoint:
        def __init__(self):
            self.left = [Silent(n) for n in range(10)]

        async def accept_next(self):
            await asyncio.sleep(0)
            return self.left.pop(0) if self.left else None

        async def close(self):
            pass

    async def go():
        acceptor = accept.Acceptor(Endpoint(), 1, people=people)
        await acceptor.run()
        await asyncio.sleep(0.01)
        assert (len(acceptor._peers), ended) == (4, list(range(6)))
        await acceptor.close()

    asyncio.run(go())


def test_enough_open_files_for_all_of_them():
    code = (
        "import resource as r; from postlab.tunnel import endpoint; "
        "r.setrlimit(r.RLIMIT_NOFILE, (256, r.getrlimit(r.RLIMIT_NOFILE)[1])); "
        "endpoint.allow_many_files(); print(r.getrlimit(r.RLIMIT_NOFILE)[0])"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=30)
    assert int(out.stdout) >= 4096, out.stderr
