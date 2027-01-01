"""``python -m postlab.gateway``: the app's helper process, driven the way the app drives it."""

import asyncio
import json
import socket
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
import tinker

from postlab.gateway import __main__ as gateway

from ..conftest import KEY, serve_engine
from .conftest import BASE, TOKEN
from .test_saving import train

IDLE = Path(__file__).parents[3] / "desktop/crates/core/tests/fixtures/info_idle.json"


class Helper:
    def __init__(self, jobs, *extra):
        self.jobs, self.lines = jobs, []
        self.proc = subprocess.Popen(
            [sys.executable, "-I", "-m", "postlab.gateway", "--jobs", jobs, "--port", "0", *extra],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )

    def send(self, **command):
        self.proc.stdin.write(json.dumps(command) + "\n")
        self.proc.stdin.flush()

    def next(self, kind):
        while line := self.proc.stdout.readline():
            self.lines.append(line)
            event = json.loads(line)
            if event["event"] == kind:
                return event
        raise AssertionError(self.proc.stderr.read())

    def ready(self):
        self.send(cmd="key", key=TOKEN)
        self.url = f"http://127.0.0.1:{self.next('ready')['port']}"
        return self

    def use(self, ask, url, name="Asha's MacBook", id="mac-1"):
        self.send(cmd="use", ask=ask["ask"], url=url, key=KEY, id=id, name=name)

    def client(self, **kw):
        return tinker.ServiceClient(base_url=self.url, api_key=TOKEN, **kw)

    def quit(self):
        self.proc.stdin.close()
        self.lines += self.proc.stdout.readlines()
        assert self.proc.wait(20) == 0, self.proc.stderr.read()


@pytest.fixture
def start(tmp_path):
    helpers = []

    def start():
        helpers.append(Helper(tmp_path / "jobs"))
        return helpers[-1].ready()

    yield start
    for h in helpers:
        h.proc.kill()
        h.proc.wait(5)


def create(helper, **kw):
    """The call waits until the app has answered, so it's made on the side."""
    return helper.client(**kw).create_lora_training_client(base_model=BASE, rank=4, seed=1)


def busy(url):
    headers = {"Authorization": f"Bearer {KEY}"}
    return httpx.get(f"{url}/v1/info", headers=headers).json()["busy"]


def test_asks_for_a_mac_and_goes_on_from_a_state_after_a_restart(start, engine_url, tmp_path):
    one = start()
    making = create(one, display_name="my first")
    ask = one.next("need_mac")
    assert (ask["name"], ask["base_model"]) == ("my first", BASE)
    assert ask["only"] is None and ask["refused"] is None
    one.use(ask, engine_url)
    tc = making.result()
    train(tc, 2)
    path = tc.save_state("two").result().path
    expected = train(tc, 2)
    one.quit()
    assert not busy(engine_url)
    assert json.loads(one.lines[-1])["progress"]["why"] == "PostLab was quit."
    assert KEY not in "".join(one.lines) and KEY not in one.proc.stderr.read()

    two = start()
    making = two.client().create_training_client_from_state_with_optimizer(path)
    ask = two.next("need_mac")
    assert ask["only"] is None  # the state is here
    two.use(ask, engine_url)
    assert train(making.result(), 2) == pytest.approx(expected, abs=1e-5)


def test_no_mac_and_the_script_gets_every_reason(start):
    helper = start()
    making = create(helper)
    why = "No Mac can take this run. Asha's MacBook: on battery. Ravi's iMac: busy with a job."
    helper.send(cmd="none", ask=helper.next("need_mac")["ask"], why=why, room_gb=12.0)
    with pytest.raises(tinker.RequestFailedError, match="on battery.*busy with a job"):
        making.result()
    assert helper.next("progress")["progress"] == {
        "event": "error",
        "code": "no_mac",
        "message": why,
    }


def test_every_mac_is_busy_and_the_run_waits(start, engine_url):
    helper = start()
    making = create(helper, display_name="patient")
    why = "Asha's MacBook: busy with a job."
    ask = helper.next("need_mac")
    helper.send(cmd="none", ask=ask["ask"], why=why, room_gb=12.0, wait=True)
    waiting = {"event": "waiting", "reason": "no_mac", "why": why}
    assert helper.next("progress")["progress"] == waiting
    helper.use(helper.next("need_mac"), engine_url)
    train(making.result(), 1)
    second = create(helper)
    assert helper.next("need_mac")["taken"] == ["mac-1"]
    del second


def test_a_model_too_big_for_every_mac_names_the_biggest_that_fits(start):
    helper = start()
    making = helper.client().create_lora_training_client(base_model="Qwen/Qwen3-14B")
    why = "No Mac could take this job. Asha's MacBook: not enough memory for this model."
    helper.send(cmd="none", ask=helper.next("need_mac")["ask"], why=why, room_gb=6.0)
    with pytest.raises(tinker.RequestFailedError, match="online now is Qwen/Qwen3-4B-Instruct"):
        making.result()


def test_the_models_listed_are_those_that_fit_a_mac_online_now(start):
    helper = start()
    client = helper.client()
    with ThreadPoolExecutor() as side:
        asking = side.submit(client.get_server_capabilities)
        helper.send(cmd="room", ask=helper.next("room")["ask"], rooms_gb=[1.5, 1.2])
        listed = asking.result(10).supported_models
    names = [m.model_name for m in listed]
    assert names == ["Qwen/Qwen2.5-0.5B-Instruct", "Qwen/Qwen3-0.6B"]


def test_stopped_while_waiting_for_a_mac(start, engine_url):
    helper = start()
    making = create(helper)
    ask = helper.next("need_mac")
    helper.send(cmd="stop", id=ask["id"])
    helper.use(ask, engine_url)  # the app had just found one
    with pytest.raises(tinker.RequestFailedError, match="You stopped this run"):
        making.result()
    assert helper.next("progress")["progress"]["event"] == "cancelled"
    assert not busy(engine_url)


def test_quit_while_waiting_for_a_mac(start):
    helper = start()
    create(helper)
    helper.next("need_mac")
    helper.quit()


def test_a_new_key_ends_the_old_one(start):
    helper = start()
    healthz = f"{helper.url}/api/v1/healthz"
    assert httpx.get(healthz, headers={"X-API-Key": TOKEN}).status_code == 200
    helper.send(cmd="key", key="tml-postlab-another-0123456789")
    helper.send(cmd="stop", id="nothing")
    new = {"X-API-Key": "tml-postlab-another-0123456789"}
    while httpx.get(healthz, headers=new).status_code != 200:
        pass
    assert httpx.get(healthz, headers={"X-API-Key": TOKEN}).status_code == 401


def test_a_bad_command_changes_nothing_and_shows_no_key(start):
    helper = start()
    helper.send(cmd="use", ask="x", key=KEY)
    helper.quit()
    said = helper.proc.stderr.read()
    assert "bad command" in said and KEY not in said


def test_the_port_is_taken(tmp_path):
    with socket.create_server(("127.0.0.1", 0)) as other:
        port = other.getsockname()[1]
        helper = Helper(tmp_path / "jobs", "--port", str(port))
        assert helper.proc.wait(20) == 1
        assert f"Port {port} is already in use" in helper.proc.stderr.read()


def test_it_knows_which_macs_there_are(tmp_path):
    """As the app says it (desktop/crates/core/tests/app.rs)."""
    helper = gateway.Helper(tmp_path)
    says = json.loads(IDLE.read_text()) | {"stays": 0.8, "has_gb": {}, "something": "new"}
    asha = {"id": "a", "name": "Asha's Air", "url": "http://127.0.0.1:1", "key": "k", "says": says}
    ben = {"id": "b", "name": "Ben's", "url": None, "key": "", "says": None, "holds_ours": True}
    own = {"id": "c", "url": "http://127.0.0.1:2", "key": "k", "free": True, "room_gb": 6.0}
    about = {"version": "0.5.0", "new": False, "own": own, "own_for": ["j_3"]}
    assert helper.macs.new and not helper.macs.macs
    helper.handle(json.dumps({"cmd": "macs", "macs": [asha, ben], **about}))
    there, gone = helper.macs.macs
    assert (there.says.room, gone.says, helper.macs.own.room_gb) == (6.0, None, 6.0)


def test_two_macs_and_the_first_says_no(start, tmp_path, engine_url):
    with serve_engine(tmp_path / "other") as other:
        body = {"base_model": BASE, "rank": 4}
        headers = {"Authorization": f"Bearer {KEY}"}
        httpx.post(f"{engine_url}/v1/sessions", json=body, headers=headers).raise_for_status()
        helper = start()
        making = create(helper)
        helper.use(helper.next("need_mac"), engine_url)
        ask = helper.next("need_mac")
        assert ask["refused"] == "busy"
        helper.use(ask, other, "Ravi's iMac", "mac-2")
        train(making.result(), 1)


def test_it_asks_the_app_for_an_idle_mac(tmp_path, capsys):
    """In the words that the app knows (desktop/crates/core/tests/gateway.rs)."""
    run = SimpleNamespace(base_model=BASE, journal=SimpleNamespace(id="j_1"), tokens_left=5e4)

    async def go():
        helper = gateway.Helper(tmp_path)
        found = []
        for reply in (
            {"cmd": "none", "why": "No other Mac is idle.", "room_gb": 0.0, "wait": False},
            {
                "cmd": "use",
                "url": "http://127.0.0.1:1",
                "key": KEY,
                "id": "b",
                "name": "Mini",
                "facts": {"room_gb": 5.3, "speed": 97.0, "stays": None},
            },
        ):
            asking = asyncio.create_task(helper.find_helper(run, ["a"], True))
            await asyncio.sleep(0)
            asked = json.loads(capsys.readouterr().out)
            helper.handle(json.dumps({"ask": asked.pop("ask"), **reply}))
            assert asked == {
                "event": "need_helper",
                "id": "j_1",
                "base_model": BASE,
                "not_on": ["a"],
                "part": True,
                "tokens": 5e4,
            }
            found.append(await asking)
        assert found[0] is None and (found[1].id, found[1].name) == ("b", "Mini")
        assert (found[1].facts.room_gb, found[1].facts.speed) == (5.3, 97.0)

    asyncio.run(go())


def test_the_users_own_mac_only_if_it_must_be_and_they_agree(tmp_path, monkeypatch):
    """Qwen 3 8B takes about 9 GB, and more if it's shared out."""
    run = SimpleNamespace(base_model="Qwen/Qwen3-8B", lora={"rank": 8})
    took = []

    async def split(_model, _rank, macs):
        took.append([mac.place.id for mac in macs])
        return ["hands"]

    monkeypatch.setattr(gateway, "split", split)

    def ask(rooms, own=None, allowed=False, free=True, wait=False):
        def part(name, room):
            about = {"id": name, "name": name, "facts": {"room_gb": room}, "free": free}
            return gateway.Part(url="http://a", key="k", **about)

        answer = gateway.NoMac(
            cmd="none",
            ask=1,
            why="No.",
            room_gb=max(rooms),
            together=[part(f"m{i}", room) for i, room in enumerate(rooms)],
            own=None if own is None else part("own", own),
            own_allowed=allowed,
            wait=wait,
        )
        helper = gateway.Helper(tmp_path)
        return asyncio.run(helper._together(run, answer))

    with pytest.raises(gateway.NeedsOwnMac, match="It will be slow to use meanwhile"):
        ask([5.2], own=5.2)
    ask([5.2], own=5.2, allowed=True)
    ask([5.2, 5.2], own=5.2, allowed=True)
    assert took == [["m0", "own"], ["m0", "m1"]]  # not when the others can without it
    with pytest.raises(gateway.Refused, match="all Macs together have room") as e:
        ask([2.0], own=2.0)
    assert not isinstance(e.value, gateway.NoMacNow)
    with pytest.raises(gateway.NoMacNow, match="some are busy"):
        ask([5.2], own=5.2, allowed=True, free=False)
    # One of them could hold it, once its owner's apps need less: nobody is asked for more then.
    took.clear()
    ask([5.2, 5.2], wait=True)
    assert took == [["m0", "m1"]]
    for more in ({}, {"own": 5.2}):
        with pytest.raises(gateway.NoMacNow, match="^No.$"):
            ask([5.2], wait=True, **more)


def test_a_run_that_waits_for_memory_may_be_split_meanwhile(tmp_path, monkeypatch):
    """Two Macs that could each hold it if their owners' apps needed less, and may never."""
    run = SimpleNamespace(
        base_model=BASE, name=None, not_there=[], tokens_left=5e4, lora={"rank": 8},
        journal=SimpleNamespace(id="j_1"),
    )  # fmt: skip
    helper = gateway.Helper(tmp_path)
    helper.runs = SimpleNamespace(taken=lambda _: [])
    split = []

    async def asked(*_, **__):
        return answer

    async def together(_run, its):
        split.append(its)
        return ["hands"]

    monkeypatch.setattr(helper, "_ask", asked)
    monkeypatch.setattr(helper, "_together", together)
    about = {"cmd": "none", "ask": 1, "why": "No.", "room_gb": 5.2, "wait": True}
    answer = gateway.NoMac(**about)
    with pytest.raises(gateway.NoMacNow):
        asyncio.run(helper.find_place(run, None, None))
    facts = {"id": "m", "name": "m", "facts": {"room_gb": 3.0}, "free": True}
    answer = gateway.NoMac(**about, together=[gateway.Part(url="http://a", key="k", **facts)] * 2)
    assert asyncio.run(helper.find_place(run, None, None)) == ["hands"] and split == [answer]
