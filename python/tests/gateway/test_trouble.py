"""What happens when something goes wrong: every row of SPEC-gateway's table."""

import asyncio
import json
import math
import os
import shutil
import threading
import time
from datetime import datetime

import httpx
import pytest
import tinker

from postlab.network import network
from postlab.network.place import Place
from postlab.network.team import Hand
from postlab.runs import runs

from ..conftest import KEY, EngineServer
from .conftest import TOKEN, Wire, until
from .test_saving import ADAM, BATCH, train, trainer

DEAD = 2**22 + 1  # above macOS's highest process number


def on_the_mac(gateway, method, path, **params):
    headers = {"Authorization": f"Bearer {KEY}"}
    r = httpx.request(method, gateway.engine.url + path, headers=headers, params=params)
    return r.raise_for_status().json()


def busy(gateway):
    return on_the_mac(gateway, "GET", "/v1/info")["busy"]


def last(gateway):
    until(lambda: gateway.progress()[-1]["event"] in ("done", "error", "cancelled"))
    return gateway.progress()[-1]


@pytest.fixture
def wire(gateway, monkeypatch):
    wire = Wire(gateway.engine.port)

    async def find(*_):
        gateway.loop = asyncio.get_running_loop()
        return [Hand(Place(f"http://127.0.0.1:{wire.port}", KEY, "Asha's MacBook", "mac-1"))]

    monkeypatch.setattr(gateway.network, "find", find)
    yield wire
    wire.cut()


def test_a_cut_connection_changes_no_loss(gateway, wire):
    uncut = trainer(gateway)
    expected = train(uncut, 12)
    gateway.stop_run()
    until(lambda: gateway.runs.active is None)

    tc, got = trainer(gateway), []
    training = threading.Thread(target=lambda: got.extend(train(tc, 12)))
    training.start()
    for _ in range(3):  # at any moment: before, during and after a call
        time.sleep(0.05)
        wire.cut()
        time.sleep(0.4)
        wire.mend()
    training.join(60)
    assert got == pytest.approx(expected, abs=1e-6)
    until(lambda: [e["step"] for e in gateway.progress("step")] == list(range(1, 13)))


def test_a_mac_out_of_reach_for_too_long_and_no_other(gateway, wire, quickly):
    """The run waits, says why, and goes on once there's a Mac."""
    expected = train(trainer(gateway), 4)
    gateway.stop_run()
    until(lambda: gateway.runs.active is None)
    tc = trainer(gateway)
    got = train(tc, 2)
    until(lambda: len(gateway.progress("step")) == 2)
    wire.cut()
    late = tc.forward_backward(BATCH, "cross_entropy")
    tc.optim_step(ADAM)
    until(lambda: gateway.progress("waiting"))
    assert "can't be reached" in gateway.progress("waiting")[0]["why"]
    time.sleep(1)
    wire.mend()
    got += [late.result().metrics["loss:sum"], *train(tc, 1)]
    assert got == pytest.approx(expected, abs=1e-5)
    moved = gateway.progress("moved")
    assert [(e["step"], e["again"]) for e in moved] == [(2, 2)]


def test_the_mac_is_unplugged_and_the_run_goes_on(gateway, quickly):
    expected = train(trainer(gateway), 4)
    gateway.stop_run()
    until(lambda: gateway.runs.active is None)
    tc = trainer(gateway)
    got = train(tc, 2)
    session = gateway.runs.active.computer.session_id
    on_the_mac(gateway, "DELETE", f"/v1/sessions/{session}", reason="on_battery")
    assert got + train(tc, 2) == pytest.approx(expected, abs=1e-5)
    assert "on battery" in gateway.progress("waiting")[0]["why"]


def test_the_host_stops_the_run_and_isnt_asked_again(macs):
    both = macs(2)
    tc = trainer(both)
    train(tc, 1)
    session = both.runs.active.computer.session_id
    headers = {"Authorization": f"Bearer {KEY}"}
    url = f"{both.engines[0].url}/v1/sessions/{session}?reason=stopped_by_host"
    httpx.delete(url, headers=headers).raise_for_status()
    train(tc, 1)
    assert both.runs.active.computer.macs == ["mac-1"] and both.busy() == [1]
    both.leave(1)
    late = tc.forward_backward(BATCH, "cross_entropy")
    until(lambda: both.runs.active.computer.waits_for)
    time.sleep(0.5)
    assert both.busy() == [1]  # not the first one, though it's free
    both.back(1)
    late.result()


def test_after_a_long_sleep_the_mac_has_let_go(gateway, quickly):
    """Over 30 minutes without a call: the engine unloads the session, and the run is brought
    back."""
    tc = trainer(gateway)
    first = train(tc, 1)
    until(lambda: gateway.engine.engine.session.steps_done == 1)
    gateway.engine.engine.unload_idle(now=math.inf)
    assert train(tc, 1)[0] < first[0]
    assert "after 30 minutes" in gateway.progress("waiting")[0]["why"]


def test_a_state_the_mac_no_longer_has(gateway):
    tc = trainer(gateway)
    train(tc, 2)
    path = tc.save_state("old").result().path
    expected = train(tc, 1)
    run = gateway.runs.active
    until(lambda: run.states[0].here)
    gateway.stop_run()
    until(lambda: gateway.runs.active is None)
    on_the_mac(
        gateway, "DELETE", f"/v1/sessions/{run.computer.session_id}"
    )  # Finish, or a day later
    again = gateway.client().create_training_client_from_state(path).result()
    assert train(again, 1) == pytest.approx(expected, abs=1e-5)  # it's on this Mac
    gateway.stop_run()
    until(lambda: gateway.runs.active is None)
    run.states[0].here = None  # deleted by hand, and there too
    moved = run.states[0].on["mac-1"].split("/")[2]
    on_the_mac(gateway, "DELETE", f"/v1/sessions/{moved}")
    with pytest.raises(tinker.RequestFailedError, match="No Mac has tinker://.*24 hours"):
        gateway.client().create_training_client_from_state(path).result()


def test_stop_in_the_app(gateway):
    tc = trainer(gateway)
    train(tc, 2)
    until(lambda: len(gateway.progress("step")) == 2)
    waiting = [tc.forward_backward(BATCH, "cross_entropy") for _ in range(40)]
    gateway.stop_run()
    with pytest.raises(tinker.RequestFailedError, match="You stopped this run in PostLab"):
        waiting[-1].result()
    assert last(gateway) == {
        "event": "cancelled",
        "step": 2,
        "why": "You stopped this run in PostLab.",
    }
    assert not busy(gateway)


def test_the_script_ended(gateway):
    """The SDK says nothing when a script is through. Its process is gone."""
    tc = trainer(gateway)
    losses = train(tc, 3)
    tc.save_weights_for_sampler("first").result()
    train(tc, 1)
    path = tc.save_weights_for_sampler("final").result().path
    tc.save_state("later").result()
    run = gateway.runs.runs[tc.model_id]
    assert run.script.pid  # found by the port it called from
    run.script.pid = DEAD
    end = last(gateway)
    assert end["event"] == "done" and end["why"] == "The script ended."
    tokens = sum(d.model_input.length for d in BATCH)
    weights = sum(sum(d.loss_fn_inputs["weights"].tolist()) for d in BATCH)
    assert end["first_loss"] == pytest.approx(losses[0] / weights)
    assert gateway.progress("step")[0]["tokens"] == tokens
    assert end["sampler_path"].endswith("/sampler_weights/final") and path.endswith("/final")
    folder = run.journal.folder / "adapter"
    assert {f.name for f in folder.iterdir()} == {
        "adapter_config.json",
        "adapter_model.safetensors",
    }
    assert gateway.progress("adapter")[0]["dir"] == str(folder)
    assert not busy(gateway)
    trainer(gateway)  # the next one can start


def test_the_process_is_looked_for_again(gateway, tmp_path, monkeypatch):
    which, once = shutil.which, tmp_path / "once"
    lsof = tmp_path / "lsof"
    real = which("lsof", path="/usr/sbin:/usr/bin")
    lsof.write_text(f'#!/bin/sh\n[ -e "{once}" ] && exec {real} "$@"\ntouch "{once}"\n')
    lsof.chmod(0o755)
    monkeypatch.setattr(
        shutil, "which", lambda name, **kw: str(lsof) if name == "lsof" else which(name, **kw)
    )
    assert gateway.runs.runs[trainer(gateway).model_id].script.pid == os.getpid()
    assert once.exists()


def test_a_script_that_went_silent(gateway, monkeypatch):
    tc = trainer(gateway)
    gateway.runs.runs[tc.model_id].script.pid = None  # not every system tells
    monkeypatch.setattr("postlab.runs.script.SILENT_S", 0.5)
    assert last(gateway)["why"] == "The script went silent for 5 minutes."
    with pytest.raises(tinker.RequestFailedError, match="went silent"):
        train(tc, 1)


def test_starting_again_after_a_crash_is_quick(gateway, quickly, monkeypatch):
    crashed = trainer(gateway)
    gateway.runs.runs[crashed.model_id].script.pid = None
    monkeypatch.setattr(runs, "GONE_S", 0.5)
    monkeypatch.setattr(network, "QUIET_S", 60)  # it isn't lent: it's over
    train(trainer(gateway), 1)


def test_the_script_closes_its_client(gateway):
    with gateway.client(display_name="tidy") as client:
        tc = client.create_lora_training_client(base_model="unsloth/tiny-bnb-4bit", rank=4)
        tc = tc.result()
        train(tc, 2)
    assert last(gateway)["why"] == "The script ended."
    assert len(gateway.progress("step")) == 2 and not busy(gateway)


def test_a_result_that_cannot_be_copied_is_said(gateway, monkeypatch):
    tc = trainer(gateway)
    tc.save_weights_for_sampler("final").result()
    run = gateway.runs.runs[tc.model_id]

    def full(*_):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr("postlab._weights.unpack_adapter", full)
    monkeypatch.setattr("postlab.network.moving.adapter_of", full)
    run.script.pid = DEAD
    assert "couldn't be copied to this Mac: No space left" in last(gateway)["message"]


def test_what_is_written_down(gateway):
    """Steps and held-out losses, told apart by themselves. No examples, no keys."""
    client = gateway.client(display_name="my first")
    tc = client.create_lora_training_client(base_model="unsloth/tiny-bnb-4bit", rank=4, seed=1)
    tc = tc.result()
    held = [tc.forward(BATCH[:1], "cross_entropy"), tc.forward(BATCH[1:], "cross_entropy")]
    held = sum(f.result().metrics["loss:sum"] for f in held)
    train(tc, 2)
    tc.forward_backward_custom(BATCH, lambda _, logprobs: (-sum(x.sum() for x in logprobs), {}))
    tc.optim_step(tinker.AdamParams(learning_rate=1e-3)).result()
    tc.forward(BATCH, "cross_entropy").result()
    tc.save_state("s").result()

    weight = sum(sum(d.loss_fn_inputs["weights"].tolist()) for d in BATCH)
    checks = gateway.progress("held_out")
    assert [e["step"] for e in checks] == [0, 3]
    assert checks[0]["loss"] == pytest.approx(held / weight)
    steps = gateway.progress("step")
    assert ["loss" in e for e in steps] == [True, True, False]  # only the script knows its own
    assert steps[0]["examples"] == 3 and steps[0]["lr"] == 1e-2
    saved = gateway.progress("checkpoint")[0]
    assert saved["path"] == f"tinker://{tc.model_id}/weights/s"
    assert datetime.fromisoformat(saved["time"]).tzinfo is not None

    folder = next(gateway.jobs.iterdir())
    about = json.loads((folder / "job.json").read_text())
    assert about["job_id"] == folder.name and about["source"] == "code"
    assert (about["name"], about["host_name"], about["host_id"]) == (
        "my first",
        "Asha's MacBook",
        "mac-1",
    )
    written = "".join(f.read_text() for f in folder.iterdir() if f.is_file()) + json.dumps(
        gateway.events
    )
    assert KEY not in written and TOKEN not in written
    assert 'tokens": [' not in written and "target" not in written


def test_a_run_that_starts_is_seen_at_once(gateway):
    trainer(gateway)
    kinds = [e["event"] for e in gateway.events]
    assert kinds[0] == "run"
    assert [e["progress"]["event"] for e in gateway.events if e["event"] == "progress"] == [
        "started",
        "session",
    ]


def test_a_mac_that_says_no_is_replaced_by_the_next(gateway, tmp_path, monkeypatch):
    other = EngineServer(tmp_path / "other")
    asked = []

    async def find(_need, only, said_no):
        asked.append((only, *(said_no.values() or [None])))
        server = gateway.engine if len(asked) == 1 else other
        return [Hand(Place(server.url, KEY, f"Mac {len(asked)}", f"mac-{len(asked)}"))]

    monkeypatch.setattr(gateway.network, "find", find)
    headers = {"Authorization": f"Bearer {KEY}"}
    body = {"base_model": "unsloth/tiny-bnb-4bit", "rank": 4}
    httpx.post(gateway.engine.url + "/v1/sessions", json=body, headers=headers).raise_for_status()
    train(trainer(gateway), 1)
    assert asked == [(None, None), (None, "busy")]
    about = json.loads(next(gateway.jobs.glob("*/job.json")).read_text())
    assert about["host_name"] == "Mac 2"
    other.stop()
