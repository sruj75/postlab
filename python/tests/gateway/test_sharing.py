"""Answers shared by several Macs (SPEC-rl): how long it takes, against perfect sharing by speed.
The Macs are pretend ones, on a clock that jumps ahead, so nothing here depends on this computer."""

import asyncio

import pytest

from postlab import _types as types
from postlab.gateway import answers as sharing
from postlab.gateway.answers import Answers, Gone, Writer

from .test_answers import asked


class Jumping(asyncio.SelectorEventLoop):
    """Doesn't wait: when there's nothing to do, it's already the time of the next thing."""

    def __init__(self):
        super().__init__()
        self.ahead = 0.0
        select = self._selector.select

        def jump(timeout):
            events = select(0)
            if not events and timeout:
                self.ahead += timeout
            return events

        self._selector.select = jump

    def time(self):
        return self.ahead


class Mac:
    """``speed`` in tokens per second. ``brings``: seconds for the weights to get there."""

    def __init__(self, answers, speed, brings=0.0, helps=True, says=None):
        self.speed, self.brings, self.wrote, self.dropped = speed, brings, [], []
        self.gone, self.there, self.says_speed = False, set(), True
        said = brings if says is None else says
        self.writer = Writer(
            self.write, self.drop, lambda s: 0.0 if s in self.there else said, helps=helps
        )
        answers.join(self.writer)

    async def write(self, sampler, asks, name):
        if sampler not in self.there:
            await asyncio.sleep(self.brings)
            self.there.add(sampler)
        tokens = sum(a.num_samples * a.sampling_params.max_tokens for a in asks)
        left = tokens / self.speed
        while left > 0:
            if self.gone:
                raise Gone("It left.")
            await asyncio.sleep(min(left, 0.5))
            left -= 0.5
        self.wrote.append(tokens)
        return types.AnswersResponse(answers=[self.answer(a) for a in asks])

    async def drop(self, name):
        self.dropped.append(name)
        return self.speed if self.says_speed else None

    def answer(self, a):
        said = {"stop_reason": "length", "tokens": [1] * a.sampling_params.max_tokens}
        seed = a.sampling_params.seed
        return types.SampleResponse(
            sequences=[
                types.SampledSequence(sequence_id=f"{seed}/{n}", **said)
                for n in range(a.first, a.first + a.num_samples)
            ]
        )


def go(work, monkeypatch):
    loop = Jumping()
    monkeypatch.setattr(sharing, "now", loop.time)

    async def whole():
        answers = Answers()
        try:
            return await work(answers, loop.time)
        finally:
            answers.close()

    try:
        return loop.run_until_complete(whole())
    finally:
        loop.run_until_complete(loop.shutdown_asyncgens())
        loop.close()


async def ask_all(answers, sampler, questions=16, each=8, tokens=100):
    """As one step of RL asks. Every answer must come, and be the right one."""
    asks = (asked(each, seed=i, max_tokens=tokens) for i in range(questions))
    found = await asyncio.gather(*(answers.ask(sampler, a) for a in asks))
    for i, r in enumerate(found):
        assert [s.sequence_id for s in r.sequences] == [f"{i}/{n}" for n in range(each)]


@pytest.mark.parametrize(
    "speeds",
    [
        [300],
        [300, 300, 300],
        [340, 100, 900],
        [300] * 8,
        [340, 100, 900, 200, 450, 300, 60, 700],  # as mixed as friends' laptops
        [50, 900, 900, 900],  # the one that trains is the slowest
    ],
)
@pytest.mark.parametrize("each", [8, 32])
def test_every_mac_counts(speeds, each, monkeypatch):
    async def work(answers, now):
        macs = [Mac(answers, speed, helps=i > 0) for i, speed in enumerate(speeds)]
        await ask_all(answers, 0, each=each)  # the first time, nobody knows how fast they are
        took = []
        for step in range(1, 5):
            began = now()
            await ask_all(answers, step, each=each)
            took.append(now() - began)
        return took, macs

    took, _ = go(work, monkeypatch)
    perfect = 16 * each * 100 / sum(speeds)
    assert sum(took) / len(took) <= 1.3 * perfect + sharing.GATHER_S


def test_bringing_the_weights_counts(monkeypatch):
    """12 s of work for one. The near one saves time; for the far one, the weights take longer than
    the whole work."""

    async def work(answers, now):
        me, near = Mac(answers, 1000, helps=False), Mac(answers, 1000, 2)
        far = Mac(answers, 1000, 60)
        for w in (me, near, far):
            w.writer.speed = 1000.0
        began = now()
        await ask_all(answers, 1, tokens=94)
        return now() - began, near.wrote, far.wrote

    took, near, far = go(work, monkeypatch)
    assert took <= 1.3 * 7 and near and not far


def test_a_mac_that_leaves_costs_only_its_own_answers(monkeypatch):
    async def work(answers, now):
        macs = [Mac(answers, 300, helps=i > 0) for i in range(4)]
        await ask_all(answers, 0)
        began = now()
        step = asyncio.create_task(ask_all(answers, 1))
        await asyncio.sleep(3)
        macs[2].gone = True
        await step
        assert macs[2].writer not in answers.writers and len(answers.writers) == 3
        return now() - began

    # Alone it's 43 s, with four 11 s. The lost quarter is written again by three.
    assert go(work, monkeypatch) <= 1.3 * (11 + 11 / 3 + 1)


def test_one_that_joins_late_takes_part(monkeypatch):
    async def work(answers, now):
        Mac(answers, 100, helps=False)
        step = asyncio.create_task(ask_all(answers, 1, each=16))
        await asyncio.sleep(20)
        late = Mac(answers, 1000)
        await step
        return now(), late.wrote

    took, wrote = go(work, monkeypatch)
    assert wrote and took < 0.45 * 256  # 256 s alone


def test_nobody_waits_for_one_that_got_slow(monkeypatch):
    async def work(answers, now):
        macs = [Mac(answers, 300, helps=i > 0) for i in range(4)]
        await ask_all(answers, 0)
        macs[1].speed = 5  # somebody started a game there
        began = now()
        await ask_all(answers, 1)
        first = now() - began
        assert len(macs[1].dropped) >= 1  # it's told that they're not needed any more
        await ask_all(answers, 2)
        began = now()
        await ask_all(answers, 3)
        return first, now() - began

    first, later = go(work, monkeypatch)
    # Perfect is 11 s with four, and 14 s with the three that are left.
    assert first < 3 * 14 and later <= 1.3 * 14.3


def test_the_one_that_trains_may_be_the_one_that_hangs(monkeypatch):
    async def work(answers, now):
        me, _ = Mac(answers, 300, helps=False), Mac(answers, 300)
        await ask_all(answers, 0)
        me.speed, me.says_speed = 0.5, False
        began = now()
        await ask_all(answers, 1)
        return now() - began

    assert go(work, monkeypatch) < 120


def test_short_answers_dont_fool_it(monkeypatch):
    """Answers end by themselves, mostly far before they must."""

    async def work(answers, now):
        macs = [Mac(answers, s, helps=i > 0) for i, s in enumerate([300, 100, 600])]
        for mac in macs:
            answer = mac.answer
            mac.speed *= 10  # a tenth of the tokens: a tenth of the time
            mac.answer = lambda a, answer=answer: shorter(answer(a))
        for step in range(3):
            began = now()
            await ask_all(answers, step, each=32, tokens=1000)
        return now() - began

    def shorter(r):
        cut = [s.model_copy(update={"tokens": s.tokens[:100]}) for s in r.sequences]
        return r.model_copy(update={"sequences": cut})

    assert go(work, monkeypatch) <= 1.3 * 16 * 32 * 100 / 1000 + sharing.GATHER_S


def test_how_long_the_rest_takes(monkeypatch):
    async def work(answers, now):
        assert answers.left_s() == 0
        Mac(answers, 100, helps=False)
        step = asyncio.create_task(ask_all(answers, 1))
        await asyncio.sleep(20)
        early = answers.left_s()  # its first group isn't even done
        await asyncio.sleep(60)
        late = answers.left_s()
        await step
        return early, late, answers.left_s()

    early, late, after = go(work, monkeypatch)
    assert early > 15 and 20 < late < 90 and after == 0
