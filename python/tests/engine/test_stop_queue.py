"""Host mode's stops and /info don't wait behind queued training calls (found at G3: an
unplugged host took 6 s to say so and over 15 s to stop the job)."""

import threading
import time

import httpx
from mlx_lm.models import llama

from postlab.engine.app import create_app

from ..conftest import KEY, serve_engine
from .conftest import datum, tiny_factory

AUTH = {"Authorization": f"Bearer {KEY}"}
FB = {"data": [datum([1, 5, 9, 13, 17], 2).model_dump(mode="json")], "loss_fn": "cross_entropy"}
OPT = {"adam_params": {"learning_rate": 1e-3}}


class Gate:
    """Makes the next forward pass block until ``release()``, like a long step on a big model."""

    def __init__(self):
        self.armed = False
        self.entered = threading.Event()
        self.open = threading.Event()

    def factory(self):
        inner = tiny_factory()
        gate = self

        def factory(base_model):
            model, tokenizer = inner(base_model)
            cls = type(model)

            class Gated(cls):
                def __call__(self, *args, **kwargs):
                    if gate.armed:
                        gate.armed = False
                        gate.entered.set()
                        gate.open.wait(30)
                    return super().__call__(*args, **kwargs)

            assert cls is llama.Model
            model.__class__ = Gated
            return model, tokenizer

        return factory

    def release(self):
        self.open.set()


def in_thread(fn):
    out = {}

    def run():
        out["r"] = fn()

    t = threading.Thread(target=run, daemon=True)
    t.start()
    return t, out


def start_long_step(url, gate):
    """A session whose forward_backward is running, with an optim_step queued behind it."""
    r = httpx.post(
        f"{url}/v1/sessions", json={"base_model": "mlx-community/tiny", "rank": 4}, headers=AUTH
    )
    assert r.status_code == 200, r.text
    sid = r.json()["session_id"]
    gate.armed = True
    running = in_thread(
        lambda: httpx.post(
            f"{url}/v1/sessions/{sid}/forward_backward", json=FB, headers=AUTH, timeout=30
        )
    )
    assert gate.entered.wait(10)
    queued = in_thread(
        lambda: httpx.post(
            f"{url}/v1/sessions/{sid}/optim_step", json=OPT, headers=AUTH, timeout=30
        )
    )
    time.sleep(0.3)  # the optim_step is now waiting for the worker
    return sid, running, queued


def test_a_battery_stop_fails_the_calls_already_queued(tmp_path):
    gate = Gate()
    app = create_app(KEY, gate.factory(), sessions_dir=tmp_path)
    with serve_engine(app=app) as url:
        sid, running, queued = start_long_step(url, gate)
        stop = in_thread(
            lambda: httpx.delete(
                f"{url}/v1/sessions/{sid}",
                params={"reason": "on_battery"},
                headers=AUTH,
                timeout=30,
            )
        )
        time.sleep(0.3)
        gate.release()
        for t, _ in (running, queued, stop):
            t.join(10)
        assert running[1]["r"].status_code == 200  # the step in flight finishes
        r = queued[1]["r"]
        assert r.status_code == 503 and r.json()["error"]["code"] == "on_battery", r.text
        assert stop[1]["r"].status_code == 200, stop[1]["r"].text
        assert (tmp_path / sid).exists()  # paused: its saves stay
        info = httpx.get(f"{url}/v1/info", headers=AUTH).json()
        assert info["busy"] is False


def test_a_stop_for_an_unknown_session_marks_nothing(tmp_path):
    with serve_engine(app=create_app(KEY, tiny_factory(), sessions_dir=tmp_path)) as url:
        r = httpx.delete(
            f"{url}/v1/sessions/s_nothere", params={"reason": "on_battery"}, headers=AUTH
        )
        assert r.status_code == 404
        r = httpx.delete(f"{url}/v1/sessions/s_nothere", headers=AUTH)
        assert r.status_code == 404 and r.json()["error"]["code"] == "session_not_found"


def test_info_answers_while_a_step_is_running(tmp_path):
    gate = Gate()
    app = create_app(KEY, gate.factory(), sessions_dir=tmp_path)
    with serve_engine(app=app) as url:
        _, running, queued = start_long_step(url, gate)
        try:
            started = time.monotonic()
            info = httpx.get(f"{url}/v1/info", headers=AUTH, timeout=5)
            assert info.status_code == 200 and info.json()["busy"] is True
            assert time.monotonic() - started < 1
        finally:
            gate.release()
            for t, _ in (running, queued):
                t.join(10)
