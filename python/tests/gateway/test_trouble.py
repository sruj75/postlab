"""What happens when something goes wrong: every row of SPEC-gateway's table."""

import asyncio
import contextlib
import json
import math
import socket
import threading
import time
from datetime import datetime

import httpx
import pytest
import tinker

from postlab.gateway import runs
from postlab.gateway.place import Place

from ..conftest import KEY, EngineServer
from .conftest import TOKEN
from .test_saving import BATCH, train, trainer

DEAD = 2**22 + 1  # above macOS's highest process number


def until(what, seconds=10):
    end = time.monotonic() + seconds
    while not what():
        assert time.monotonic() < end, "it never happened"
        time.sleep(0.02)


def on_the_mac(gateway, method, path, **params):
    headers = {"Authorization": f"Bearer {KEY}"}
    r = httpx.request(method, gateway.engine.url + path, headers=headers, params=params)
    return r.raise_for_status().json()


def busy(gateway):
    return on_the_mac(gateway, "GET", "/v1/info")["busy"]


def last(gateway):
    until(lambda: gateway.progress()[-1]["event"] in ("done", "error", "cancelled"))
    return gateway.progress()[-1]


class Wire:
    """The way to a Mac, which can be cut: its connections break, and new ones are refused."""

    def __init__(self, port):
        self.to, self.open = port, []
        self.server = socket.create_server(("127.0.0.1", 0))
        self.port = self.server.getsockname()[1]
        threading.Thread(target=self._accept, args=(self.server,), daemon=True).start()

    def _accept(self, server):
        while True:
            try:
                a, _ = server.accept()
            except OSError:
                return
            b = socket.create_connection(("127.0.0.1", self.to))
            self.open += [a, b]
            for x, y in ((a, b), (b, a)):
                threading.Thread(target=self._copy, args=(x, y), daemon=True).start()

    @staticmethod
    def _copy(x, y):
        with contextlib.suppress(OSError):
            while data := x.recv(65536):
                y.sendall(data)
        x.close()
        y.close()

    def cut(self):
        self.server.close()
        for s in self.open:
            with contextlib.suppress(OSError):
                s.shutdown(socket.SHUT_RDWR)
        self.open = []

    def mend(self):
        self.server = socket.create_server(("127.0.0.1", self.port))
        threading.Thread(target=self._accept, args=(self.server,), daemon=True).start()


@pytest.fixture
def wire(gateway, monkeypatch):
    wire = Wire(gateway.engine.port)

    async def find_place(*_):
        gateway.loop = asyncio.get_running_loop()
        return Place(f"http://127.0.0.1:{wire.port}", KEY, "Asha's MacBook", "mac-1")

    monkeypatch.setattr(gateway.runs, "find_place", find_place)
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


def test_a_mac_out_of_reach_for_too_long_ends_the_run(gateway, wire, monkeypatch):
    monkeypatch.setattr("postlab.gateway.place.RETRY_BUDGET_S", 0.3)
    tc = trainer(gateway)
    path = tc.save_state("here").result().path
    wire.cut()
    with pytest.raises(tinker.RequestFailedError, match="can't be reached.*last saved state"):
        train(tc, 1)
    end = last(gateway)
    assert (end["event"], end["code"]) == ("error", "unavailable")
    with pytest.raises(tinker.RequestFailedError, match="can't be reached"):  # also later calls
        train(tc, 1)
    wire.mend()
    again = gateway.client().create_training_client_from_state_with_optimizer(path).result()
    train(again, 1)


def test_the_mac_is_unplugged_and_the_script_starts_again_later(gateway):
    tc = trainer(gateway)
    train(tc, 2)
    path = tc.save_state("two").result().path
    expected = train(tc, 2)
    session = gateway.runs.active.session_id
    on_the_mac(gateway, "DELETE", f"/v1/sessions/{session}", reason="on_battery")
    with pytest.raises(tinker.RequestFailedError, match="on battery.*last saved state"):
        train(tc, 1)
    assert last(gateway)["code"] == "on_battery"
    again = gateway.client().create_training_client_from_state_with_optimizer(path).result()
    assert train(again, 2) == pytest.approx(expected, abs=1e-5)


def test_the_host_stops_the_run(gateway):
    tc = trainer(gateway)
    path = tc.save_state("gone").result().path
    session = gateway.runs.active.session_id
    on_the_mac(gateway, "DELETE", f"/v1/sessions/{session}", reason="stopped_by_host")
    with pytest.raises(tinker.RequestFailedError, match="The host stopped this job"):
        train(tc, 1)
    assert last(gateway)["code"] == "stopped_by_host"
    with pytest.raises(tinker.RequestFailedError, match="The host stopped this job"):
        gateway.client().create_training_client_from_state(path).result()


def test_after_a_long_sleep_the_mac_has_let_go(gateway):
    """Over 30 minutes without a call: the engine unloads the session, but keeps its files."""
    tc = trainer(gateway)
    path = tc.save_state("before").result().path
    gateway.engine.engine.unload_idle(now=math.inf)
    with pytest.raises(tinker.RequestFailedError, match="after 30 minutes.*last saved state"):
        train(tc, 1)
    assert last(gateway)["code"] == "session_not_found"
    train(gateway.client().create_training_client_from_state(path).result(), 1)


def test_a_state_the_mac_no_longer_has(gateway):
    tc = trainer(gateway)
    path = tc.save_state("old").result().path
    session = gateway.runs.active.session_id
    gateway.stop_run()
    until(lambda: gateway.runs.active is None)
    on_the_mac(gateway, "DELETE", f"/v1/sessions/{session}")  # Finish, or a day later
    with pytest.raises(tinker.RequestFailedError, match="no longer has tinker://.*24 hours"):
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


def test_a_script_that_went_silent(gateway, monkeypatch):
    tc = trainer(gateway)
    gateway.runs.runs[tc.model_id].script.pid = None  # not every system tells
    monkeypatch.setattr(runs, "SILENT_S", 0.5)
    assert last(gateway)["why"] == "The script went silent for 5 minutes."
    with pytest.raises(tinker.RequestFailedError, match="went silent"):
        train(tc, 1)


def test_starting_again_after_a_crash_is_quick(gateway, monkeypatch):
    crashed = trainer(gateway)
    gateway.runs.runs[crashed.model_id].script.pid = None
    monkeypatch.setattr(runs, "GONE_S", 0.5)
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
    written = "".join(f.read_text() for f in folder.iterdir()) + json.dumps(gateway.events)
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

    async def find_place(run, only, refused):
        asked.append((only, refused))
        server = gateway.engine if len(asked) == 1 else other
        return Place(server.url, KEY, f"Mac {len(asked)}", f"mac-{len(asked)}")

    monkeypatch.setattr(gateway.runs, "find_place", find_place)
    headers = {"Authorization": f"Bearer {KEY}"}
    body = {"base_model": "unsloth/tiny-bnb-4bit", "rank": 4}
    httpx.post(gateway.engine.url + "/v1/sessions", json=body, headers=headers).raise_for_status()
    train(trainer(gateway), 1)
    assert asked == [(None, None), (None, "busy")]
    about = json.loads(next(gateway.jobs.glob("*/job.json")).read_text())
    assert about["host_name"] == "Mac 2"
    other.stop()
