"""Where a step's time goes: is it the Mac, the network, or the script? (SPEC-dashboard)"""

import asyncio
import time

import pytest
import tinker

from postlab.engine.session import Session
from postlab.gateway.place import Place

from .conftest import BASE
from .test_training import ROWS, theirs

SLOW = 0.25
PARTS = ("mac_s", "sending_s", "script_s")


def slow_mac(monkeypatch):
    quick = Session.optim_step
    monkeypatch.setattr(Session, "optim_step", lambda *a: (time.sleep(SLOW), quick(*a))[1])


def slow_network(monkeypatch):
    quick = Place.optim_step

    async def slow(*a):
        await asyncio.sleep(SLOW)
        return await quick(*a)

    monkeypatch.setattr(Place, "optim_step", slow)


@pytest.mark.parametrize("which", PARTS)
def test_the_slow_one_is_named_and_the_parts_add_up(gateway, monkeypatch, which):
    if which != "script_s":
        {"mac_s": slow_mac, "sending_s": slow_network}[which](monkeypatch)
    tc = gateway.client().create_lora_training_client(base_model=BASE, rank=4, seed=7).result()
    for _ in range(4):
        time.sleep(SLOW if which == "script_s" else 0)
        # Both on their way at once, as most scripts do it.
        tc.forward_backward([theirs(*row) for row in ROWS], "cross_entropy")
        tc.optim_step(tinker.AdamParams(learning_rate=1e-3)).result()
    steps = gateway.progress("step")
    # All together: now and then this Mac is slow for a moment by itself.
    spent = {part: sum(step[part] for step in steps[1:]) for part in PARTS}
    assert max(PARTS, key=spent.get) == which and spent[which] >= 3 * SLOW * 0.9
    assert all(step[part] >= 0 for step in steps for part in PARTS)
    for one, two in zip(steps, steps[1:], strict=False):
        whole = two["elapsed_s"] - one["elapsed_s"]
        assert sum(map(two.get, PARTS)) == pytest.approx(whole, abs=0.05)


def test_a_mac_too_old_to_say_how_long_it_worked_gets_no_parts(gateway, monkeypatch):
    seen = Place._send

    async def without(self, *a, **kw):
        out = await seen(self, *a, **kw)
        self.worked = None
        return out

    monkeypatch.setattr(Place, "_send", without)
    tc = gateway.client().create_lora_training_client(base_model=BASE, rank=4, seed=7).result()
    tc.forward_backward([theirs(*ROWS[0])], "cross_entropy")
    tc.optim_step(tinker.AdamParams(learning_rate=1e-3)).result()
    assert not set(PARTS) & set(gateway.progress("step")[0])
