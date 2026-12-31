"""Checkpoints: save, restore after a restart, archive, delete, path safety, 24-hour cleanup."""

import gc
import io
import json
import os
import tarfile
import time
import weakref

import pytest
import torch
from fastapi.testclient import TestClient
from peft import PeftModel

from postlab import _types as types
from postlab.engine import checkpoints
from postlab.engine.app import create_app
from postlab.engine.errors import APIError
from postlab.engine.session import Session

from .conftest import datum, tiny_factory

KEY = "test-key-0123456789"
AUTH = {"Authorization": f"Bearer {KEY}"}
CREATE = {"base_model": "unsloth/tiny-bnb-4bit", "rank": 4, "seed": 1}
BATCH = [datum([1, 5, 9, 13, 17, 21], 2), datum([2, 6, 10, 14], 1)]
FB = {"data": [d.model_dump(mode="json") for d in BATCH], "loss_fn": "cross_entropy"}
OPT = {"adam_params": {"learning_rate": 1e-2}}


def new_app(root):
    return TestClient(create_app(KEY, tiny_factory(), sessions_dir=root))


def ok(r):
    assert r.status_code == 200, r.text
    return r.json()


def create(c, body=CREATE):
    return ok(c.post("/v1/sessions", json=body, headers=AUTH))["session_id"]


def loss(c, sid):
    r = c.post(f"/v1/sessions/{sid}/forward_backward", json=FB, headers=AUTH)
    return ok(r)["metrics"]["loss:sum"]


def step(c, sid):
    ok(c.post(f"/v1/sessions/{sid}/optim_step", json=OPT, headers=AUTH))


def train(c, sid, n):
    for _ in range(n):
        loss(c, sid)
        step(c, sid)


def save(c, sid, name, route="save_state"):
    return ok(c.post(f"/v1/sessions/{sid}/{route}", json={"name": name}, headers=AUTH))


def from_state(c, path, with_optimizer):
    body = {"path": path, "with_optimizer": with_optimizer}
    return c.post("/v1/sessions/from_state", json=body, headers=AUTH)


# --- names and paths ---


@pytest.mark.parametrize("name", ["step-10", "final", "a.b_c-9", "x" * 64])
def test_good_names(name):
    assert checkpoints.check_name(name) == name


@pytest.mark.parametrize(
    "name", ["../x", "a/b", "..", ".", "", "x" * 65, "a\n", "a b", "é", "a\\b", "~"]
)
def test_bad_names_are_rejected(name):
    with pytest.raises(APIError) as e:
        checkpoints.check_name(name)
    assert e.value.status == 422


@pytest.mark.parametrize(
    "path",
    [
        "postlab://s_abc123/weights/../x",
        "postlab://s_abc123/weights/a/b",
        "postlab://../weights/x",
        "postlab://s_abc123/../../etc/passwd",
        "postlab://s_abc123/other/x",
        "postlab://S_ABC123/weights/x",
        "file:///etc/passwd",
        "/etc/passwd",
        "postlab://s_abc123/weights/x\n",
    ],
)
def test_bad_paths_are_rejected(tmp_path, path):
    store = checkpoints.Store(tmp_path)
    with pytest.raises(APIError) as e:
        store.resolve(path)
    assert e.value.status == 422


@pytest.mark.parametrize("outside", ["outside", "elsewhere/weights/loot"])
def test_symlink_out_of_the_session_dir_is_rejected(tmp_path, outside):
    store = checkpoints.Store(tmp_path / "sessions")
    outside = tmp_path / outside
    outside.mkdir(parents=True)
    (store.root / "s_abc123" / "weights").mkdir(parents=True)
    (store.root / "s_abc123" / "weights" / "evil").symlink_to(outside)
    with pytest.raises(APIError) as e:
        store.resolve("postlab://s_abc123/weights/evil")
    assert e.value.status == 422


def test_resolve_good_path(tmp_path):
    store = checkpoints.Store(tmp_path)
    ref = store.resolve("postlab://s_abc123/sampler_weights/step-10")
    assert (ref.session_id, ref.kind, ref.name) == ("s_abc123", "sampler_weights", "step-10")
    assert ref.dir == tmp_path.resolve() / "s_abc123" / "sampler_weights" / "step-10"


def test_store_dirs_are_private(tmp_path):
    store = checkpoints.Store(tmp_path / "sessions")
    store.open_session("s_abc123")
    assert (store.root.stat().st_mode & 0o777) == 0o700
    assert ((store.root / "s_abc123").stat().st_mode & 0o777) == 0o700


# --- 24-hour cleanup ---


def _age(store, sid, hours):
    t = time.time() - hours * 3600
    os.utime(store.root / sid / checkpoints.LAST_USED, (t, t))


def test_cleanup_removes_only_expired_inactive_sessions(tmp_path):
    store = checkpoints.Store(tmp_path)
    for sid in ("s_aaaaaa", "s_bbbbbb", "s_cccccc"):
        store.open_session(sid)
    _age(store, "s_aaaaaa", 25)  # expired
    _age(store, "s_bbbbbb", 23)  # still fresh
    _age(store, "s_cccccc", 30)  # expired but active
    (tmp_path / "not-a-session").mkdir()
    (tmp_path / "notes.txt").write_text("keep me")
    removed = store.cleanup(keep={"s_cccccc"})
    assert removed == ["s_aaaaaa"]
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "not-a-session",
        "notes.txt",
        "s_bbbbbb",
        "s_cccccc",
    ]


def test_requests_refresh_last_used(tmp_path):
    c = new_app(tmp_path)
    sid = create(c)
    store = checkpoints.Store(tmp_path)
    _age(store, sid, 25)
    loss(c, sid)
    assert store.cleanup(keep=set()) == []


def test_new_session_triggers_cleanup(tmp_path):
    store = checkpoints.Store(tmp_path)
    store.open_session("s_aaaaaa")
    _age(store, "s_aaaaaa", 25)
    create(new_app(tmp_path))
    assert not (tmp_path / "s_aaaaaa").exists()


# --- save, restore, archive, delete over HTTP ---


def test_save_state_and_sampler_weights_layout(tmp_path):
    c = new_app(tmp_path)
    sid = create(c)
    train(c, sid, 1)
    s = save(c, sid, "step-1")
    w = save(c, sid, "step-1", route="save_weights_for_sampler")
    assert s == {"path": f"postlab://{sid}/weights/step-1", "type": "save_weights"}
    assert w == {
        "path": f"postlab://{sid}/sampler_weights/step-1",
        "type": "save_weights_for_sampler",
    }
    weights = tmp_path / sid / "weights" / "step-1"
    sampler = tmp_path / sid / "sampler_weights" / "step-1"
    assert sorted(p.name for p in weights.iterdir()) == [
        "adapter_config.json",
        "adapter_model.safetensors",
        "optimizer.safetensors",
        "postlab.json",
    ]
    assert sorted(p.name for p in sampler.iterdir()) == [
        "adapter_config.json",
        "adapter_model.safetensors",
        "postlab.json",
    ]
    config = json.loads((sampler / "adapter_config.json").read_text())
    assert config["peft_type"] == "LORA"
    assert (config["r"], config["lora_alpha"]) == (4, 80)  # scale 20
    assert config["base_model_name_or_path"] == CREATE["base_model"]


def test_saving_the_same_name_again_replaces_it(tmp_path):
    c = new_app(tmp_path)
    sid = create(c)
    save(c, sid, "latest")
    train(c, sid, 1)
    save(c, sid, "latest")
    names = [p.name for p in (tmp_path / sid / "weights").iterdir()]
    assert names == ["latest"]  # no leftover temp dirs
    assert (tmp_path / sid / "weights" / "latest" / "optimizer.safetensors").exists()


def test_bad_save_name_is_422(tmp_path):
    c = new_app(tmp_path)
    sid = create(c)
    for name in ["..", "a/b", "../x"]:
        r = c.post(f"/v1/sessions/{sid}/save_state", json={"name": name}, headers=AUTH)
        assert r.status_code == 422, name
    assert not (tmp_path / sid / "weights").exists() or not any(
        (tmp_path / sid / "weights").iterdir()
    )


def test_restart_then_from_state_resumes_exactly(tmp_path):
    first = new_app(tmp_path)
    sid = create(first)
    train(first, sid, 3)
    path = save(first, sid, "step-3")["path"]
    loss_next = loss(first, sid)
    step(first, sid)
    loss_after = loss(first, sid)
    del first  # the engine process is gone; only the files on disk remain

    resumed = new_app(tmp_path)
    r = from_state(resumed, path, with_optimizer=True)
    body = ok(r)
    sid2 = body["session_id"]
    assert sid2 != sid and body["model_info"]["rank"] == 4
    assert loss(resumed, sid2) == loss_next
    step(resumed, sid2)
    assert loss(resumed, sid2) == loss_after

    # Without the optimizer state the weights match, but the next Adam step differs.
    fresh_opt = new_app(tmp_path)
    sid3 = ok(from_state(fresh_opt, path, with_optimizer=False))["session_id"]
    assert loss(fresh_opt, sid3) == loss_next
    step(fresh_opt, sid3)
    assert loss(fresh_opt, sid3) != loss_after


def test_from_state_of_an_almost_expired_checkpoint(tmp_path):
    c = new_app(tmp_path)
    sid = create(c)
    path = save(c, sid, "a")["path"]
    c2 = new_app(tmp_path)  # restart
    _age(checkpoints.Store(tmp_path), sid, 25)  # read and swept in the same request
    ok(from_state(c2, path, with_optimizer=True))


def test_from_state_errors(tmp_path):
    c = new_app(tmp_path)
    sid = create(c)
    save(c, sid, "a")
    save(c, sid, "a", route="save_weights_for_sampler")
    c2 = new_app(tmp_path)  # restart: nothing active, the files remain
    assert from_state(c2, "postlab://s_abc123/weights/nope", True).status_code == 404
    assert from_state(c2, "postlab://s_abc123/weights/../x", True).status_code == 422
    r = from_state(c2, f"postlab://{sid}/sampler_weights/a", True)  # saved without an optimizer
    assert r.status_code == 422 and "save_state" in r.json()["error"]["message"]


def test_from_state_of_sampler_weights(tmp_path):
    c = new_app(tmp_path)
    sid = create(c)
    train(c, sid, 2)
    path = save(c, sid, "a", route="save_weights_for_sampler")["path"]
    c2 = new_app(tmp_path)
    r = ok(from_state(c2, path, False))
    again = save(c2, r["session_id"], "b", route="save_weights_for_sampler")["path"]
    first, second = (
        (tmp_path / p.removeprefix("postlab://") / "adapter_model.safetensors").read_bytes()
        for p in (path, again)
    )
    assert first == second


def test_archive_has_exactly_the_two_adapter_files(tmp_path):
    c = new_app(tmp_path)
    sid = create(c)
    train(c, sid, 1)
    for route, kind in [("save_state", "weights"), ("save_weights_for_sampler", "sampler_weights")]:
        save(c, sid, "final", route=route)
        r = c.get(
            "/v1/weights/archive",
            params={"path": f"postlab://{sid}/{kind}/final"},
            headers=AUTH,
        )
        assert r.status_code == 200
        assert r.headers["content-type"] == "application/gzip"
        with tarfile.open(fileobj=io.BytesIO(r.content), mode="r:gz") as tar:
            members = tar.getmembers()
            assert sorted(m.name for m in members) == [
                "adapter_config.json",
                "adapter_model.safetensors",
            ]
            assert all(m.isfile() for m in members)
            on_disk = (tmp_path / sid / kind / "final" / "adapter_model.safetensors").read_bytes()
            assert tar.extractfile("adapter_model.safetensors").read() == on_disk


def test_archive_errors(tmp_path):
    c = new_app(tmp_path)
    good = {"path": "postlab://s_abc123/weights/x"}
    assert c.get("/v1/weights/archive", params=good).status_code == 401
    assert c.get("/v1/weights/archive", params=good, headers=AUTH).status_code == 404
    for bad in ["postlab://s_abc123/weights/../x", "postlab://s_abc123/weights/a/b", "/etc"]:
        r = c.get("/v1/weights/archive", params={"path": bad}, headers=AUTH)
        assert r.status_code == 422, bad


def test_delete_ends_the_session_and_removes_its_dir(tmp_path):
    c = new_app(tmp_path)
    sid = create(c)
    save(c, sid, "a")
    assert (tmp_path / sid).exists()
    assert ok(c.delete(f"/v1/sessions/{sid}", headers=AUTH)) == {"session_id": sid}
    assert not (tmp_path / sid).exists()
    assert c.post(f"/v1/sessions/{sid}/optim_step", json={}, headers=AUTH).status_code == 404
    create(c)  # the host is free again


@pytest.mark.parametrize("keep_saved", [True, False])
def test_nothing_of_the_model_stays_in_memory(tmp_path, keep_saved):
    """A model's parts know each other, so without help Python keeps them until it feels like it."""
    c = new_app(tmp_path)
    sid = create(c)
    train(c, sid, 1)
    model = c.app.state.engine.session.model
    model.__dict__["itself"] = model  # as in real ones
    model = weakref.ref(model)
    gc.disable()
    try:
        kept = {"keep_saved": keep_saved}
        r = c.delete(f"/v1/sessions/{sid}", params=kept, headers=AUTH)
        assert r.status_code == 200 and model() is None
    finally:
        gc.enable()


def test_delete_a_past_session_after_restart(tmp_path):
    c = new_app(tmp_path)
    sid = create(c)
    save(c, sid, "a")
    c2 = new_app(tmp_path)
    ok(c2.delete(f"/v1/sessions/{sid}", headers=AUTH))
    assert not (tmp_path / sid).exists()


@pytest.mark.parametrize("sid", ["s_nope00", "..", "s_abc123%2F..", "x"])
def test_delete_unknown_or_bad_id_is_404(tmp_path, sid):
    (tmp_path / "keep").mkdir()
    c = new_app(tmp_path / "sessions")
    r = c.delete(f"/v1/sessions/{sid}", headers=AUTH)
    assert r.status_code == 404
    assert (tmp_path / "keep").exists()


# --- format: stock PEFT can load what we save ---


@pytest.mark.parametrize("tie", [True, False])
def test_saved_adapter_loads_in_stock_peft(tmp_path, tie):
    req = types.CreateSessionRequest(base_model="unsloth/tiny-bnb-4bit", rank=4, seed=1)
    s = Session.create("s_abc123", req, tiny_factory(tie))
    assert s.model_info["unembed_lora"] is (not tie)
    s.forward_backward(BATCH)
    s.optim_step(types.AdamParams(learning_rate=1e-2))
    store = checkpoints.Store(tmp_path)
    store.open_session("s_abc123")
    path = store.save(s, "sampler_weights", "final")
    stock, _ = tiny_factory(tie)("unsloth/tiny-bnb-4bit")
    base = stock(input_ids=torch.tensor([[1, 5, 9, 13, 17]])).logits
    stock = PeftModel.from_pretrained(stock, store.resolve(path).dir)
    x = torch.tensor([[1, 5, 9, 13, 17]])
    torch.testing.assert_close(stock(input_ids=x).logits, s.model(input_ids=x).logits)
    assert not torch.allclose(stock(input_ids=x).logits, base)


def test_from_state_of_the_active_sessions_own_checkpoint_replaces_it(tmp_path):
    """A renter whose job process died rewinds its still-open session to a checkpoint."""
    c = new_app(tmp_path)
    sid = create(c)
    train(c, sid, 2)
    path = save(c, sid, "step-2")["path"]
    loss_next = loss(c, sid)
    step(c, sid)  # the session moves past its checkpoint
    r = from_state(c, path, with_optimizer=True)
    sid2 = ok(r)["session_id"]
    assert sid2 != sid and loss(c, sid2) == loss_next  # back at step 2 exactly
    assert c.post(f"/v1/sessions/{sid}/optim_step", json={}, headers=AUTH).status_code == 404
    assert (tmp_path / sid / "weights" / "step-2").is_dir()  # files kept


def test_from_state_of_another_sessions_checkpoint_is_busy(tmp_path):
    c = new_app(tmp_path)
    first = create(c)
    path = save(c, first, "a")["path"]
    c2 = new_app(tmp_path)  # restart: `first` is no longer active
    create(c2)  # a different session is active now
    r = from_state(c2, path, True)
    assert r.status_code == 409 and r.json()["error"]["code"] == "busy"


def stopped(r):
    assert r.status_code == 410, r.text
    assert r.json()["error"]["code"] == "stopped_by_host"
    return True


def test_host_stop_tells_the_renter_instead_of_looking_lost(tmp_path):
    """Host mode's Stop job: the renter's next call says so, and its auto-resume doesn't kick in."""
    c = new_app(tmp_path)
    sid = create(c)
    path = save(c, sid, "a")["path"]
    r = c.delete(f"/v1/sessions/{sid}", params={"reason": "stopped_by_host"}, headers=AUTH)
    assert ok(r) == {"session_id": sid}
    assert not (tmp_path / sid).exists()
    assert stopped(c.post(f"/v1/sessions/{sid}/optim_step", json=OPT, headers=AUTH))
    assert stopped(c.post(f"/v1/sessions/{sid}/forward_backward", json=FB, headers=AUTH))
    assert stopped(c.post("/v1/sessions/from_state", json={"path": path}, headers=AUTH))
    assert stopped(c.delete(f"/v1/sessions/{sid}", headers=AUTH))
    create(c)  # the host is free for the next renter


def test_a_renters_own_close_is_not_a_host_stop(tmp_path):
    c = new_app(tmp_path)
    sid = create(c)
    ok(c.delete(f"/v1/sessions/{sid}", headers=AUTH))
    r = c.post(f"/v1/sessions/{sid}/optim_step", json=OPT, headers=AUTH)
    assert r.status_code == 404 and r.json()["error"]["code"] == "session_not_found"


def test_delete_reason_is_checked(tmp_path):
    c = new_app(tmp_path)
    sid = create(c)
    r = c.delete(f"/v1/sessions/{sid}", params={"reason": "whatever"}, headers=AUTH)
    assert r.status_code == 422
    train(c, sid, 1)  # still running


@pytest.mark.parametrize("reason", ["on_battery", "low_battery"])
def test_a_battery_stop_pauses_the_job_and_keeps_its_saves(tmp_path, reason):
    """The host unplugged, or its battery hit 30%, mid-job: the renter learns why, and can carry on
    from its last save once the host takes jobs again."""
    c = new_app(tmp_path)
    sid = create(c)
    path = save(c, sid, "a")["path"]
    for _ in range(2):  # the app may say it twice
        ok(c.delete(f"/v1/sessions/{sid}", params={"reason": reason}, headers=AUTH))
    assert ok(c.get("/v1/info", headers=AUTH))["busy"] is False
    r = c.post(f"/v1/sessions/{sid}/optim_step", json=OPT, headers=AUTH)
    assert r.status_code == 503 and r.json()["error"]["code"] == reason, r.text
    assert "battery" in r.json()["error"]["message"]
    new = ok(c.post("/v1/sessions/from_state", json={"path": path}, headers=AUTH))["session_id"]
    assert new != sid
    ok(c.delete(f"/v1/sessions/{sid}", headers=AUTH))  # the renter cleans up the old one
    assert not (tmp_path / sid).exists()
    r = c.post(f"/v1/sessions/{sid}/optim_step", json=OPT, headers=AUTH)
    assert r.status_code == 404


def test_a_paused_job_comes_back_exactly_and_says_its_loading(tmp_path, capsys):
    """Weights and optimizer return as they were saved, and meanwhile the host counts as busy: its
    model loads again, which can take a while."""
    c = new_app(tmp_path)
    state = c.app.state.engine
    sid = create(c)
    train(c, sid, 2)
    path = save(c, sid, "a")["path"]
    train(c, sid, 2)
    before = loss(c, sid)
    ok(c.delete(f"/v1/sessions/{sid}", params={"reason": "on_battery"}, headers=AUTH))

    make, busy = state.factory, []

    def slow_factory(*args, **kwargs):
        busy.append(state.info().busy)
        if len(busy) == 1:
            raise OSError("the disk is full")
        return make(*args, **kwargs)

    state.factory = slow_factory
    capsys.readouterr()
    r = from_state(c, path, with_optimizer=True)
    assert r.status_code == 422 and state.info().busy is False  # it failed, and is still there
    new = ok(from_state(c, path, with_optimizer=True))["session_id"]
    assert busy == [True, True] and state.info().busy is True and state.loading is False
    said = [json.loads(line)["event"] for line in capsys.readouterr().out.splitlines()]
    assert [e for e in said if e.startswith("session_")] == [
        "session_loading",
        "session_load_failed",
        "session_loading",
        "session_started",
    ]
    train(c, new, 2)
    assert loss(c, new) == before


def test_ending_a_session_frees_the_host_and_keeps_its_saved_states(tmp_path, capsys):
    c = new_app(tmp_path)
    sid = create(c)
    train(c, sid, 2)
    path = save(c, sid, "s")["path"]
    want = loss(c, sid)
    url = f"/v1/sessions/{sid}?keep_saved=true"
    ok(c.delete(url, headers=AUTH))
    ok(c.delete(url, headers=AUTH))  # a retry is fine
    assert f'"event":"session_unloaded","session":"{sid}","reason":"ended"' in (
        capsys.readouterr().out
    )
    assert c.get("/v1/info", headers=AUTH).json()["busy"] is False
    gone = c.post(f"/v1/sessions/{sid}/forward_backward", json=FB, headers=AUTH)
    assert (gone.status_code, gone.json()["error"]["code"]) == (404, "session_not_found")
    other = create(c)  # the next job can start
    ok(c.delete(f"/v1/sessions/{other}", headers=AUTH))
    again = ok(from_state(c, path, True))["session_id"]
    assert loss(c, again) == want


def test_ending_an_unknown_session_or_with_a_reason_is_refused(tmp_path):
    c = new_app(tmp_path)
    unknown = c.delete("/v1/sessions/s_0123456789ab?keep_saved=true", headers=AUTH)
    assert unknown.status_code == 404
    sid = create(c)
    both = f"/v1/sessions/{sid}?keep_saved=true&reason=on_battery"
    assert c.delete(both, headers=AUTH).status_code == 422
    ok(c.delete(f"/v1/sessions/{sid}?reason=stopped_by_host", headers=AUTH))
    stopped = c.delete(f"/v1/sessions/{sid}?keep_saved=true", headers=AUTH)
    assert stopped.status_code == 410


def test_lora_alpha_comes_back_with_a_saved_state(tmp_path):
    c = new_app(tmp_path)
    sid = create(c, {**CREATE, "lora_alpha": 32})
    train(c, sid, 1)
    path = save(c, sid, "s")["path"]
    want = loss(c, sid)
    ok(c.delete(f"/v1/sessions/{sid}?keep_saved=true", headers=AUTH))
    back = ok(from_state(c, path, True))
    assert back["model_info"]["scale"] == 8.0
    assert loss(c, back["session_id"]) == want
