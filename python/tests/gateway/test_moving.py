"""A run whose Mac goes away, with the same numbers as if nothing had happened, and several runs at
once (SPEC-movable-runs)."""

import json
import random
import stat
import threading
import time

import pytest
import tinker

from postlab.network import moving
from postlab.network.place import Place
from postlab.runs.runs import Runs

from .conftest import BASE, until
from .test_saving import ADAM, BATCH, PROMPT, train, trainer

GREEDY = tinker.SamplingParams(max_tokens=4, temperature=0)


def everything(gateway):
    """Each kind of call, in an order that a state alone wouldn't bring back."""
    tc = trainer(gateway)
    found = train(tc, 2)
    tc.save_state("two").result()
    tc.forward_backward(BATCH[:2], "cross_entropy").result()  # two of these make one step
    tc.forward_backward(BATCH[1:], "cross_entropy").result()
    tc.optim_step(ADAM).result()
    sampler = tc.save_weights_and_get_sampling_client()
    found += train(tc, 1)
    found += sampler.compute_logprobs(PROMPT).result()[1:]
    found += sampler.sample(PROMPT, 1, GREEDY).result().sequences[0].tokens
    found += [tc.forward(BATCH, "cross_entropy").result().metrics["loss:sum"]]
    found += train(tc, 2)
    return found


@pytest.fixture(scope="module")
def undisturbed(tmp_path_factory):
    from .conftest import Macs

    one = Macs(tmp_path_factory.mktemp("undisturbed"), 1)
    yield everything(one)
    one.close()


CALLS = [
    ("sessions", 1),
    ("part", 3),
    ("part", 4),
    ("optim_step", 3),
    ("save_state", 1),
    ("save_weights_for_sampler", 1),
    ("answers", 1),
    ("answers", 2),
    ("part", 6),  # held out
]


@pytest.mark.parametrize("moment", ["before", "during", "after"])
@pytest.mark.parametrize("call, nth", CALLS)
def test_its_mac_leaves(macs, undisturbed, call, nth, moment):
    both = macs(2)
    both.leaves_at(0, call, nth, moment)
    assert everything(both) == pytest.approx(undisturbed, abs=1e-5)
    assert both.busy() == [0, 1] or both.busy() == [1]
    until(lambda: [e["step"] for e in both.progress("step")] == [1, 2, 3, 4, 5, 6])
    assert len(both.progress("moved")) == (0 if call == "sessions" else 1)


def test_a_copy_makes_the_way_short(macs, undisturbed, monkeypatch):
    monkeypatch.setattr(moving, "COPY_EVERY_S", 0.0)
    both = macs(2)
    tc = trainer(both)
    found = train(tc, 2)
    run = both.runs.active
    until(lambda: run.numbers.step == 2 and run.is_quiet)  # ``train`` doesn't wait for that
    until(lambda: run.computer.moving.calls.copy and run.computer.moving.copy is None)
    files = list(run.computer.moving.calls.folder.rglob("calls-*"))
    assert len(files) == 1 and stat.S_IMODE(files[0].stat().st_mode) == 0o600
    assert stat.S_IMODE(run.computer.moving.calls.folder.stat().st_mode) == 0o700
    both.leave(0)
    found += train(tc, 1)
    assert found[:2] == undisturbed[:2]
    moved = both.progress("moved")[0]
    assert moved["step"] == 2 and moved["again"] <= 1 and moved["host"]["chip"]
    assert tc.model_id == run.id
    both.stop_run()
    until(lambda: not both.runs.going and not run.computer.moving.calls.folder.exists())


@pytest.mark.parametrize("copies", [0.0, 600.0])
def test_the_next_mac_leaves_too_while_the_run_gets_there(macs, undisturbed, copies, monkeypatch):
    monkeypatch.setattr(moving, "COPY_EVERY_S", copies)
    three = macs(3)
    three.leaves_at(0, "part", 4, "during")
    three.leaves_at(1, "optim_step" if copies else "from_state", 1, "after")
    assert everything(three) == pytest.approx(undisturbed, abs=1e-5)
    assert three.runs.active.computer.macs == ["mac-2"]


def test_a_copy_that_doesnt_arrive_whole_changes_nothing(macs, undisturbed, monkeypatch):
    monkeypatch.setattr(moving, "COPY_EVERY_S", 0.0)
    real, broken = Place.fetch_state, []

    async def fetch(self, path, folder):
        if len(broken) % 2:
            broken.append(path)
            raise OSError(28, "No space left on device")
        broken.append(path)
        await real(self, path, folder)

    monkeypatch.setattr(Place, "fetch_state", fetch)
    both = macs(2)
    both.leaves_at(0, "part", 6, "before")
    assert everything(both) == pytest.approx(undisturbed, abs=1e-5)
    assert len(broken) > 2


def test_a_full_disk_here_and_then_the_mac_leaves(macs):
    both = macs(2)
    tc = trainer(both)
    both.runs.active.computer.moving.calls._parts[
        -1
    ].file.close()  # nothing can be written any more

    class Full:
        def write(self, _):
            raise OSError(28, "No space left on device")

        def close(self):
            pass

    both.runs.active.computer.moving.calls._parts[-1].file = Full()
    train(tc, 1)  # the run itself isn't bothered
    both.leave(0)
    with pytest.raises(tinker.RequestFailedError, match="disk was full"):
        train(tc, 1)


def test_a_saved_state_goes_on_at_another_mac_after_a_restart(macs):
    both = macs(2)
    tc = trainer(both)
    train(tc, 2)
    path = tc.save_state("two").result().path
    expected = train(tc, 2)
    run = both.runs.active
    until(lambda: run.states[0].here)
    both.stop_run()
    until(lambda: not both.runs.going)
    both.leave(0)

    later = Runs(both.network, both.jobs)
    assert later.saved[path].here
    both.runs.__dict__.update(later.__dict__)
    again = both.client().create_training_client_from_state_with_optimizer(path).result()
    assert train(again, 2) == pytest.approx(expected, abs=1e-5)
    assert both.runs.active.computer.macs == ["mac-1"]


def test_stopped_while_there_is_no_mac(macs):
    one = macs(1)
    tc = trainer(one)
    train(tc, 1)
    one.leave(0)
    late = tc.forward_backward(BATCH, "cross_entropy")
    until(lambda: one.progress("waiting") and one.runs.active.computer.waits_for)
    assert one.progress("waiting")[-1]["why"] == "Every Mac is busy or gone."
    one.stop_run()
    with pytest.raises(tinker.RequestFailedError, match="You stopped this run"):
        late.result()
    until(lambda: one.progress()[-1]["event"] == "cancelled")
    one.back(0)  # it's told that it's free
    until(lambda: not one.busy())


def test_ten_runs_from_one_script_on_the_macs_there_are(macs, undisturbed):
    three = macs(3)
    three.online.discard(2)
    client = three.client(display_name="sweep")
    found, trouble = {}, []

    def one(i):
        try:
            tc = client.create_lora_training_client(BASE, rank=4, seed=1).result()
            found[i] = train(tc, 4)
        except Exception as e:  # noqa: BLE001
            trouble.append(e)

    threads = [threading.Thread(target=one, args=(i,)) for i in range(10)]
    for t in threads:
        t.start()
    until(lambda: len(found) > 1, 30)
    three.online.add(2)  # joins halfway
    for t in threads:
        t.join(60)
    assert not trouble and len(found) == 10
    for losses in found.values():
        assert losses == pytest.approx(found[0], abs=1e-5)
    hosts = [json.loads(f.read_text())["host_id"] for f in three.jobs.glob("*/job.json")]
    assert set(hosts) == {"mac-0", "mac-1", "mac-2"}


def test_twenty_runs_on_eight_macs_that_come_and_go(macs):
    eight, rng, found, trouble = macs(8), random.Random(7), {}, []
    client = eight.client(display_name="many")
    expected = train(trainer(eight), 5)
    eight.stop_run()

    def one(i):
        try:
            tc = client.create_lora_training_client(BASE, rank=4, seed=1).result()
            found[i] = [x for _ in range(5) for x in train(tc, 1)]
        except Exception as e:  # noqa: BLE001
            trouble.append(e)

    threads = [threading.Thread(target=one, args=(i,)) for i in range(20)]
    for t in threads:
        t.start()
    until(lambda: found or trouble, 30)
    for _ in range(12):
        gone = rng.sample(range(8), 2)
        for i in gone:
            eight.leave(i)
        time.sleep(0.6)
        for i in gone:
            eight.back(i)
    for t in threads:
        t.join(60)
    assert not trouble and len(found) == 20
    for losses in found.values():
        assert losses == pytest.approx(expected, abs=1e-5)


def test_the_script_hears_why_it_waits(macs, monkeypatch, caplog):
    monkeypatch.setattr("postlab.gateway.api.SAY_AGAIN_S", 0.2)
    monkeypatch.setattr("postlab.gateway.api.WAIT_S", 0.2)
    monkeypatch.setattr("tinker.lib.queue_state_logger.PAUSE_GRACE_PERIOD", 0)
    one = macs(1)
    tc = trainer(one)
    one.leave(0)
    late = tc.forward_backward(BATCH, "cross_entropy")
    until(lambda: "is paused. Reason: Every Mac is busy or gone." in caplog.text)
    assert "try_again" not in caplog.text  # a wait is nothing to warn of
    one.back(0)
    late.result()
