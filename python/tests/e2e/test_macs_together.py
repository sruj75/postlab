"""One real model on two engine processes that reach each other over iroh, with PostLab's gateway
process in front, driven as the app does it. Both use this Mac's GPU: it's about the numbers and the
way, not the time."""

import base64
import contextlib
import json
import random
import subprocess
import sys
import threading

import httpx
import numpy as np
import pytest
import tinker

from postlab import models
from postlab.tunnel import endpoint

from ..conftest import KEY
from ..gateway.test_helper import Helper, there
from ..tunnel.conftest import make_dialer  # noqa: F401  (a fixture)

pytestmark = pytest.mark.slow
MODEL = "Qwen/Qwen3-0.6B"
ADAM = tinker.AdamParams(learning_rate=1e-4)


class Lent:
    """The engine of somebody's Mac, as its app starts it."""

    def __init__(self, folder, name, renter, max_gb):
        folder.mkdir()
        for file, text in {
            "key": KEY,
            "identity": base64.urlsafe_b64encode(endpoint.new_identity()).decode().rstrip("="),
        }.items():
            (folder / file).write_text(text)
            (folder / file).chmod(0o600)
        self.proc = subprocess.Popen(
            [sys.executable, "-I", "-m", "postlab.engine", "--key-file", str(folder / "key")]
            + ["--port", "0", "--identity-file", str(folder / "identity"), "--relay", "off"]
            + ["--connections", "--max-model-gb", str(max_gb)],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        self.seen, events = [], {}
        while not {"engine_ready", "network"} <= events.keys():
            event = json.loads(self.proc.stdout.readline())
            events[event["event"]] = event
        threading.Thread(target=lambda: self.seen.extend(self.proc.stdout), daemon=True).start()
        self.name, self.network = name, events["network"]
        self.id = self.network["endpoint_id"]
        here = f"http://127.0.0.1:{events['engine_ready']['port']}/v1/people"
        headers = {"Authorization": f"Bearer {KEY}"}
        assert httpx.put(here, headers=headers, json={"macs": {renter: "me"}}).is_success

    def url(self, dialer):
        opening = dialer.open(self.id, addresses=self.network["addresses"])
        return f"http://127.0.0.1:{endpoint.run(opening).result(10)}"


@contextlib.contextmanager
def postlab(tmp_path, dialer, max_gb):
    """PostLab with these Macs. It hears of them as the app says it."""
    renter = str(endpoint.run(dialer.endpoint()).result(10).id())
    macs = [Lent(tmp_path / f"mac{i}", f"Mac {i}", renter, gb) for i, gb in enumerate(max_gb)]
    (tmp_path / "jobs").mkdir()
    helper = Helper(tmp_path / "jobs").ready()
    has = {models.file_for(MODEL): models.weights_gb(MODEL)}  # both on this Mac's disk
    about = [
        (mac, {"max_model_gb": gb, "has_gb": has}) for mac, gb in zip(macs, max_gb, strict=True)
    ]
    helper.hears(*(there(m.name, m.url(dialer), id=m.id, **says) for m, says in about))
    threading.Thread(target=lambda: helper.lines.extend(helper.proc.stdout), daemon=True).start()
    try:
        yield helper, macs
    finally:
        helper.proc.kill()
        for mac in macs:
            mac.proc.kill()


def batch(step, examples=8, tokens=40):
    rng = random.Random(step)
    words = [rng.randrange(1000, 9000) for _ in range(6)]
    out = []
    for _ in range(examples):
        ids = [rng.choice(words) for _ in range(tokens + 1)]
        inputs = {"target_tokens": ids[1:], "weights": [1.0] * tokens}
        out.append(
            tinker.Datum(model_input=tinker.ModelInput.from_ints(ids[:-1]), loss_fn_inputs=inputs)
        )
    return out


def losses(helper, steps, examples=8, rank=8):
    client = (
        helper.client().create_lora_training_client(base_model=MODEL, rank=rank, seed=7).result()
    )
    found = []
    for step in range(steps):
        did = client.forward_backward(batch(step % 2, examples), "cross_entropy")
        client.optim_step(ADAM).result()
        found.append(did.result().metrics["loss:sum"])
    return found


@pytest.fixture
def dialer(make_dialer):  # noqa: F811
    return make_dialer(identity=endpoint.new_identity())


def mail(mac):
    """How often another Mac handed it something."""
    return sum("/mail/" in line for line in mac.seen)


def test_the_same_numbers_as_on_one_mac(tmp_path, dialer):
    found = {}
    for name, gb in [("alone", [3]), ("split", [1.2, 1.2])]:
        (tmp_path / name).mkdir()
        with postlab(tmp_path / name, dialer, gb) as (helper, macs):
            found[name] = losses(helper, 4)
            print(name, found[name], [m.seen[-3:] for m in macs])
    assert found["alone"][-1] < found["alone"][0]
    np.testing.assert_allclose(found["split"], found["alone"], rtol=2e-3)


def test_another_mac_joins_and_does_a_share(tmp_path, dialer):
    with postlab(tmp_path, dialer, [3, 3]) as (helper, macs):
        found = losses(helper, 5, examples=24, rank=2)  # small steps aren't worth sharing
        page = [json.loads(line) for line in helper.lines]
        there = sum("/part" in line for line in macs[1].seen)
    print(found, there, page[-3:])
    assert there > 0 and mail(macs[1]) > 0
    assert found[-1] < found[0]
