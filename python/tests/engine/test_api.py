"""HTTP API: auth, error codes, session lifecycle, ordered training calls."""

import json
from pathlib import Path

import mlx.core as mx
import pytest
from fastapi.testclient import TestClient

from postlab.engine.app import CACHE_LIMIT_BYTES, create_app

from .conftest import tiny_factory

KEY = "test-key-0123456789"
AUTH = {"Authorization": f"Bearer {KEY}"}
WIRE = Path(__file__).resolve().parents[3] / "spec" / "fixtures" / "wire"
CREATE = {"base_model": "mlx-community/tiny", "rank": 4, "seed": 1}


@pytest.fixture
def client(tmp_path):
    return TestClient(create_app(KEY, tiny_factory(), sessions_dir=tmp_path))


def fixture(name):
    return json.loads((WIRE / name).read_text())


def test_health_needs_no_key(client):
    r = client.get("/v1/health")
    assert r.status_code == 200 and r.json()["ok"] is True


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer nope"}, {"Authorization": KEY}])
def test_wrong_or_missing_key_is_401(client, headers):
    r = client.post("/v1/sessions", json=CREATE, headers=headers)
    assert r.status_code == 401
    assert r.json() == {"error": {"code": "unauthorized", "message": "Missing or wrong API key."}}


def test_unknown_route_does_not_leak(client):
    assert client.get("/v1/secret", headers=AUTH).status_code == 404


def test_create_then_second_session_is_busy(client):
    r = client.post("/v1/sessions", json=CREATE, headers=AUTH)
    assert r.status_code == 200
    body = r.json()
    assert body["session_id"].startswith("s_") and body["model_info"]["rank"] == 4
    r2 = client.post("/v1/sessions", json=CREATE, headers=AUTH)
    assert r2.status_code == 409 and r2.json()["error"]["code"] == "busy"


def test_unknown_session_is_404(client):
    r = client.post("/v1/sessions/s_nope/optim_step", json={}, headers=AUTH)
    assert r.status_code == 404 and r.json()["error"]["code"] == "session_not_found"


def test_invalid_body_is_422_with_location(client):
    r = client.post("/v1/sessions", json={"base_model": "x", "rank": 0}, headers=AUTH)
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "invalid_request"
    assert "rank" in r.json()["error"]["message"]


def test_forward_backward_then_optim_step_over_http(client):
    sid = client.post("/v1/sessions", json=CREATE, headers=AUTH).json()["session_id"]
    fb = fixture("forward_backward_request.json")
    r = client.post(f"/v1/sessions/{sid}/forward_backward", json=fb, headers=AUTH)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["loss_fn_output_type"] == "ArrayRecord"
    assert out["metrics"]["loss:sum"] > 0
    assert out["loss_fn_outputs"][0]["logprobs"]["shape"] == [4]
    r = client.post(
        f"/v1/sessions/{sid}/optim_step", json=fixture("optim_step_request.json"), headers=AUTH
    )
    assert r.status_code == 200, r.text
    r = client.post(f"/v1/sessions/{sid}/optim_step", json={}, headers=AUTH)
    assert r.status_code == 422  # gradients were cleared by the previous step


def test_ppo_is_rejected_in_v1(client):
    sid = client.post("/v1/sessions", json=CREATE, headers=AUTH).json()["session_id"]
    fb = fixture("forward_backward_request.json") | {"loss_fn": "ppo"}
    r = client.post(f"/v1/sessions/{sid}/forward_backward", json=fb, headers=AUTH)
    assert r.status_code == 422


def test_empty_key_refused():
    with pytest.raises(ValueError):
        create_app("", tiny_factory(), sessions_dir=Path("/nonexistent"))


def test_forward_adds_no_gradients(client):
    sid = client.post("/v1/sessions", json=CREATE, headers=AUTH).json()["session_id"]
    fb = fixture("forward_backward_request.json")
    r = client.post(f"/v1/sessions/{sid}/forward", json=fb, headers=AUTH)
    assert r.status_code == 200 and r.json()["metrics"]["loss:sum"] > 0
    assert client.app.state.engine.session.grads is None
    r = client.post(f"/v1/sessions/{sid}/optim_step", json={}, headers=AUTH)
    assert r.status_code == 422  # nothing to step on


def test_mlx_keeps_little_spare_memory(tmp_path):
    """Without a limit MLX holds on to every freed buffer, and an 8 GB Mac starts swapping."""
    before = mx.set_cache_limit(2**33)
    try:
        create_app(KEY, tiny_factory(), sessions_dir=tmp_path)
        assert mx.set_cache_limit(2**33) == CACHE_LIMIT_BYTES <= 2**28
    finally:
        mx.set_cache_limit(before)
