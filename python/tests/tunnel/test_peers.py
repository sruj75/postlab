"""Macs that know each other keep one connection, tell each other everything over it, and let
strangers hand over one message."""

import asyncio
import time

import iroh
import pytest

from postlab.tunnel import endpoint, internet, peers
from postlab.tunnel.dial import Dialer
from postlab.tunnel.peers import Peers

from .conftest import eventually

BEAT = 0.1


def run(coro, timeout=10):
    return endpoint.run(coro).result(timeout)


async def call(f, *args):
    return f(*args)


class Mac:
    """One Mac's helper, without the process around it. ``events`` is what its app would hear."""

    def __init__(self, identity=None, **how):
        self.identity, self.how = identity or endpoint.new_identity(), {"beat_s": BEAT, **how}
        self.id = str(iroh.SecretKey.from_bytes(self.identity).public())
        self.start()

    def start(self):
        self.events, self.addresses = [], []
        self.dialer = Dialer(relay="off", identity=self.identity, alpns=peers.ALPNS)
        self.peers = Peers(self.dialer, lambda **event: self.events.append(event), **self.how)
        self.addresses = run(self.dialer.endpoint()).addr().direct_addresses()
        self.running = endpoint.run(self.peers.run())
        assert eventually(lambda: self.events == [{"event": "listening", "id": self.id}])
        self.events.clear()

    def knows(self, *macs):
        run(call(self.peers.know, {mac.id: mac.addresses for mac in macs}))

    def do(self, name, *args):
        return run(call(getattr(self.peers, name), *args))

    def quit(self):
        run(self.peers.close())
        run(self.dialer.shutdown())

    def heard(self, event, **what):
        return [e for e in self.events if e["event"] == event and what.items() <= e.items()]

    def sees(self, mac):
        there = self.heard("peer", id=mac.id)
        return bool(there) and there[-1]["there"]


@pytest.fixture
def make_mac():
    macs = []

    def make(**how):
        macs.append(Mac(**how))
        return macs[-1]

    yield make
    for mac in macs:
        mac.quit()


@pytest.fixture
def two(make_mac):
    """Two Macs that know each other, connected."""
    a, b = make_mac(), make_mac()
    a.knows(b)
    b.knows(a)
    assert eventually(lambda: a.sees(b) and b.sees(a))
    return a, b


def talks(mac):
    return [p.talk for p in mac.peers._known.values() if p.talk is not None]


def test_two_that_know_each_other_connect_by_themselves(two):
    # Whoever made the connection always knows how it goes.
    (ours,) = [mac for mac in two if talks(mac)[0].dialled]
    assert eventually(lambda: ours.heard("peer", kind="direct"))
    assert ours.heard("peer")[-1]["rtt_ms"] >= 0


def test_the_one_that_comes_later_is_seen_at_once(make_mac):
    # It asks everybody itself, so nobody has to go on asking who's off.
    a = make_mac(again_s=60)
    later = Mac(beat_s=BEAT)
    later.quit()
    a.knows(later)
    time.sleep(0.5)
    assert not a.sees(later)
    later.start()
    began = time.monotonic()
    later.knows(a)
    assert eventually(lambda: a.sees(later) and later.sees(a))
    assert time.monotonic() - began < 2
    later.quit()


def test_both_contacting_each_other_at_once_leaves_one_connection(make_mac):
    macs = [make_mac() for _ in range(6)]
    for mac in macs:
        endpoint.run(call(mac.peers.know, {m.id: m.addresses for m in macs if m is not mac}))
    assert eventually(lambda: all(a.sees(b) for a in macs for b in macs if a is not b), 15)
    time.sleep(5 * BEAT)
    for mac in macs:
        assert len(talks(mac)) == 5
        # Nobody was gone in between, and both sides mean the same connection.
        assert not mac.heard("peer", there=False)
    ours = sum(t.dialled for mac in macs for t in talks(mac))
    assert ours == 6 * 5 // 2


def test_theyre_there_even_if_iroh_doesnt_say_how_theyre_reached(make_mac, monkeypatch):
    async def says_nothing(conn, report):
        await conn.closed()

    monkeypatch.setattr(peers, "watch_paths", says_nothing)
    a, b = make_mac(), make_mac()
    a.knows(b)
    b.knows(a)
    assert eventually(lambda: a.sees(b) and b.sees(a))


def test_somebody_who_isnt_known_is_turned_away(make_mac):
    a, stranger = make_mac(), make_mac()
    stranger.knows(a)
    time.sleep(1)
    assert not a.events and not stranger.heard("peer", there=True)
    a.knows(stranger)  # and now they are
    assert eventually(lambda: a.sees(stranger) and stranger.sees(a))


def test_whoever_isnt_known_any_more_is_cut_off_at_once(two):
    a, b = two
    a.knows()
    assert eventually(lambda: not b.sees(a), 1)
    a.do("say", b.id, {"for": "nobody"})
    time.sleep(5 * BEAT)
    assert not b.heard("state", state={"for": "nobody"}) and not b.sees(a)


def test_what_one_says_the_other_hears(two):
    a, b = two
    a.do("say", b.id, {"busy": False})
    a.do("say", b.id, {"busy": True})
    assert eventually(lambda: b.heard("state", id=a.id, state={"busy": True}))
    assert [e["state"] for e in b.heard("state", id=a.id)][-2:] == [{"busy": False}, {"busy": True}]


def test_what_was_said_before_is_heard_when_they_connect(make_mac):
    a, b = make_mac(), make_mac()
    a.knows(b)
    a.do("say", b.id, {"chip": "Apple M2"})
    b.knows(a)
    assert eventually(lambda: b.heard("state", id=a.id, state={"chip": "Apple M2"}))
    assert eventually(lambda: a.heard("state", id=b.id, state=None))  # it has said nothing


def test_messages_arrive_in_order_and_their_answers_come_back(two):
    a, b = two
    for n in range(20):
        a.do("send", b.id, n, f"sealed {n}")
    assert eventually(lambda: len(b.heard("message")) == 20)
    assert [(e["id"], e["n"], e["sealed"]) for e in b.heard("message")] == [
        (a.id, n, f"sealed {n}") for n in range(20)
    ]
    b.do("took", a.id, 7, "saved")
    b.do("took", a.id, 8, "ended")
    assert eventually(lambda: len(a.heard("took")) == 2)
    assert [(e["id"], e["n"], e["how"]) for e in a.heard("took")] == [
        (b.id, 7, "saved"),
        (b.id, 8, "ended"),
    ]


def test_quitting_is_seen_at_once(two):
    a, b = two
    began = time.monotonic()
    b.quit()
    assert eventually(lambda: not a.sees(b), 1)
    assert time.monotonic() - began < 0.5
    b.start()
    b.knows(a)
    assert eventually(lambda: a.sees(b) and b.sees(a))


def test_nobody_is_missed_while_nothing_happens(two):
    a, b = two
    time.sleep(20 * BEAT)
    assert not a.heard("peer", there=False) and not b.heard("peer", there=False)


@pytest.mark.parametrize("line", [b"no json\n", b"[]\n", b"x" * 9000, b'{"message":1}\n'])
def test_nonsense_ends_the_connection_and_nothing_else(two, line):
    a, b = two
    talks(b)[0].send_raw(line)
    assert eventually(lambda: a.heard("peer", there=False))
    assert eventually(lambda: a.sees(b) and b.sees(a))


def test_a_line_from_a_newer_version_is_passed_over(two):
    a, b = two
    talks(b)[0].send_raw(b'{"dance":[1,2]}\n')
    b.do("say", a.id, {"n": 2})
    assert eventually(lambda: a.heard("state", state={"n": 2}))
    assert not a.heard("peer", there=False)


# Strangers


def test_a_stranger_hands_over_one_message_and_hears_what_became_of_it(make_mac):
    a, stranger = make_mac(), make_mac()
    stranger.do("ask", a.id, 5, "sealed", a.addresses)
    assert eventually(lambda: a.heard("stranger"))
    (asked,) = a.heard("stranger")
    assert (asked["id"], asked["sealed"]) == (stranger.id, "sealed")
    a.do("answer", asked["n"], "saved")
    assert eventually(lambda: stranger.heard("took", id=a.id, n=5, how="saved"))
    assert not a.heard("peer") and not stranger.heard("peer")
    time.sleep(0.3)
    assert len(a.heard("stranger")) == 1  # it doesn't ask again


def test_a_stranger_goes_on_asking_until_it_gets_through(make_mac):
    a, stranger = make_mac(), make_mac(ask_again_s=0.2)
    a.quit()
    stranger.do("ask", a.id, 1, "sealed", a.addresses)
    time.sleep(0.5)
    a.start()
    stranger.do("ask", a.id, 1, "sealed", a.addresses)  # its new address, which iroh looks up
    assert eventually(lambda: a.heard("stranger"), 15)
    a.do("answer", a.heard("stranger")[0]["n"], "later")
    assert eventually(lambda: len(a.heard("stranger")) >= 2)
    stranger.do("stop_asking", 1)
    time.sleep(0.5)
    asked = len(a.heard("stranger"))
    time.sleep(1)
    assert len(a.heard("stranger")) == asked


async def _knock(to, alpn, line, dialer=None):
    """What somebody with a program of their own could send. Returns what came back."""
    its_own = dialer is None
    dialer = dialer or Dialer(relay="off", identity=endpoint.new_identity())
    try:
        ep = await dialer.endpoint()
        addr = iroh.EndpointAddr(iroh.EndpointId.from_string(to.id), None, to.addresses)
        conn = await ep.connect(addr, alpn)
        bi = await conn.open_bi()
        await bi.send().write_all(line)
        async with asyncio.timeout(3):
            return await bi.recv().read(1000)
    except (iroh.IrohError, TimeoutError):
        return b""
    finally:
        if its_own:
            await dialer.shutdown()


@pytest.mark.parametrize(
    "line", [b"x" * 9000, b"[]\n", b'{"state":{}}\n', b'{"message":1,"sealed":7}\n']
    + [b'{"message":1,"sealed":"' + b"x" * 6000 + b'"}\n']
)  # fmt: skip
def test_a_stranger_gets_nothing_else(make_mac, line):
    a = make_mac()
    assert run(_knock(a, peers.INVITE, line)) == b""
    assert run(_knock(a, peers.PEOPLE, line)) == b""
    assert a.events == []


def test_strangers_that_only_hold_on_dont_keep_anybody_out(make_mac, monkeypatch):
    monkeypatch.setattr(peers, "MOST_UNKNOWN", 8)
    monkeypatch.setattr(peers, "STRANGER_S", 1.0)
    a, friend, invited = make_mac(), make_mac(), make_mac(ask_again_s=0.2)
    crowd = [endpoint.run(_knock(a, peers.INVITE, b'{"mess')) for _ in range(30)]
    a.knows(friend)
    friend.knows(a)
    assert eventually(lambda: a.sees(friend) and friend.sees(a), 5)
    assert len(a.peers._strangers) <= peers.MOST_STRANGERS
    for asked in crowd:
        asked.result(20)
    invited.do("ask", a.id, 1, "sealed", a.addresses)
    assert eventually(lambda: a.heard("stranger", id=invited.id), 5)
    assert a.sees(friend) and not a.heard("peer", there=False)


def test_somebody_we_know_gets_through_however_many_strangers_there_are(make_mac, monkeypatch):
    monkeypatch.setattr(peers, "MOST_STRANGERS", 0)
    a, friend, stranger = make_mac(), make_mac(), make_mac()
    a.knows(friend)  # and the friend has just ended it
    friend.do("ask", a.id, 1, "goodbye", a.addresses)
    stranger.do("ask", a.id, 1, "hello", a.addresses)
    assert eventually(lambda: a.heard("stranger", id=friend.id), 5)
    time.sleep(0.5)
    assert not a.heard("stranger", id=stranger.id)


def test_somebody_we_know_cant_fill_the_door_either(make_mac):
    a, stranger = make_mac(), make_mac()
    one = Dialer(relay="off", identity=endpoint.new_identity())
    run(one.endpoint())
    a.do("know", {one.id: []})
    crowd = [endpoint.run(_knock(a, peers.INVITE, b'{"mess', one)) for _ in range(12)]
    assert eventually(lambda: len(a.peers._strangers) == peers.MOST_OF_ONE)
    stranger.do("ask", a.id, 1, "hello", a.addresses)
    assert eventually(lambda: a.heard("stranger", id=stranger.id), 5)
    assert len(a.peers._strangers) <= peers.MOST_OF_ONE + 1
    for asked in crowd:
        asked.result(20)
    run(one.shutdown())


def test_whoever_was_off_is_asked_as_soon_as_they_show_up(make_mac):
    a = make_mac(ask_again_s=60)
    b = make_mac()
    addresses = b.addresses
    b.quit()
    a.do("ask", b.id, 1, "goodbye", addresses)
    asking = a.peers._asks[1]
    time.sleep(1)  # it's trying, and would for 20 s
    b.start()
    asking.addresses = b.addresses  # which iroh looks up
    b.knows(a)  # a doesn't know b any more, so it's turned away
    assert eventually(lambda: b.heard("stranger", id=a.id), 2)


def test_numbers_of_strangers_arent_used_again_after_a_restart(two):
    a, b = two
    numbers = []
    for _ in range(2):
        b.do("ask", a.id, 1, "sealed", a.addresses)
        assert eventually(lambda: a.heard("stranger"), 5)
        numbers.append(a.heard("stranger")[0]["n"])
        a.quit()
        a.start()
    assert abs(numbers[0] - numbers[1]) > 1


# Sleep and wake


def test_asleep_it_says_goodbye_and_awake_it_contacts_everybody(two):
    a, b = two
    run(b.peers.sleep())
    assert eventually(lambda: not a.sees(b), 0.5)
    time.sleep(5 * BEAT)
    assert not a.sees(b)  # nobody wakes it
    run(b.peers.wake())
    assert eventually(lambda: a.sees(b) and b.sees(a), 2)


def test_on_a_new_network_whoever_is_off_is_contacted_at_once(make_mac, monkeypatch):
    path = ["10.0.0.5"]
    monkeypatch.setattr(internet, "LOOK_S", 0.02)
    monkeypatch.setattr(internet, "routes", lambda: tuple(path))
    a, b, c = make_mac(), make_mac(), make_mac()
    a.knows(b, c)
    b.knows(a)
    assert eventually(lambda: a.sees(b) and b.sees(a))
    known, calls = a.peers._known[c.id], a.peers._last_dial
    known.wait = 60.0
    run(call(known.again.set))
    assert eventually(lambda: a.peers._last_dial > calls and not known.dial, 5)
    calls = a.peers._last_dial  # the next one would be in a minute
    path.clear()
    time.sleep(0.5)
    assert a.peers._last_dial == calls  # nowhere to go
    path.append("172.20.10.2")  # a hotspot
    assert eventually(lambda: a.peers._last_dial > calls, 2)
    c.knows(a)
    assert eventually(lambda: a.sees(c), 5)
    assert not a.heard("peer", there=False)  # a connection that still works is kept


def test_after_a_goodbye_the_other_one_tries_again_now_and_then(make_mac):
    # Nobody has to: whoever slept contacts us. But that can get lost.
    a, b = make_mac(again_s=0.5), make_mac(again_s=0.5)
    a.knows(b)
    b.knows(a)
    assert eventually(lambda: a.sees(b) and b.sees(a))
    run(b.peers.sleep())
    assert eventually(lambda: not a.sees(b))
    b.peers._asleep = False  # awake, and it didn't contact anybody
    b.peers._known[a.id].wait = 60.0
    assert eventually(lambda: a.sees(b), 3)


def test_one_that_hangs_up_at_once_isnt_called_all_the_time(two):
    a, b = two
    for _ in range(3):
        assert eventually(lambda: a.sees(b) and b.sees(a), 8)
        talks(b)[0].send_raw(b"nonsense\n")
        assert eventually(lambda: not a.sees(b))
    dials = a.peers._last_dial + b.peers._last_dial
    time.sleep(1)
    assert a.peers._last_dial + b.peers._last_dial <= dials + 3
