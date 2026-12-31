"""A repeated Idempotency-Key replays the cached response instead of running the call again."""

import pytest
import torch
from fastapi.testclient import TestClient

from postlab.engine import app as engine_app
from postlab.engine.app import create_app

from .conftest import datum, tiny_factory

KEY = "test-key-0123456789"
AUTH = {"Authorization": f"Bearer {KEY}"}
CREATE = {"base_model": "unsloth/tiny-bnb-4bit", "rank": 4, "seed": 1}
FB = {
    "data": [datum([1, 5, 9, 13, 17], 2).model_dump(mode="json")],
    "loss_fn": "cross_entropy",
}


def h(key):
    return {**AUTH, "Idempotency-Key": key}


@pytest.fixture
def setup(tmp_path):
    app = create_app(KEY, tiny_factory(), sessions_dir=tmp_path)
    c = TestClient(app)
    sid = c.post("/v1/sessions", json=CREATE, headers=h("create-1")).json()["session_id"]
    return c, sid, app.state.engine


def grads(engine):
    session = engine.session
    return dict(zip(session.params, session.grads, strict=True))


def test_repeated_key_applies_gradients_once(setup):
    c, sid, engine = setup
    url = f"/v1/sessions/{sid}/forward_backward"
    first = c.post(url, json=FB, headers=h("fb-1"))
    once = grads(engine)
    again = c.post(url, json=FB, headers=h("fb-1"))
    assert again.status_code == 200 and again.json() == first.json()
    assert all(torch.equal(once[k], v) for k, v in grads(engine).items())
    c.post(url, json=FB, headers=h("fb-2"))  # a new key does accumulate
    assert not all(torch.equal(once[k], v) for k, v in grads(engine).items())


def test_repeated_optim_step_steps_once(setup):
    c, sid, engine = setup
    c.post(f"/v1/sessions/{sid}/forward_backward", json=FB, headers=h("fb-1"))
    for _ in range(3):
        r = c.post(f"/v1/sessions/{sid}/optim_step", json={}, headers=h("opt-1"))
        assert r.status_code == 200
    assert {s["step"].item() for s in engine.session.optimizer.state.values()} == {1}


def test_repeated_create_returns_the_same_session(setup):
    c, sid, _ = setup
    r = c.post("/v1/sessions", json=CREATE, headers=h("create-1"))
    assert r.status_code == 200 and r.json()["session_id"] == sid  # not 409 busy


def test_errors_are_replayed_too(setup):
    c, sid, _ = setup
    url = f"/v1/sessions/{sid}/optim_step"
    first = c.post(url, json={}, headers=h("opt-early"))  # no gradients yet
    assert first.status_code == 422
    c.post(f"/v1/sessions/{sid}/forward_backward", json=FB, headers=h("fb-1"))
    again = c.post(url, json={}, headers=h("opt-early"))
    assert again.status_code == 422 and again.json() == first.json()


def test_key_reused_on_another_route_is_422(setup):
    c, sid, _ = setup
    c.post(f"/v1/sessions/{sid}/forward_backward", json=FB, headers=h("k"))
    r = c.post(f"/v1/sessions/{sid}/optim_step", json={}, headers=h("k"))
    assert r.status_code == 422 and "Idempotency-Key" in r.json()["error"]["message"]


@pytest.mark.parametrize("bad", ["", "x" * 129, "has space", "ü".encode("latin-1")])
def test_bad_keys_are_422(setup, bad):
    c, sid, _ = setup
    headers = {**AUTH, "Idempotency-Key": bad}
    r = c.post(f"/v1/sessions/{sid}/forward_backward", json=FB, headers=headers)
    assert r.status_code == 422


def test_only_the_last_n_keys_are_kept(setup, monkeypatch):
    monkeypatch.setattr(engine_app, "IDEMPOTENCY_CACHE_SIZE", 2)
    c, sid, engine = setup
    url = f"/v1/sessions/{sid}/forward_backward"
    for k in ("a", "b", "c"):
        c.post(url, json=FB, headers=h(k))
    before = grads(engine)
    c.post(url, json=FB, headers=h("c"))  # still cached: no change
    assert all(torch.equal(before[k], v) for k, v in grads(engine).items())
    c.post(url, json=FB, headers=h("a"))  # evicted: runs again
    assert not all(torch.equal(before[k], v) for k, v in grads(engine).items())


def test_no_key_still_works(setup):
    c, sid, _ = setup
    r = c.post(f"/v1/sessions/{sid}/forward_backward", json=FB, headers=AUTH)
    assert r.status_code == 200
