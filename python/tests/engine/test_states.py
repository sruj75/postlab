"""A run's state leaves one Mac and goes on at another (SPEC-movable-runs)."""

import hashlib
import json

import pytest
import torch
from fastapi.testclient import TestClient
from safetensors.torch import save

from postlab import _types as types
from postlab.engine.app import create_app

from .conftest import tiny_factory

KEY = "k" * 24
BASE = "unsloth/tiny-bnb-4bit"
PIECE = 10_000


@pytest.fixture
def macs(tmp_path):
    clients = []
    for name in ("a", "b"):
        app = create_app(KEY, tiny_factory(), sessions_dir=tmp_path / name)
        client = TestClient(app, headers={"Authorization": f"Bearer {KEY}"})
        client.__enter__()
        clients.append(client)
    yield clients
    for client in clients:
        client.__exit__(None, None, None)


def ok(r):
    assert r.status_code < 300, r.text
    return r.json()


def train(client, sid, data, steps):
    body = {"data": [d.model_dump() for d in data], "loss_fn": "cross_entropy"}
    losses = []
    for _ in range(steps):
        out = ok(client.post(f"/v1/sessions/{sid}/forward_backward", json=body))
        losses.append(out["metrics"]["loss:sum"])
        params = {"adam_params": {"learning_rate": 1e-2, "grad_clip_norm": 1.0}}
        ok(client.post(f"/v1/sessions/{sid}/optim_step", json=params))
    return losses


def start(client, **more):
    body = {"base_model": BASE, "rank": 4, "seed": 3, **more}
    return ok(client.post("/v1/sessions", json=body))["session_id"]


def saved(client, sid, kind="save_state"):
    return ok(client.post(f"/v1/sessions/{sid}/{kind}", json={"name": "s"}))["path"]


def fetch(client, path):
    about = ok(client.get("/v1/states", params={"path": path}))
    files = {}
    for name, one in about["files"].items():
        where = {"path": path, "name": name}
        whole = client.get("/v1/states/file", params=where).content
        half = len(whole) // 2
        rest = client.get("/v1/states/file", params=where, headers={"Range": f"bytes={half}-"})
        assert rest.status_code == 206 and whole[:half] + rest.content == whole
        assert (len(whole), hashlib.sha256(whole).hexdigest()) == (one["bytes"], one["sha256"])
        files[name] = whole
    return about, files


def bring(client, about, files):
    path = ok(client.post("/v1/states", json=about))["path"]
    for name, data in files.items():
        for at in range(0, len(data), PIECE):
            for _ in range(2):  # a piece that's sent twice is still one piece
                where = {"path": path, "name": name, "offset": at}
                r = client.put("/v1/states/piece", params=where, content=data[at : at + PIECE])
                ok(r)
    return path, client.post("/v1/states/done", params={"path": path})


def about_of(files, **more):
    return {
        "kind": "weights",
        "request": types.CreateSessionRequest(base_model=BASE, rank=4, seed=3).model_dump(),
        "files": {
            name: {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
            for name, data in files.items()
        },
        **more,
    }


def test_the_same_losses_on_another_mac(macs, batch4):
    a, b = macs
    sid = start(a)
    train(a, sid, batch4, 3)
    path = saved(a, sid)
    expected = train(a, sid, batch4, 4)

    there, done = bring(b, *fetch(a, path))
    ok(done)
    body = {"path": there, "with_optimizer": True}
    moved = ok(b.post("/v1/sessions/from_state", json=body))["session_id"]
    assert train(b, moved, batch4, 4) == expected  # to the last digit


def test_weights_to_ask_go_too(macs):
    a, b = macs
    sid = start(a)
    path = saved(a, sid, "save_weights_for_sampler")
    about, files = fetch(a, path)
    assert about["kind"] == "sampler_weights" and "optimizer.safetensors" not in files
    there, done = bring(b, about, files)
    ok(done)
    start(b)
    ask = {"model_path": there, "prompt": {"chunks": [{"tokens": [1, 2]}]}}
    ask["sampling_params"] = {"max_tokens": 4, "temperature": 0}
    here = {**ask, "model_path": path}
    of = lambda r: ok(r)["sequences"][0]["tokens"]  # noqa: E731
    assert of(b.post("/v1/sample", json=ask)) == of(a.post("/v1/sample", json=here))


def test_nothing_is_there_until_all_of_it_is(macs, batch4):
    a, b = macs
    sid = start(a)
    train(a, sid, batch4, 1)
    about, files = fetch(a, saved(a, sid))
    path = ok(b.post("/v1/states", json=about))["path"]
    r = b.post("/v1/sessions/from_state", json={"path": path})
    assert r.json()["error"]["code"] == "checkpoint_not_found"
    r = b.post("/v1/states/done", params={"path": path})
    assert r.status_code == 422 and "isn't whole" in r.json()["error"]["message"]


def test_a_damaged_one_is_refused(macs, batch4):
    a, b = macs
    sid = start(a)
    train(a, sid, batch4, 1)
    about, files = fetch(a, saved(a, sid))
    name = "adapter_model.safetensors"
    files[name] = files[name][:-1] + bytes([files[name][-1] ^ 1])
    _, done = bring(b, about, files)
    assert done.status_code == 422 and "isn't whole" in done.json()["error"]["message"]


@pytest.mark.parametrize(
    ("name", "content"),
    [
        ("adapter_model.safetensors", b"\x80\x04not weights at all"),
        ("optimizer.safetensors", save({"somebody/exp_avg": torch.zeros(2)})),
        ("adapter_config.json", json.dumps({"base_model_name_or_path": "x"}).encode()),
    ],
)
def test_only_weights_that_belong_together(macs, batch4, name, content):
    a, b = macs
    sid = start(a)
    train(a, sid, batch4, 1)
    _, files = fetch(a, saved(a, sid))
    files[name] = content
    _, done = bring(b, about_of(files), files)
    assert done.status_code == 422, done.text


def test_a_state_of_another_size_does_not_load(macs, batch4):
    a, b = macs
    sid = start(a, rank=8)
    train(a, sid, batch4, 1)
    _, files = fetch(a, saved(a, sid))
    there, done = bring(b, about_of(files), files)  # says rank 4
    ok(done)
    r = b.post("/v1/sessions/from_state", json={"path": there, "with_optimizer": True})
    assert "does not match" in r.json()["error"]["message"]
    assert not ok(b.get("/v1/info"))["busy"]


def test_only_known_files_and_only_where_they_belong(macs):
    _, b = macs
    evil = about_of({"adapter_model.safetensors": b"", "../../x.json": b""})
    assert b.post("/v1/states", json=evil).status_code == 422
    huge = about_of({"adapter_model.safetensors": b"", "adapter_config.json": b""})
    huge["files"]["adapter_model.safetensors"]["bytes"] = 2**50
    assert b.post("/v1/states", json=huge).json()["error"]["code"] == "disk_full"
    path = ok(b.post("/v1/states", json=about_of({"adapter_model.safetensors": b"abc"})))["path"]
    where = {"path": path, "name": "adapter_model.safetensors", "offset": 2}
    assert b.put("/v1/states/piece", params=where, content=b"xx").status_code == 422
    where |= {"name": "last_used", "offset": 0}
    assert b.put("/v1/states/piece", params=where, content=b"x").status_code == 422


def test_what_never_arrived_is_deleted_for_the_next(macs, tmp_path):
    _, b = macs
    for _ in range(3):
        ok(b.post("/v1/states", json=about_of({"adapter_model.safetensors": b"abc"})))
    assert len(list((tmp_path / "b").iterdir())) == 1
