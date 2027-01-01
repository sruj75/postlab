"""Other Macs write answers for a run (SPEC-rl): the SDK, a gateway and several real engines."""

import threading
import time

import pytest
import tinker

from postlab.engine import sampling

from .conftest import BASE, Macs, until
from .test_saving import PROMPT, train, trainer


class Many(Macs):
    """``helper`` picks as Network does."""

    def __init__(self, folder, count):
        super().__init__(folder, count)
        self.network.helper, self.network.gets_help = self.helper, True
        self.may_help = set(range(count))

    def helper(self, need, part):
        for i in sorted(self.online & self.may_help):
            engine = self.engines[i].engine
            if f"mac-{i}" not in need.not_on and not engine.loading and engine.session is None:
                return self.place(i)
        return None

    def helping(self):
        sessions = [(i, e.engine.session) for i, e in enumerate(self.engines)]
        return [i for i, s in sessions if s is not None and s.request.helping]

    def wrote(self):
        return [app.wrote for app in self.apps]


@pytest.fixture
def slow(monkeypatch):
    """Writing takes long enough for help. Each engine counts what it writes."""
    monkeypatch.setattr("postlab.network.helping.LOOK_EVERY_S", 0.05)
    monkeypatch.setattr("postlab.network.helping.HELP_FROM_S", 0.2)
    monkeypatch.setattr("postlab.network.helping.NO_HELP_FOR_S", 0.5)
    pick = sampling.Choice.pick

    def slowly(self, logprobs, numbers):
        time.sleep(0.002 * len(logprobs))  # so more at once isn't faster: only more Macs are
        return pick(self, logprobs, numbers)

    monkeypatch.setattr(sampling.Choice, "pick", slowly)


@pytest.fixture
def many(tmp_path, quickly, slow):
    made = []

    def make(count):
        made.append(Many(tmp_path, count))
        return made[-1]

    yield make
    for one in made:
        one.close()


def ask(sampler, questions=8, each=8, tokens=16):
    params = [tinker.SamplingParams(max_tokens=tokens, seed=i, stop=[]) for i in range(questions)]
    futures = [sampler.sample(PROMPT, each, p) for p in params]
    return [[s.tokens for s in f.result().sequences] for f in futures]


def steps(macs):
    client, found = trainer(macs), []
    for _ in range(2):
        found.append(ask(client.save_weights_and_get_sampling_client(), tokens=10))
        train(client, 1)
    return found


@pytest.mark.parametrize("count", [3, 8])
def test_the_same_answers_from_several_macs_as_from_one(many, gateway, count):
    alone = steps(gateway)
    assert alone[0] != alone[1]  # it learned something, so new weights were used
    macs = many(count)
    assert steps(macs) == alone
    assert sum(n > 0 for n in macs.wrote()) >= 3


def test_the_page_says_who_wrote_what(many):
    macs = many(3)
    client = trainer(macs)
    ask(client.save_weights_and_get_sampling_client())
    until(lambda: len(macs.helping()) == 2)
    train(client, 1)
    ask(client.save_weights_and_get_sampling_client())
    train(client, 1)
    until(lambda: len(macs.progress("wrote")) == 2)
    wrote = macs.progress("wrote")[-1]
    names = {m["name"]: m for m in wrote["macs"]}
    assert len(names) == 3 and wrote["answers"] == 64
    assert sum(m["answers"] for m in names.values()) == 64
    assert sum("weights_s" in m for m in names.values()) == 2  # the trainer has them already


def test_a_run_gets_the_mac_that_helps(many):
    macs = many(2)
    sampler = trainer(macs).save_weights_and_get_sampling_client()
    whole = ask(sampler)
    until(lambda: macs.helping() == [1])
    asking = []
    writing = threading.Thread(target=lambda: asking.append(ask(sampler)))
    writing.start()
    until(lambda: macs.runs.active.computer.helpers["mac-1"].writer.group)
    other = trainer(macs)
    train(other, 1)  # it has the Mac now
    assert macs.helping() == []
    writing.join(20)
    assert asking == [whole]


def test_helpers_come_and_go_in_the_middle(many):
    macs = many(4)
    macs.may_help = {1, 2}
    sampler = trainer(macs).save_weights_and_get_sampling_client()
    whole = ask(sampler, questions=16)
    until(lambda: len(macs.helping()) == 2)
    asking = []
    writing = threading.Thread(target=lambda: asking.append(ask(sampler, questions=16)))
    writing.start()
    until(lambda: macs.runs.active.computer.helpers["mac-1"].writer.group)
    macs.leave(1)  # its lid is closed
    macs.may_help = {2, 3}
    writing.join(30)
    assert asking == [whole]
    assert macs.wrote()[3] > 0 or 3 in macs.helping()


def test_when_the_run_moves_its_helpers_stay(many):
    macs = many(3)
    macs.may_help = {1}
    client = trainer(macs)
    train(client, 1)
    sampler = client.save_weights_and_get_sampling_client()
    whole = ask(sampler)
    until(lambda: macs.helping() == [1])
    ask(sampler)
    macs.leave(0)
    assert ask(sampler) == whole
    train(client, 1)
    assert macs.busy() == [0, 1, 2] and macs.helping() == [1]


def test_when_the_run_is_over_every_mac_is_free(many):
    macs = many(3)
    sampler = trainer(macs).save_weights_and_get_sampling_client()
    ask(sampler)
    until(lambda: len(macs.helping()) == 2)
    macs.stop_run()
    until(lambda: macs.busy() == [])


def test_a_short_writing_gets_no_help(many, monkeypatch):
    monkeypatch.setattr("postlab.network.helping.HELP_FROM_S", 60)
    macs = many(2)
    ask(trainer(macs).save_weights_and_get_sampling_client())
    time.sleep(0.3)
    assert macs.helping() == []


def test_one_that_is_of_no_use_is_let_go(many, monkeypatch):
    macs = many(2)
    ask(trainer(macs).save_weights_and_get_sampling_client())
    until(lambda: macs.helping() == [1])
    monkeypatch.setattr("postlab.network.helping.NOT_WANTED_S", 0.1)
    until(lambda: macs.helping() == [])


def test_the_model_as_it_was_needs_no_weights(many):
    macs = many(2)
    client = macs.client()
    client.create_lora_training_client(base_model=BASE, rank=4, seed=1).result()
    base = client.create_sampling_client(base_model=BASE)
    whole = ask(base)
    until(lambda: macs.helping() == [1])
    assert ask(base) == whole and macs.wrote()[1] > 0
