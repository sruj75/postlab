"""Engine guards: /info, limits, allowlist, memory cap, battery, idle unload, auth, binding."""

import json
import math
import re
import time
import tomllib
from pathlib import Path

import pytest
import torch
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from postlab._client import _FINAL_5XX
from postlab.engine import app as engine_app
from postlab.engine import guards
from postlab.engine.app import create_app
from postlab.engine.errors import APIError
from postlab.engine.guards import Guards

from .conftest import datum, tiny_factory

KEY = "test-key-0123456789"
AUTH = {"Authorization": f"Bearer {KEY}"}
CREATE = {"base_model": "unsloth/tiny-bnb-4bit", "rank": 4, "seed": 1}
FB = {"data": [datum([1, 5, 9, 13], 1).model_dump(mode="json")], "loss_fn": "cross_entropy"}
SPEC = Path(__file__).resolve().parents[3] / "spec" / "SPEC-engine.md"


class Counting:
    def __init__(self):
        self.calls = 0
        self.inner = tiny_factory()

    def __call__(self, name):
        self.calls += 1
        return self.inner(name)


def client(tmp_path, factory=None, **g):
    app = create_app(KEY, factory or tiny_factory(), sessions_dir=tmp_path, guards=Guards(**g))
    return TestClient(app), app.state.engine


def code(r):
    return r.status_code, r.json()["error"]["code"]


def sample_body(**params):
    return {
        "base_model": "unsloth/tiny-bnb-4bit",
        "prompt": {"chunks": [{"type": "encoded_text", "tokens": [1, 2]}]},
        "sampling_params": {"temperature": 0.0, **params},
    }


def gpu_hangs(*_):
    raise torch.AcceleratorError("MPS command buffer execution failed: Caused GPU Hang Error")


# --- every error code in the spec ---


def spec_error_codes() -> set[tuple[int, str]]:
    text = SPEC.read_text()
    line = text[text.index("**Errors**") : text.index("## Behavior")]
    return {(int(n), c) for n, c in re.findall(r"`(\d{3}) (\w+)`", line)} | {(401, "unauthorized")}


def test_every_error_code_in_the_spec_is_produced(tmp_path, monkeypatch):
    seen = set()
    c, _ = client(tmp_path / "a")
    seen.add(code(c.post("/v1/sessions", json=CREATE)))
    seen.add(code(c.post("/v1/sessions/s_abc123/optim_step", json={}, headers=AUTH)))
    archive = {"path": "postlab://s_abc123/weights/x"}
    seen.add(code(c.get("/v1/weights/archive", params=archive, headers=AUTH)))
    seen.add(code(c.post("/v1/sessions", json={"base_model": "Qwen/Qwen2.5"}, headers=AUTH)))
    sid = c.post("/v1/sessions", json=CREATE, headers=AUTH).json()["session_id"]
    seen.add(code(c.post("/v1/sessions", json=CREATE, headers=AUTH)))
    seen.add(code(c.post("/v1/sample", json=sample_body(max_tokens=4097), headers=AUTH)))
    with monkeypatch.context() as m:
        m.setattr(
            "postlab.engine.session.Session.loss",
            lambda *_: (torch.tensor(math.nan), torch.zeros(1, 1), {}),
        )
        seen.add(code(c.post(f"/v1/sessions/{sid}/forward_backward", json=FB, headers=AUTH)))
    with monkeypatch.context() as m:
        m.setattr("postlab.engine.sampling.answer", gpu_hangs)
        seen.add(code(c.post("/v1/sample", json=sample_body(), headers=AUTH)))
    big, _ = client(tmp_path / "b", max_model_gb=1.0, model_bytes=lambda m: 2**30)
    seen.add(code(big.post("/v1/sessions", json=CREATE, headers=AUTH)))
    battery, _ = client(tmp_path / "c", only_on_power=True, on_battery=lambda: True)
    seen.add(code(battery.post("/v1/sessions", json=CREATE, headers=AUTH)))
    low, _ = client(tmp_path / "d", on_battery=lambda: True, battery_percent=lambda: 20)
    seen.add(code(low.post("/v1/sessions", json=CREATE, headers=AUTH)))
    # Its owner is there. In test_owners it's an answer; here it's enough that it's this one.
    with pytest.raises(APIError) as back:
        Guards(available=False).check_available(own=False)
    seen.add((back.value.status, back.value.code))
    c.delete(f"/v1/sessions/{sid}", params={"reason": "stopped_by_host"}, headers=AUTH)
    seen.add(code(c.post(f"/v1/sessions/{sid}/optim_step", json={}, headers=AUTH)))
    missing = spec_error_codes() - seen
    assert not missing, f"no test produces {missing}"
    assert len(spec_error_codes()) >= 9


def test_a_gpu_that_gives_up_says_so_once(tmp_path, monkeypatch, capsys):
    """From the clean VM: its memory was full, the GPU hung, and the run ended with
    "Internal Server Error"."""
    c, _ = client(tmp_path)
    c.post("/v1/sessions", json=CREATE, headers=AUTH)
    monkeypatch.setattr("postlab.engine.sampling.answer", gpu_hangs)
    r = c.post("/v1/sample", json=sample_body(), headers=AUTH)
    assert code(r) == (500, "gpu_failed") and "memory" in r.json()["error"]["message"]
    assert "Caused GPU Hang" in capsys.readouterr().err  # the log keeps the real reason
    assert "gpu_failed" in _FINAL_5XX  # trying again for a minute would only delay the news


def test_memory_kept_for_training_is_given_back_once_it_is_trained(tmp_path, monkeypatch):
    c, _ = client(tmp_path)
    sid = c.post("/v1/sessions", json=CREATE, headers=AUTH).json()["session_id"]
    freed = []
    monkeypatch.setattr("postlab.engine.device.free_unused", lambda: freed.append(1))
    c.post(f"/v1/sessions/{sid}/forward_backward", json=FB, headers=AUTH)
    for route, times in [("save_state", 0), ("save_weights_for_sampler", 1)]:
        r = c.post(f"/v1/sessions/{sid}/{route}", json={"name": "x"}, headers=AUTH)
        assert r.status_code == 200 and len(freed) == times, route


def test_only_the_last_weights_say_that_its_over(tmp_path, capsys):
    """From GitHub's Macs: every fourth step their owners read "Done: waiting for your friend to
    finish", as a script saves weights to ask the model."""
    c, _ = client(tmp_path)
    sid = c.post("/v1/sessions", json=CREATE, headers=AUTH).json()["session_id"]
    c.post(f"/v1/sessions/{sid}/forward_backward", json=FB, headers=AUTH)
    said = []
    for route, name in [
        ("save_state", "final"),
        ("save_weights_for_sampler", "iter_0000004"),
        ("save_weights_for_sampler", "final"),
    ]:
        capsys.readouterr()
        assert c.post(f"/v1/sessions/{sid}/{route}", json={"name": name}, headers=AUTH).is_success
        lines = map(json.loads, capsys.readouterr().out.splitlines())
        said += [line["last"] for line in lines if line["event"] == "checkpoint_saved"]
    assert said == [False, False, True]


def test_health_says_the_version_it_is(tmp_path):
    """It said 0.2.1 until 0.5.0: the number was written down twice."""
    project = tomllib.loads((SPEC.parents[1] / "python" / "pyproject.toml").read_text())["project"]
    assert client(tmp_path)[0].get("/v1/health").json()["version"] == project["version"]


# --- auth ---


def api_routes(routes):
    """Every APIRoute, including those of included routers (FastAPI wraps them lazily)."""
    for r in routes:
        if isinstance(r, APIRoute):
            yield r
        elif hasattr(r, "original_router"):
            yield from api_routes(r.original_router.routes)


def test_no_route_except_health_answers_without_a_key(tmp_path):
    c, _ = client(tmp_path)
    routes = list(api_routes(c.app.routes))
    assert len(routes) >= 10
    for route in routes:
        path = route.path.replace("{session_id}", "s_abc123")
        for method in route.methods:
            r = c.request(method, path)
            if path == "/v1/health":
                assert r.status_code == 200
            else:
                assert r.status_code == 401, (method, path)
    assert c.get("/v1/does-not-exist").status_code == 401
    assert c.get("/").status_code == 401


def test_unauthenticated_big_bodies_are_rejected_before_reading(tmp_path, monkeypatch):
    monkeypatch.setattr(engine_app, "MAX_BODY_BYTES", 100)
    c, _ = client(tmp_path)
    r = c.post("/v1/sessions", content=b"x" * 10_000)
    assert r.status_code == 401


# --- limits ---


def test_body_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(engine_app, "MAX_BODY_BYTES", 2000)
    c, _ = client(tmp_path)
    sid = c.post("/v1/sessions", json=CREATE, headers=AUTH).json()["session_id"]
    url = f"/v1/sessions/{sid}/forward_backward"
    big = {"data": FB["data"] * 40, "loss_fn": "cross_entropy"}
    assert code(c.post(url, json=big, headers=AUTH)) == (413, "too_large")

    def chunks():  # no Content-Length: the limit still holds while reading
        for _ in range(10):
            yield b" " * 500

    r = c.post(url, content=chunks(), headers={**AUTH, "content-type": "application/json"})
    assert code(r) == (413, "too_large")
    assert c.post(url, json=FB, headers=AUTH).status_code == 200


def test_default_body_limit_is_32_mb():
    assert engine_app.MAX_BODY_BYTES == 32 * 2**20


def test_sample_limits(tmp_path):
    c, _ = client(tmp_path)
    c.post("/v1/sessions", json=CREATE, headers=AUTH)
    assert code(c.post("/v1/sample", json=sample_body(max_tokens=4097), headers=AUTH)) == (
        413,
        "too_large",
    )
    too_many = {**sample_body(max_tokens=2), "num_samples": 9}
    assert c.post("/v1/sample", json=too_many, headers=AUTH).status_code == 422
    ok = c.post("/v1/sample", json={**sample_body(max_tokens=2), "num_samples": 8}, headers=AUTH)
    assert ok.status_code == 200 and len(ok.json()["sequences"]) == 8


def test_sequence_length_limit(tmp_path):
    c, _ = client(tmp_path)
    sid = c.post("/v1/sessions", json=CREATE, headers=AUTH).json()["session_id"]
    long = datum(list(range(2)) * 1026, 1)  # 2051 tokens -> 2050 inputs
    body = {"data": [long.model_dump(mode="json")], "loss_fn": "cross_entropy"}
    r = c.post(f"/v1/sessions/{sid}/forward_backward", json=body, headers=AUTH)
    assert code(r) == (413, "too_large")


# --- model allowlist ---


@pytest.mark.parametrize(
    "name",
    [
        "Qwen/Qwen2.5-0.5B",
        "unsloth/Qwen2.5-0.5B-Instruct",
        "unsloth/../x-bnb-4bit",
        "unsloth/a/b-bnb-4bit",
        "unsloth/-bnb-4bit",
        "unsloth/..-bnb-4bit",
        "./unsloth/x-bnb-4bit",
        "/tmp/unsloth/x-bnb-4bit",
        "unsloth/x-bnb-4bit\n",
        "Unsloth/x-bnb-4bit",
        "mlx-community/Qwen2.5-0.5B-Instruct-4bit",
    ],
)
def test_only_unsloths_4bit_models_are_accepted(tmp_path, name):
    factory = Counting()
    c, _ = client(tmp_path, factory)
    r = c.post("/v1/sessions", json={**CREATE, "base_model": name}, headers=AUTH)
    assert code(r) == (422, "invalid_request")
    assert factory.calls == 0


def test_a_4bit_model_is_allowed(tmp_path):
    c, _ = client(tmp_path)
    body = {**CREATE, "base_model": "unsloth/Qwen2.5-0.5B-Instruct-bnb-4bit"}
    assert c.post("/v1/sessions", json=body, headers=AUTH).status_code == 200


def test_load_failure_is_a_clear_422(tmp_path):
    def broken(name):
        raise OSError("repository not found")

    c, _ = client(tmp_path, broken)
    r = c.post("/v1/sessions", json=CREATE, headers=AUTH)
    assert code(r) == (422, "invalid_request")
    assert "unsloth/tiny-bnb-4bit" in r.json()["error"]["message"]


# --- memory cap ---


def test_memory_estimate_over_the_cap_is_507_and_loads_nothing(tmp_path):
    factory = Counting()
    gib = 2**30
    c, _ = client(tmp_path, factory, max_model_gb=3.5, model_bytes=lambda m: 2 * gib + 1)
    r = c.post("/v1/sessions", json=CREATE, headers=AUTH)
    assert code(r) == (507, "insufficient_memory")
    assert "3.5" in r.json()["error"]["message"]
    assert factory.calls == 0


def test_memory_estimate_under_the_cap_loads(tmp_path):
    c, _ = client(tmp_path, max_model_gb=3.5, model_bytes=lambda m: 2 * 2**30)  # 3.5 exactly
    assert c.post("/v1/sessions", json=CREATE, headers=AUTH).status_code == 200


def test_unknown_size_skips_the_estimate(tmp_path):
    c, _ = client(tmp_path, max_model_gb=0.001, model_bytes=lambda m: None)
    assert c.post("/v1/sessions", json=CREATE, headers=AUTH).status_code == 200


def test_weights_bytes_counts_safetensors_only(tmp_path):
    (tmp_path / "model.safetensors").write_bytes(b"x" * 1000)
    (tmp_path / "model-2.safetensors").write_bytes(b"x" * 500)
    (tmp_path / "config.json").write_bytes(b"x" * 99)
    assert guards.weights_bytes(tmp_path) == 1500


# --- battery ---


def test_on_battery_refuses_new_sessions_only(tmp_path):
    power = {"battery": False}
    c, _ = client(tmp_path, only_on_power=True, on_battery=lambda: power["battery"])
    sid = c.post("/v1/sessions", json=CREATE, headers=AUTH).json()["session_id"]
    path = c.post(f"/v1/sessions/{sid}/save_state", json={"name": "a"}, headers=AUTH).json()
    power["battery"] = True
    assert c.post(f"/v1/sessions/{sid}/forward_backward", json=FB, headers=AUTH).status_code == 200
    c.delete(f"/v1/sessions/{sid}", headers=AUTH)
    assert code(c.post("/v1/sessions", json=CREATE, headers=AUTH)) == (503, "on_battery")
    body = {"path": path["path"], "with_optimizer": True}
    assert code(c.post("/v1/sessions/from_state", json=body, headers=AUTH)) == (503, "on_battery")
    assert c.get("/v1/info", headers=AUTH).json()["on_battery"] is True


def test_battery_is_fine_when_not_required(tmp_path):
    c, _ = client(tmp_path, only_on_power=False, on_battery=lambda: True)
    assert c.post("/v1/sessions", json=CREATE, headers=AUTH).status_code == 200


def test_low_battery_refuses_new_sessions_below_40_percent(tmp_path):
    power = {"percent": 45}
    c, _ = client(tmp_path, on_battery=lambda: True, battery_percent=lambda: power["percent"])
    sid = c.post("/v1/sessions", json=CREATE, headers=AUTH).json()["session_id"]
    path = c.post(f"/v1/sessions/{sid}/save_state", json={"name": "a"}, headers=AUTH).json()
    power["percent"] = 39
    # A running session keeps working: Host mode stops it at 30%.
    assert c.post(f"/v1/sessions/{sid}/forward_backward", json=FB, headers=AUTH).status_code == 200
    assert c.get("/v1/info", headers=AUTH).json()["battery_low"] is True
    c.delete(f"/v1/sessions/{sid}", headers=AUTH)
    assert code(c.post("/v1/sessions", json=CREATE, headers=AUTH)) == (503, "low_battery")
    body = {"path": path["path"], "with_optimizer": True}
    assert code(c.post("/v1/sessions/from_state", json=body, headers=AUTH)) == (503, "low_battery")
    power["percent"] = 40
    assert c.get("/v1/info", headers=AUTH).json()["battery_low"] is False
    assert c.post("/v1/sessions", json=CREATE, headers=AUTH).status_code == 200


@pytest.mark.parametrize(
    ("only_on_power", "on_battery", "percent"),
    # On AC, a Mac without a battery, power-only on AC.
    [(False, False, 10), (False, True, None), (True, False, 10)],
)
def test_low_battery_needs_a_battery_in_use_and_power_only_off(
    tmp_path, only_on_power, on_battery, percent
):
    c, _ = client(
        tmp_path,
        only_on_power=only_on_power,
        on_battery=lambda: on_battery,
        battery_percent=lambda: percent,
    )
    assert c.get("/v1/info", headers=AUTH).json()["battery_low"] is False
    assert c.post("/v1/sessions", json=CREATE, headers=AUTH).status_code == 200


def test_power_only_on_battery_is_still_on_battery_when_low(tmp_path):
    c, _ = client(tmp_path, only_on_power=True, on_battery=lambda: True, battery_percent=lambda: 5)
    assert code(c.post("/v1/sessions", json=CREATE, headers=AUTH)) == (503, "on_battery")
    assert c.get("/v1/info", headers=AUTH).json()["battery_low"] is False


def test_real_power_source_reads():
    assert isinstance(guards.on_battery(), bool)
    percent = guards.battery_percent()
    assert percent is None or 0 <= percent <= 100


# --- /info ---


def test_info(tmp_path):
    c, _ = client(tmp_path, max_model_gb=6.0)
    info = c.get("/v1/info", headers=AUTH).json()
    assert set(info) == {
        "chip",
        "memory_gb",
        "macos",
        "engine",
        "busy",
        "on_battery",
        "only_on_power",
        "battery_low",
        "max_model_gb",
        "version",
        "yours",
        "helping",
        "available",
    }
    assert info["chip"].startswith("Apple") or not guards.IS_MAC
    assert info["memory_gb"] >= 8
    assert info["engine"] == f"torch {torch.__version__}"
    assert info["max_model_gb"] == 6.0 and info["busy"] is False
    assert re.fullmatch(r"\d+\.\d+(\.\d+)?", info["macos"]) or not guards.IS_MAC
    c.post("/v1/sessions", json=CREATE, headers=AUTH)
    assert c.get("/v1/info", headers=AUTH).json()["busy"] is True
    assert c.get("/v1/info").status_code == 401


@pytest.mark.parametrize("only_on_power", [True, False])
def test_info_says_whether_battery_stops_new_jobs(tmp_path, only_on_power):
    # on_battery alone isn't "not taking jobs": only with only_on_power (SPEC-engine /info).
    c, _ = client(tmp_path, only_on_power=only_on_power, on_battery=lambda: True)
    info = c.get("/v1/info", headers=AUTH).json()
    assert info["on_battery"] is True and info["only_on_power"] is only_on_power
    r = c.post("/v1/sessions", json=CREATE, headers=AUTH)
    assert (r.status_code == 503) is only_on_power


def test_default_cap_is_75_percent_of_ram():
    assert guards.default_max_model_gb() == pytest.approx(guards.host_info()["memory_gb"] * 0.75)


# --- idle unload ---


def test_idle_session_is_unloaded_but_checkpoints_stay(tmp_path):
    c, engine = client(tmp_path)
    sid = c.post("/v1/sessions", json=CREATE, headers=AUTH).json()["session_id"]
    path = c.post(f"/v1/sessions/{sid}/save_state", json={"name": "a"}, headers=AUTH).json()
    assert engine.unload_idle(now=time.monotonic() + 29 * 60) is False
    assert engine.unload_idle(now=time.monotonic() + 31 * 60) is True
    assert engine.session is None and (tmp_path / sid / "weights" / "a").is_dir()
    r = c.post(f"/v1/sessions/{sid}/forward_backward", json=FB, headers=AUTH)
    assert code(r) == (404, "session_not_found")
    body = {"path": path["path"], "with_optimizer": True}
    assert c.post("/v1/sessions/from_state", json=body, headers=AUTH).status_code == 200


def test_every_kind_of_use_counts_as_activity(tmp_path):
    c, engine = client(tmp_path)
    sid = c.post("/v1/sessions", json=CREATE, headers=AUTH).json()["session_id"]
    engine.session.last_used -= 3600
    c.post("/v1/sample", json=sample_body(max_tokens=1), headers=AUTH)
    assert engine.unload_idle(now=time.monotonic() + 60) is False
    engine.session.last_used -= 3600
    c.post(f"/v1/sessions/{sid}/save_weights_for_sampler", json={"name": "x"}, headers=AUTH)
    assert engine.unload_idle(now=time.monotonic() + 60) is False


def test_a_loading_model_already_makes_the_host_busy(tmp_path, capsys):
    """PostLab reads this before it updates itself, and renters before they pick a host."""
    seen = []

    def factory(name):
        seen.append(state.info().busy)
        if len(seen) == 1:
            raise OSError("no network")
        return tiny_factory()(name)

    c, state = client(tmp_path, factory)
    with c:
        assert code(c.post("/v1/sessions", json=CREATE, headers=AUTH)) == (422, "invalid_request")
        assert not state.info().busy
        assert c.post("/v1/sessions", json=CREATE, headers=AUTH).status_code == 200
        assert seen == [True, True] and state.info().busy
    out = capsys.readouterr().out
    events = [e for e in ("session_loading", "session_load_failed", "session_started") if e in out]
    assert events == ["session_loading", "session_load_failed", "session_started"]
