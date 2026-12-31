"""A session that only writes answers for a run on another Mac (SPEC-rl). It's never in the way."""

import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from postlab.engine import sampling
from postlab.engine.app import create_app
from postlab.engine.guards import Guards

from .conftest import tiny_factory
from .test_owners import CREATE, FB, KEY, Mac, code

HELP = {**CREATE, "helping": True}


@pytest.fixture
def mac(tmp_path):
    mac = Mac(tmp_path)
    mac.connect("rahul", "priya")
    return mac


def start(client, what=HELP):
    r = client.post("/v1/sessions", json=what)
    assert r.status_code == 200, r.text
    return r.json()["session_id"]


def ask(client, sid, most=2, **more):
    asks = [{"prompt": [1, 2], "sampling_params": {"max_tokens": most, "seed": 7, "stop": []}}]
    body = {"asks": asks, "base_model": CREATE["base_model"], "session_id": sid, **more}
    return client.post("/v1/answers", json=body)


def info(client):
    about = client.get("/v1/info").json()
    return about["busy"], about["helping"], about["yours"]


def slowly(monkeypatch, begun):
    """Each token takes a moment, so an answer is long enough to be interrupted."""
    pick = sampling.Choice.pick

    def slow(self, *a, **kw):
        begun.set()
        time.sleep(0.01)
        return pick(self, *a, **kw)

    monkeypatch.setattr(sampling.Choice, "pick", slow)


def test_it_writes_the_same_as_a_run_would(mac):
    sid = start(mac.rahul)
    there = ask(mac.rahul, sid, 5).json()["answers"]
    assert info(mac.rahul) == (False, True, True)
    assert info(mac.priya) == (False, True, False)
    run = start(mac.rahul, CREATE)
    assert info(mac.rahul) == (True, False, True)
    assert ask(mac.rahul, run, 5).json()["answers"] == there


def test_it_trains_too_until_somebody_needs_the_mac(mac):
    s = f"/v1/sessions/{start(mac.rahul)}"
    assert mac.rahul.post(f"{s}/forward_backward", json=FB).status_code == 200
    assert info(mac.priya) == (False, True, False)
    start(mac.priya, CREATE)
    assert code(mac.rahul.post(f"{s}/optim_step", json={"adam_params": {}})) == (409, "gave_way")


def test_it_can_become_the_runs_own_mac(mac):
    s = f"/v1/sessions/{start(mac.rahul)}"
    assert code(mac.priya.post(f"{s}/stays")) == (404, "session_not_found")
    assert mac.rahul.post(f"{s}/stays").status_code == 200
    assert info(mac.rahul) == (True, False, True)
    assert code(mac.priya.post("/v1/sessions", json=HELP)) == (409, "busy")
    assert mac.rahul.post(f"{s}/forward_backward", json=FB).status_code == 200


def test_anybodys_run_has_its_place_at_once(mac, monkeypatch):
    begun = threading.Event()
    slowly(monkeypatch, begun)
    sid = start(mac.rahul)
    with ThreadPoolExecutor(1) as pool:
        writing = pool.submit(ask, mac.rahul, sid, 1000)
        assert begun.wait(5)
        began = time.monotonic()
        run = start(mac.priya, CREATE)
        assert time.monotonic() - began < 2  # and not the 10 s that the answer takes
        assert code(writing.result()) == (409, "gave_way")
    assert code(ask(mac.rahul, sid)) == (409, "gave_way")
    assert mac.priya.post(f"/v1/sessions/{run}/forward_backward", json=FB).status_code == 200


def test_a_run_that_goes_on_from_a_state_has_its_place_too(mac):
    run = start(mac.priya, CREATE)
    path = mac.priya.post(f"/v1/sessions/{run}/save_state", json={"name": "a"}).json()["path"]
    mac.priya.delete(f"/v1/sessions/{run}", params={"keep_saved": True})
    sid = start(mac.rahul)
    r = mac.priya.post("/v1/sessions/from_state", json={"path": path, "with_optimizer": True})
    assert r.status_code == 200
    assert code(ask(mac.rahul, sid)) == (409, "gave_way")


def test_it_takes_nobodys_place(mac):
    start(mac.rahul)
    assert code(mac.priya.post("/v1/sessions", json=HELP)) == (409, "busy")
    start(mac.priya, CREATE)
    assert code(mac.rahul.post("/v1/sessions", json=HELP)) == (409, "busy")


def test_a_run_that_this_mac_refuses_anyway_changes_nothing(tmp_path):
    small = Guards(max_model_gb=4, model_bytes=lambda m: 2**40 if "big" in m else 1)
    app = create_app(KEY, tiny_factory(), sessions_dir=tmp_path, guards=small)
    client = TestClient(app, headers={"Authorization": f"Bearer {KEY}"})
    sid = start(client)
    big = {**CREATE, "base_model": "unsloth/big-bnb-4bit"}
    assert client.post("/v1/sessions", json=big).status_code == 507
    assert ask(client, sid).status_code == 200


def test_its_model_downloads_without_holding_anybody_up(tmp_path):
    came, may = threading.Event(), threading.Event()

    def download(_):
        came.set()
        assert may.wait(10)

    app = create_app(KEY, tiny_factory(), sessions_dir=tmp_path, download=download)
    client = TestClient(app, headers={"Authorization": f"Bearer {KEY}"})
    with ThreadPoolExecutor(1) as pool:
        helper = pool.submit(client.post, "/v1/sessions", json=HELP)
        assert came.wait(5)
        assert info(client)[:2] == (False, False)
        start(client, CREATE)
        may.set()
        assert code(helper.result()) == (409, "busy")


def test_helping_isnt_using_a_mac(mac):
    turns = mac.app.state.engine.turns
    sid = start(mac.rahul)
    time.sleep(0.05)
    assert mac.rahul.delete(f"/v1/sessions/{sid}", params={"keep_saved": True}).status_code == 200
    assert turns.used("rahul") == 0


def test_a_group_that_another_mac_has_written_is_dropped(mac, monkeypatch):
    begun = threading.Event()
    slowly(monkeypatch, begun)
    sid = start(mac.rahul)
    with ThreadPoolExecutor(1) as pool:
        writing = pool.submit(ask, mac.rahul, sid, 1000, id="g1")
        assert begun.wait(5)
        began = time.monotonic()
        time.sleep(0.2)
        r = mac.rahul.delete(f"/v1/sessions/{sid}/answers/g1")
        assert 20 < r.json()["tokens_per_s"] < 100  # so that the next share fits
        assert code(writing.result()) == (409, "not_needed")
        assert time.monotonic() - began < 2
    assert ask(mac.rahul, sid, id="g2").status_code == 200


def test_dropped_before_it_began(mac):
    sid = start(mac.rahul)
    assert mac.rahul.delete(f"/v1/sessions/{sid}/answers/g1").status_code == 200
    assert code(ask(mac.rahul, sid, id="g1")) == (409, "not_needed")
