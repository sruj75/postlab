"""Fine-tuning runs, from ``launch()`` to the end and beyond."""

import contextlib
import json
import math
import os
import signal
import sys
import time
from types import SimpleNamespace

import httpx
import numpy as np
import pytest
import tinker

from postlab import CheckpointType, HuggingFaceDataset, PostLabError, TrainingRun, recipes
from postlab.gateway.runs import Runs
from postlab.gateway.wire import KEPT, Refused
from postlab.training import cli, job
from postlab.training import run as run_module
from postlab.training.job import due, rate, shuffled
from postlab.training.settings import Recipe, plan

from ..conftest import KEY
from ..gateway.conftest import BASE
from .conftest import DATA, HELD_OUT, Chats, adapter, config, go, trained

STATUS = run_module.TrainingRunStatus


def same(a, b):
    return a.keys() == b.keys() and all(np.allclose(a[k], b[k], atol=1e-6) for k in a)


def steps(gateway):
    return [e["step"] for e in gateway.progress("step")]


# What a run does


def test_it_trains_says_how_it_went_and_saves(here):
    run = trained(num_epoch=3, eval_dataset=HELD_OUT)
    assert (run.status, run.step, run.steps, run.error) == (STATUS.COMPLETED, 6, 6, None)
    # At the end of each pass of 5 examples in batches of 2.
    assert [c.name for c in run.checkpoints()] == ["iter_0000002", "iter_0000004", "iter_0000006"]
    latest = run.latest_checkpoint()
    assert latest.checkpoint_type is CheckpointType.lora
    assert run.model.model_path == latest.path and latest.path.startswith("postlab://")
    assert run.checkpoint_dir == latest.path.removesuffix("/iter_0000006")

    (started,) = here.progress("started")
    assert (started["steps"], started["examples"]) == (6, 5)
    before, after = here.progress("held_out")
    assert (before["step"], after["step"]) == (0, 6)
    assert run.metrics["eval/loss"] == pytest.approx(after["loss"], rel=1e-5)
    losses = [e["loss"] for e in here.progress("step")]
    assert losses[-1] < losses[0]
    assert adapter(here, run)
    assert not (run.folder / "train.jsonl").exists()  # nothing needs it any more


def test_the_loss_is_the_mean_over_the_batchs_answer_tokens(here):
    """As in Dojo: a long answer counts for more than a short one."""
    trained(num_rollout=1, rollout_shuffle=False, dataset=Chats(("one", "a"), ("two", "bbb")))
    (step,) = here.progress("step")
    # Untrained weights: about ln(64), however long the answers are.
    assert step["loss"] == pytest.approx(math.log(64), rel=0.1)


def test_held_out_examples_change_nothing_in_the_training(here):
    a = adapter(here, trained(num_rollout=4, eval_dataset=HELD_OUT, eval_interval=1))
    assert [e["step"] for e in here.progress("held_out")] == [0, 1, 2, 3, 4]
    b = adapter(here, trained(num_rollout=4))
    assert same(a, b)


def test_little_data_and_rows_that_are_there_twice_are_said(here, capsys):
    config(dataset=Chats(*DATA.pairs, *DATA.pairs), hold_back=4, num_epoch=1).launch()
    said = capsys.readouterr().out
    assert "of them are in the training data too" in said
    assert "That's 3 steps, which is few." in said and "higher than 1" in said
    config(hold_back=1, num_rollout=2).launch()
    said = capsys.readouterr().out
    assert "training data too" not in said and "steps, which" not in said


def test_too_long_examples_are_left_out_and_said(here, capsys):
    run = trained(num_rollout=1, dataset=Chats(*DATA.pairs, ("x" * 3000, "y")))
    assert run.status is STATUS.COMPLETED
    assert "1 of 6 examples in train.jsonl are longer than 2,048" in capsys.readouterr().out


# The order and the rate, as in Dojo's engine


def settled(**settings):
    return plan(Recipe(loss_type="sft_loss", **settings))[0]


def test_each_pass_has_every_example_once_and_another_order():
    first, second = (shuffled(5, settled(), number) for number in (0, 1))
    assert sorted(first) == sorted(second) == list(range(5)) and first != second

    def picked(done, **settings):
        about = SimpleNamespace(plan=settled(global_batch_size=2, **settings), examples="12345")
        return recipes.Chat().picks(about, done)

    assert picked(1) == list(first[2:4])
    assert picked(2) == [first[4], second[0]]  # what a pass has left over begins the next batch
    assert picked(2, rollout_shuffle=False) == [4, 0]


def test_when_it_saves():
    assert [d for d in range(1, 11) if due(d, 4, 10, None)] == [4, 8, 10]
    assert [d for d in range(1, 11) if due(d, sys.maxsize, 10, 5)] == [5, 10]
    assert not due(10, None, 10, 5)


@pytest.mark.parametrize(
    ("settings", "wanted"),
    [
        ({}, [1, 1, 1, 1]),
        ({"lr_decay_style": "linear"}, [1, 0.75, 0.5, 0.25]),
        ({"lr_decay_style": "cosine"}, [1, 0.85355, 0.5, 0.14645]),
        ({"lr_decay_style": "inverse-square-root"}, [1, 1, 0.70711, 0.57735]),
        ({"extra_config": {"lr_warmup_iters": 2}}, [0, 0.5, 1, 1]),
        ({"lr_decay_style": "linear", "extra_config": {"min_lr": 0.6}}, [1, 0.9, 0.8, 0.7]),
    ],
)
def test_the_learning_rate(settings, wanted):
    p = settled(lr=1.0, **settings)
    assert [rate(p, done, 4) for done in range(4)] == pytest.approx(wanted, abs=1e-5)


# Going on


def test_a_new_run_from_a_checkpoint_has_a_fresh_optimizer_and_count(here):
    first = trained(num_rollout=2)
    second = trained(num_rollout=2, resume_from_checkpoint=first.latest_checkpoint())
    assert second.training_run_id != first.training_run_id
    assert steps(here) == [1, 2]
    fresh = adapter(here, second)
    kept = trained(num_rollout=4, load=first.checkpoint_dir)  # Dojo's way to carry on
    assert steps(here) == [3, 4]
    assert not same(fresh, adapter(here, kept))
    assert same(adapter(here, kept), adapter(here, trained(num_rollout=4)))


@pytest.fixture
def quick(monkeypatch):
    monkeypatch.setattr(job, "WAITS_S", (0.05,))
    monkeypatch.setattr(job, "STATE_EVERY_S", 0.0)  # a state after every step


def cut_at(monkeypatch, step, how):
    """``how`` happens once, after this step."""
    show, times = job.Job._show, []

    def then(self, numbers):
        show(self, numbers)
        if self.run.step == step and "lr" in numbers and not times:
            times.append(1)
            how(self)

    monkeypatch.setattr(job.Job, "_show", then)


def test_a_run_that_lost_its_mac_goes_on_to_the_same_weights(here, quick, monkeypatch):
    whole = adapter(here, trained(num_rollout=6, eval_dataset=HELD_OUT))

    def lose_the_mac(_):
        url = here.engine.url
        headers = {"Authorization": f"Bearer {KEY}"}
        session = here.progress("session")[-1]["session_id"]
        httpx.delete(f"{url}/v1/sessions/{session}?keep_saved=true", headers=headers)

    cut_at(monkeypatch, 4, lose_the_mac)
    run = trained(num_rollout=6, eval_dataset=HELD_OUT)
    assert (run.status, run.step) == (STATUS.COMPLETED, 6)
    assert [e["again"] for e in here.progress("moved")] == [4] and not here.progress("resumed")
    assert steps(here) == [1, 2, 3, 4, 5, 6]
    assert same(whole, adapter(here, run))


def test_a_call_that_fails_doesnt_look_like_the_end_of_the_run(here, quick, monkeypatch):
    """It said "Stopped by you" until the run had a Mac again."""
    whole = adapter(here, trained(num_rollout=6))

    def fail(_):
        raise tinker.TinkerError("a call took too long")

    cut_at(monkeypatch, 4, fail)
    run = trained(num_rollout=6)
    assert (run.status, run.step) == (STATUS.COMPLETED, 6)
    assert same(whole, adapter(here, run))
    kinds = [e["event"] for e in here.progress()]
    assert kinds.count("started") == 2 and "resumed" in kinds
    assert not {"cancelled", "error", "done"} & set(kinds[:-1]) and kinds[-1] == "done"


def test_stop_between_two_tries_ends_it_for_good(here, quick, monkeypatch):
    monkeypatch.setattr(job, "WAITS_S", (0.5,))

    def fail(_):
        here.stop_run()
        raise tinker.TinkerError("a call took too long")

    cut_at(monkeypatch, 2, fail)
    run = trained(num_rollout=6)
    assert (run.status, run.error) == (STATUS.CANCELLED, "You stopped this run in PostLab.")
    assert here.progress()[-1]["event"] == "cancelled"
    here.runs.stopped.clear()  # what Continue does: it's another process
    assert go(run).status is STATUS.COMPLETED


def test_a_killed_run_says_so_and_carries_on_when_asked(here, quick, monkeypatch):
    whole = adapter(here, trained(num_rollout=6))

    class Killed(BaseException):
        pass

    def die(training):
        training.run.write = lambda: None
        raise Killed

    cut_at(monkeypatch, 4, die)
    run = config(num_rollout=6).launch()
    with pytest.raises(Killed):
        go(run)
    cut = TrainingRun.from_id(run.training_run_id)
    assert cut.status is STATUS.FAILED
    assert (
        cut.error == f"The run was cut off. Carry on with: postlab run resume {run.training_run_id}"
    )
    with pytest.raises(RuntimeError, match="cut off"):
        run.wait()

    again = go(cut)
    assert (again.status, again.step) == (STATUS.COMPLETED, 6)
    assert same(whole, adapter(here, again))


def test_stop_in_the_app_ends_it_for_good(here, quick, monkeypatch):
    cut_at(monkeypatch, 2, lambda _: here.stop_run())
    run = trained(num_rollout=50)
    assert run.status is STATUS.CANCELLED
    assert run.error == "You stopped this run in PostLab."
    assert run.step < 50


def test_a_state_that_is_gone_is_said_plainly(here):
    first = trained(num_rollout=1)
    c = first.latest_checkpoint()
    c.path = c.path.replace("iter_0000001", "iter_0000009")
    run = trained(resume_from_checkpoint=c)
    assert run.status is STATUS.FAILED
    assert run.error == f"PostLab has no saved state {c.path}. {KEPT}"


def test_no_mac_at_the_start_is_the_answer(here):
    async def nobody(*_):
        raise Refused("No Mac is online.")

    here.runs.find_place = nobody
    run = trained(num_rollout=1)
    assert (run.status, run.error) == (STATUS.FAILED, "No Mac is online.")


# Its own process


def until_over(gateway, how="done"):
    """The Mac is free, and what the run saved is on this one."""
    end = time.monotonic() + 15
    while gateway.runs.active or [e["event"] for e in gateway.progress()[-1:]] != [how]:
        assert time.monotonic() < end, gateway.progress()[-1:]
        time.sleep(0.02)


def test_launch_returns_at_once_and_any_script_finds_the_run(process, capfd):
    began = time.monotonic()
    run = config(num_rollout=3).launch()
    assert time.monotonic() - began < 2
    assert "This run needs this Mac" in capfd.readouterr().out
    other = TrainingRun.from_id(run.training_run_id)
    assert other.status is STATUS.RUNNING and not other.done()
    assert run.result(timeout=60) is run
    said = capfd.readouterr().out
    assert "step 3/3 loss=" in said and f"Training complete: {run.training_run_id}" in said
    assert other.done() and other.step == 3


def test_close_stops_it_and_frees_the_mac(process):
    with contextlib.suppress(ZeroDivisionError), config(num_rollout=5000).launch() as run:
        while not run.metrics:
            assert not run.done(), run.error
            time.sleep(0.05)
    assert run.status is STATUS.STOPPED
    until_over(process, "cancelled")


def test_one_that_was_killed_is_not_done(process):
    """Its last saved weights come here all the same."""
    run = config(num_rollout=5000, save_interval=1).launch()
    while not run.checkpoints():
        assert not run.done(), run.error
        time.sleep(0.05)
    os.kill(int((run.folder / "pid").read_text()), signal.SIGKILL)
    until_over(process, "error")
    assert process.progress()[-1]["code"] == "cut_off"
    assert process.progress("adapter")


def test_an_error_in_a_recipe_is_not_done_either(here, monkeypatch):
    def broken(self, job):
        job.client = job.open()
        raise ZeroDivisionError("no steps")

    monkeypatch.setattr(recipes.Chat, "train", broken)
    with pytest.raises(ZeroDivisionError):
        trained(num_rollout=2)
    until_over(here, "error")
    end = here.progress()[-1]
    assert (end["code"], end["message"]) == ("recipe_failed", "ZeroDivisionError: no steps")


def test_no_keys_on_the_disk(process):
    run = config(num_rollout=1).launch()
    run.wait(timeout=60)
    for file in run.folder.iterdir():
        assert "tml-" not in file.read_text(), file.name


def test_without_postlab_nothing_starts(here, monkeypatch):
    monkeypatch.setenv("TINKER_BASE_URL", here.url)
    monkeypatch.setenv("TINKER_API_KEY", "tml-wrong-key-0123456789")
    with pytest.raises(PostLabError, match="Wrong key"):
        config().launch()
    monkeypatch.setenv("TINKER_BASE_URL", "http://127.0.0.1:9")
    with pytest.raises(PostLabError, match="Is it open"):
        config().launch()
    monkeypatch.delenv("TINKER_API_KEY")
    with pytest.raises(PostLabError, match="TINKER_API_KEY isn't"):
        config().launch()


def test_an_unknown_id_and_raw_data():
    with pytest.raises(KeyError, match="no training run"):
        TrainingRun.from_id("nobody-1")
    raw = HuggingFaceDataset("a/b", input_column="text", input_format="raw")
    with pytest.raises(PostLabError, match="raw"):
        config(dataset=raw).launch()


def test_settings_file_is_plain(here):
    run = config().launch()
    assert json.loads((run.folder / "settings.json").read_text())["plan"]["batch"] == 2


def test_a_restarted_postlab_is_waited_for(here, quick, monkeypatch):
    """Quit and opened again: its gateway knows the saved states, but none of the clients."""

    def restart(_):
        fresh = Runs(here.find_place, here.jobs, here.runs.say)
        here.runs.__dict__.update(fresh.__dict__)
        httpx.delete(
            f"{here.engine.url}/v1/sessions/{here.progress('session')[-1]['session_id']}",
            params={"keep_saved": True},
            headers={"Authorization": f"Bearer {KEY}"},
        )

    cut_at(monkeypatch, 3, restart)
    run = trained(num_rollout=5)
    assert (run.status, run.step) == (STATUS.COMPLETED, 5), run.error


def test_a_process_that_was_killed_is_resumed_from_the_command_line(process):
    run = config(num_rollout=3000, save_interval=5).launch()
    while not run.saved:
        assert not run.done(), run.error
        time.sleep(0.02)
    os.kill(int((run.folder / "pid").read_text()), signal.SIGKILL)
    while not run.done():
        time.sleep(0.02)
    assert run.error == run_module.CUT_OFF.format(id=run.training_run_id)
    at = run.state["step"]
    assert cli.main(["run", "resume", run.training_run_id]) == 0
    assert cli.main(["run", "resume", run.training_run_id]) == 1  # it's running
    while not process.progress("resumed"):
        assert not run.done(), run.error
        time.sleep(0.02)
    assert process.progress("resumed")[0]["from_step"] == at
    run.close()
    assert run.status is STATUS.STOPPED


def shown(gateway):
    """What the app has been told of runs, newest last: each ID once."""
    return list(dict.fromkeys(e["id"] for e in gateway.events if e["event"] == "run"))


def test_a_run_is_in_the_app_as_soon_as_launch_is_back(here):
    run = config(num_rollout=2).launch()
    (there,) = shown(here)
    about = json.loads((here.jobs / there / "job.json").read_text())
    assert about["training_run_id"] == run.training_run_id
    assert about["name"].startswith("Chat · ") and about["base_model"] == BASE
    assert here.runs.active is None and here.progress() == []
    assert go(run).status is STATUS.COMPLETED
    until_over(here)
    assert shown(here) == [there], "it goes on in the same place"


def test_a_run_that_ends_before_it_begins_says_why(here, monkeypatch):
    def broken(self, job, chat):
        raise ValueError("no such role")

    run = config(num_rollout=2).launch()
    monkeypatch.setattr(recipes.Chat, "prepare", broken)
    assert go(run).status is STATUS.FAILED
    (end,) = here.progress()
    assert (end["event"], end["code"]) == ("error", "recipe_failed")
    assert end["message"] == "example 1: no such role"


def test_a_run_that_is_killed_before_it_begins_doesnt_stay(process):
    run = config(num_rollout=2).launch()
    os.kill(int((run.folder / "pid").read_text()), signal.SIGKILL)
    until_over(process, "error")
    assert process.progress()[-1]["code"] == "cut_off"


def test_stop_before_a_run_begins(process):
    run = config(num_rollout=2).launch()
    (there,) = shown(process)
    process.runs.stop(there)
    until_over(process, "cancelled")
    end = time.monotonic() + 10
    while not run.done():
        assert time.monotonic() < end
        time.sleep(0.05)
    assert run.step == 0 and [e["event"] for e in process.progress()] == ["cancelled"]


def test_a_second_run_is_there_at_once_and_waits(here):
    client = here.client().create_lora_training_client(BASE, rank=4)
    client.result()
    config().launch()
    assert len(shown(here)) == 2 and here.runs.runs[client.result().model_id].ended is None
