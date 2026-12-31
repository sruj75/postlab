"""Host-side progress: the engine logs one `train_step` line per optimizer step (SPEC-engine)."""

import json

from fastapi.testclient import TestClient

from postlab.engine.app import create_app

from .conftest import datum, tiny_factory

KEY = "test-key-0123456789"
AUTH = {"Authorization": f"Bearer {KEY}"}
CREATE = {"base_model": "unsloth/tiny-bnb-4bit", "rank": 4, "seed": 1}
# 2 examples: inputs of 3 + 5 tokens (datum shifts by one), of which 3 + 4 are weighted.
FB = {
    "data": [
        datum([1, 5, 9, 13], 1).model_dump(mode="json"),
        datum([2, 6, 10, 14, 3, 7], 2).model_dump(mode="json"),
    ],
    "loss_fn": "cross_entropy",
}


def lines(capsys):
    out = capsys.readouterr().out.splitlines()
    return [json.loads(x) for x in out if x.startswith("{")]


def steps(events):
    return [e for e in events if e["event"] == "train_step"]


def test_each_optim_step_logs_progress(tmp_path, capsys):
    client = TestClient(create_app(KEY, tiny_factory(), sessions_dir=tmp_path))
    sid = client.post("/v1/sessions", json=CREATE, headers=AUTH).json()["session_id"]
    capsys.readouterr()
    fb = client.post(f"/v1/sessions/{sid}/forward_backward", json=FB, headers=AUTH).json()
    client.post(f"/v1/sessions/{sid}/optim_step", json={}, headers=AUTH)
    client.post(f"/v1/sessions/{sid}/forward_backward", json=FB, headers=AUTH)
    client.post(f"/v1/sessions/{sid}/forward_backward", json=FB, headers=AUTH)
    client.post(f"/v1/sessions/{sid}/optim_step", json={}, headers=AUTH)
    got = steps(lines(capsys))
    assert [s["step"] for s in got] == [1, 2]
    assert all(s["session"] == sid for s in got)
    # tokens processed: every input token of every forward_backward, cumulative.
    assert [s["tokens"] for s in got] == [8, 24]
    # loss: mean over weighted tokens of the forward_backward calls since the last step.
    first_mean = fb["metrics"]["loss:sum"] / 7
    assert abs(got[0]["loss"] - first_mean) < 1e-4
    # The tiny model rounds to 0.0 GB; the real model shows real numbers (manual check).
    assert all(isinstance(s["memory_gb"], float) and s["memory_gb"] >= 0 for s in got)


def test_replayed_optim_step_is_not_logged_twice(tmp_path, capsys):
    client = TestClient(create_app(KEY, tiny_factory(), sessions_dir=tmp_path))
    sid = client.post("/v1/sessions", json=CREATE, headers=AUTH).json()["session_id"]
    client.post(f"/v1/sessions/{sid}/forward_backward", json=FB, headers=AUTH)
    capsys.readouterr()
    again = AUTH | {"Idempotency-Key": "k-1"}
    client.post(f"/v1/sessions/{sid}/optim_step", json={}, headers=again)
    client.post(f"/v1/sessions/{sid}/optim_step", json={}, headers=again)
    assert len(steps(lines(capsys))) == 1


def test_optim_step_without_gradients_logs_nothing(tmp_path, capsys):
    client = TestClient(create_app(KEY, tiny_factory(), sessions_dir=tmp_path))
    sid = client.post("/v1/sessions", json=CREATE, headers=AUTH).json()["session_id"]
    capsys.readouterr()
    r = client.post(f"/v1/sessions/{sid}/optim_step", json={}, headers=AUTH)
    assert r.status_code >= 400
    assert steps(lines(capsys)) == []
