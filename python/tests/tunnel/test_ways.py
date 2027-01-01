"""Macs that train one run talk with each other directly, though their owners don't know each other
(SPEC-connections: One run on many Macs). Real engines and iroh endpoints, without a relay."""

import asyncio

import httpx
import pytest
import torch

from postlab import _types as types
from postlab._client import APIError
from postlab.engine.app import create_app
from postlab.engine.mail import NoWay
from postlab.network.place import Place
from postlab.network.team import Hand, Team
from postlab.tunnel import endpoint
from postlab.tunnel.host import Host
from postlab.tunnel.people import People
from postlab.tunnel.ways import Ways

from ..conftest import KEY, EngineServer
from ..gateway.conftest import tiny_copies
from ..gateway.test_team import ADAM, COUNT, CREATE, batch
from .conftest import eventually


class Lent:
    """Somebody's Mac: its engine, how it's reached, and the only person it's connected with."""

    def __init__(self, folder, owner):
        self.people, self.heard = People(), {}
        app = create_app(
            KEY, tiny_copies(COUNT), sessions_dir=folder, people=self.people, ways=(ways := Ways())
        )
        self.server = EngineServer(app=app)
        self.engine = app.state.engine
        self.people.set({owner: "owner"})
        self.identity = endpoint.new_identity()
        self.host = Host(
            self.identity, self.server.port, "off", self.heard.update, self.people, ways
        )
        self.host.start()
        assert eventually(lambda: self.heard.get("addresses"))
        self.id = self.heard["endpoint_id"]

    def close(self):
        self.host.stop()
        self.server.stop()


@pytest.fixture
def owner(make_dialer):
    dialer = make_dialer(identity=endpoint.new_identity())
    dialer.mac = str(endpoint.run(dialer.endpoint()).result(10).id())
    return dialer


@pytest.fixture
def lent(tmp_path, owner):
    macs = [Lent(tmp_path / str(i), owner.mac) for i in range(3)]
    yield macs
    for mac in macs:
        mac.close()


def url(dialer, mac):
    port = endpoint.run(dialer.open(mac.id, addresses=mac.heard["addresses"])).result(10)
    return f"http://127.0.0.1:{port}"


async def begin(owner, macs, layers):
    hands = []
    for i, (mac, held) in enumerate(zip(macs, layers, strict=True)):
        place = Place(url(owner, mac), "none", f"Mac {i}", mac.id)
        place.in_a_test = False
        hands.append(Hand(place, held))
    team = Team(hands)
    await team.create(CREATE)
    return team


def weights(mac):
    return torch.cat([p.detach().flatten() for p in mac.engine.session.param_list])


@pytest.mark.parametrize("layers", [[(0, 2), (2, 5), (4, 6)], [None] * 3], ids=["split", "shared"])
def test_they_train_together(owner, lent, layers):
    async def go():
        team = await begin(owner, lent, layers)
        assert all(h.link for h in team.hands[1:])  # there's a direct way, and how fast it is
        for i in range(3):
            await team.batch(batch(i, 12), False)
            await team.optim_step(ADAM)
        if layers[0] is None:
            assert all(torch.equal(weights(lent[0]), weights(mac)) for mac in lent[1:])
        await team.end()
        await team.close()

    asyncio.run(asyncio.wait_for(go(), 60))
    assert eventually(lambda: not any(mac.people._run[1] for mac in lent))


def test_all_they_may_do_is_hand_over_pieces_of_that_run(owner, lent, make_dialer):
    a, b, stranger = lent

    async def go():
        team = await begin(owner, [a, b], [None] * 2)
        return team, [h.session_id for h in team.hands]

    team, (_, session) = asyncio.run(go())
    b.engine.together.mailbox.forget()
    before = weights(b).clone()
    a_calls, c_calls = (
        make_dialer(using=a.host._acceptor._endpoint),
        make_dialer(using=stranger.host._acceptor._endpoint),
    )
    its = url(a_calls, b)
    mail = f"/v1/sessions/{session}/mail/g1-on-0"
    assert httpx.put(its + mail, content=b"x").status_code == 200
    assert b.engine.together.mailbox._here == {"g1-on-0": b"x"}
    others = [
        ("GET", "/v1/info"),
        ("GET", mail),
        ("POST", f"/v1/sessions/{session}/part"),
        ("POST", f"/v1/sessions/{session}/start_over"),
        ("PUT", f"/v1/sessions/{session}/team"),
        ("DELETE", f"/v1/sessions/{session}"),
        ("PUT", "/v1/sessions/s_other/mail/g1-on-0"),
        ("PUT", f"/v1/sessions/{session}/mail/../../people"),
        ("PUT", "/v1/people"),
        ("POST", "/v1/sessions"),
    ]
    for method, path in others:
        assert httpx.request(method, its + path).status_code == 401, path
    with pytest.raises(httpx.TransportError):  # it isn't in that run
        httpx.put(url(c_calls, b) + mail, content=b"x")
    assert torch.equal(before, weights(b))
    # It's over with the run, or when the owner isn't connected any more.
    b.people.works_with("", ())
    with pytest.raises(httpx.TransportError):
        httpx.put(its + mail, content=b"x")
    assert team.hands


def test_an_address_in_a_request_is_never_called(owner, lent):
    """Else whoever runs something here could have this Mac call anything on its own network."""
    (a, *_), seen = lent, []

    async def go():
        async def app(reader, writer):
            seen.append(await reader.read(10))

        server = await asyncio.start_server(app, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        team = await begin(owner, [a], [None])
        hand = team.hands[0]
        there = types.Member(session_id="s", mac="", url=f"http://127.0.0.1:{port}")
        assert await hand.place.reach(hand.session_id, [there]) == [None]
        server.close()

    asyncio.run(go())
    assert not seen


def test_without_a_direct_way_they_dont_train_together(owner, lent, monkeypatch):
    async def none(_conn):
        from postlab.engine.mail import NoWay

        raise NoWay

    monkeypatch.setattr("postlab.tunnel.ways._direct", none)

    async def go():
        with pytest.raises(APIError, match="can't reach each other directly") as e:
            await begin(owner, lent[:2], [(0, 3), (3, 6)])
        assert e.value.code == "no_way" and "http" not in e.value.message

    asyncio.run(go())


def test_a_relay_only_for_tests_and_only_once_no_direct_way_was_found(owner, lent, monkeypatch):
    a, b, _ = lent
    looked = []

    async def never(conn):
        looked.append(conn)
        raise NoWay

    monkeypatch.setattr("postlab.tunnel.ways._direct", never)
    to = types.Member(session_id="s", mac=b.id, addresses=b.heard["addresses"])

    async def reach():
        return [await a.engine.ways.url(to) for _ in range(3)]

    with pytest.raises(NoWay):
        asyncio.run(reach())
    monkeypatch.setenv("POSTLAB_THROUGH_RELAY", "1")
    looked.clear()
    assert len(asyncio.run(reach())) == 3 and len(looked) == 1


def test_the_log_says_why_mail_was_late_but_not_whose_it_was(owner, lent, monkeypatch, capfd):
    a, b, _ = lent
    monkeypatch.setattr("postlab.engine.mail.SLOW_S", 0.0)

    async def go():
        team = await begin(owner, [a, b], [None] * 2)
        await team.batch(batch(0, 12), False)
        b.engine.together.mailbox.put = lambda *_: 1 / 0  # it's wrong there, for a moment
        step = asyncio.create_task(team.optim_step(ADAM))
        await asyncio.sleep(1)
        del b.engine.together.mailbox.put
        await step
        await team.end()
        await team.close()

    asyncio.run(asyncio.wait_for(go(), 60))
    lines = [line for line in capfd.readouterr().err.splitlines() if " mail " in line]
    assert any("answered 500. direct (used)" in line for line in lines)
    assert any("was slow. direct (used)" in line and " lost" in line for line in lines)
    assert not any(secret in line for line in lines for secret in (a.id, b.id, "127.0.0.1", "192."))
