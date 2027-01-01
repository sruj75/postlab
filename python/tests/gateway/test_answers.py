"""Who writes which answers (SPEC-network), with pretend Macs, and what the SDK gets back."""

import asyncio
import math

import numpy as np
import pytest
import tinker

from postlab import _types as types
from postlab._client import APIError
from postlab._refused import Refused
from postlab.network.answers import Answers, Asked, Writer

from .test_saving import PROMPT, trainer


def asked(n=1, prompt=(1, 2), **params):
    return types.Ask(
        prompt=list(prompt), num_samples=n, sampling_params=types.SamplingParams(**params)
    )


class Mac:
    """Writes the seed and number of each answer, as many tokens as it may."""

    def __init__(self, answers, seconds=0.0):
        self.groups, self.seconds, self.wrong, self.took = [], seconds, None, None
        self.writer = Writer(self.write, self.drop)
        answers.join(self.writer)

    async def drop(self, name):
        pass

    async def write(self, sampler, asks, name):
        self.groups.append((sampler, asks))
        await asyncio.sleep(self.seconds)
        if self.wrong is not None and (e := self.wrong(asks)):
            raise e
        return types.AnswersResponse(answers=[self.answer(a) for a in asks], seconds=self.took)

    def answer(self, a):
        tokens = [a.prompt[0]] * (a.sampling_params.max_tokens or 1)
        logprobs = [None, -1.0] if a.prompt_logprobs else None
        return types.SampleResponse(
            sequences=[
                types.SampledSequence(
                    stop_reason="length", sequence_id=f"{a.sampling_params.seed}/{n}", tokens=tokens
                )
                for n in range(a.first, a.first + a.num_samples)
            ],
            prompt_logprobs=logprobs,
        )

    @property
    def sizes(self):
        return [sum(a.num_samples for a in asks) for _, asks in self.groups]


def run(work):
    async def go():
        answers = Answers()
        try:
            async with asyncio.timeout(10):
                return await work(answers)
        finally:
            answers.close()

    return asyncio.run(go())


def ids(response):
    return [s.sequence_id for s in response.sequences]


def test_what_is_asked_together_is_written_together():
    async def work(answers):
        mac = Mac(answers)
        found = await asyncio.gather(
            *(answers.ask("w", asked(8, (i + 1, 0), seed=i, max_tokens=4)) for i in range(16))
        )
        assert mac.sizes == [64, 64]
        for i, r in enumerate(found):
            assert ids(r) == [f"{i}/{n}" for n in range(8)]
            assert {t for s in r.sequences for t in s.tokens} == {i + 1}

    run(work)


def test_more_than_fit_are_split_and_put_together_again():
    async def work(answers):
        mac = Mac(answers)
        whole = types.Ask(
            prompt=[1, 2],
            num_samples=150,
            sampling_params=types.SamplingParams(seed=5, max_tokens=4),
            prompt_logprobs=True,
        )
        r = await answers.ask("w", whole)
        assert mac.sizes == [64, 64, 22]
        assert ids(r) == [f"5/{n}" for n in range(150)]
        assert r.prompt_logprobs == [None, -1.0]
        # The prompt itself was looked at once.
        assert [a.prompt_logprobs for _, asks in mac.groups for a in asks] == [True, False, False]

    run(work)


def test_long_answers_go_in_groups_that_do_not_take_forever():
    async def work(answers):
        mac = Mac(answers)
        await answers.ask("w", asked(20, seed=1, max_tokens=1024))
        assert mac.sizes == [8, 8, 4] or mac.sizes[0] == 8  # 8,192 tokens, its speed unknown
        mac.writer.speed, mac.groups = 100.0, []
        mac.seconds = 1.0
        await answers.ask("w", asked(20, seed=1, max_tokens=1000))
        assert mac.sizes[0] == 9  # 90 s at 100 tokens a second
        mac.writer.speed, mac.groups, mac.seconds = 1.0, [], 0.0
        await answers.ask("w", asked(2, seed=1, max_tokens=1000))
        assert mac.sizes[0] == 1  # never none

    run(work)


def test_different_weights_never_go_together():
    async def work(answers):
        mac = Mac(answers)
        await asyncio.gather(*(answers.ask(w, asked(2)) for w in "abab"))
        assert [(w, len(asks)) for w, asks in mac.groups] == [("a", 2), ("b", 2)]

    run(work)


def test_without_a_seed_each_call_gets_its_own():
    async def work(answers):
        Mac(answers)
        a, b = await asyncio.gather(*(answers.ask("w", asked(3)) for _ in range(2)))
        assert len({*ids(a), *ids(b)}) == 6

    run(work)


def test_one_bad_question_fails_alone():
    async def work(answers):
        mac = Mac(answers)

        def wrong(asks):
            if any(a.prompt[0] == 666 for a in asks):
                return APIError(422, "invalid_request", "an unknown token")

        mac.wrong = wrong
        prompts = [1, 2, 666, 3]
        found = await asyncio.gather(
            *(answers.ask("w", asked(2, (p,), seed=p)) for p in prompts), return_exceptions=True
        )
        assert "unknown token" in str(found[2])
        assert [ids(r)[0] for i, r in enumerate(found) if i != 2] == ["1/0", "2/0", "3/0"]

    run(work)


def test_what_is_too_much_together_goes_one_by_one():
    async def work(answers):
        mac = Mac(answers)
        full = APIError(500, "gpu_failed", "its memory was full")
        mac.wrong = lambda asks: full if len(asks) > 1 else None
        found = await asyncio.gather(*(answers.ask("w", asked(2, (p,), seed=p)) for p in (1, 2, 3)))
        assert [ids(r)[0] for r in found] == ["1/0", "2/0", "3/0"]
        mac.wrong = lambda _: full
        with pytest.raises(APIError, match="full"):
            await answers.ask("w", asked(1, (4,), seed=4))

    run(work)


def test_a_failure_reaches_everybody_in_the_group_and_nobody_after():
    async def work(answers):
        mac = Mac(answers)
        mac.wrong = lambda _: Refused("The run has ended.")
        found = await asyncio.gather(
            *(answers.ask("w", asked()) for _ in range(3)), return_exceptions=True
        )
        assert [str(e) for e in found] == ["The run has ended."] * 3
        mac.wrong = None
        assert len((await answers.ask("w", asked())).sequences) == 1

    run(work)


def test_a_question_nobody_waits_for_is_not_written():
    async def work(answers):
        mac = Mac(answers, seconds=0.2)
        first = asyncio.create_task(answers.ask("a", asked(1, max_tokens=1)))
        await asyncio.sleep(0.1)
        dropped = asyncio.create_task(answers.ask("b", asked(5, max_tokens=1)))
        kept = asyncio.create_task(answers.ask("c", asked(2, max_tokens=1)))
        await asyncio.sleep(0.05)
        dropped.cancel()
        await asyncio.gather(first, kept)
        assert [w for w, _ in mac.groups] == ["a", "c"]

    run(work)


def test_what_a_mac_that_leaves_had_goes_to_another():
    async def work(answers):
        gone = Mac(answers, seconds=30)
        waiting = asyncio.create_task(answers.ask("w", asked(4, seed=9)))
        await asyncio.sleep(0.1)
        assert gone.sizes == [4]
        Mac(answers)
        answers.leave(gone.writer)
        assert ids(await waiting) == [f"9/{n}" for n in range(4)]

    run(work)


# With the real SDK, gateway and engine


@pytest.mark.parametrize("own_speed", [1000.0, 1.0])
def test_a_mac_whose_weights_are_called_off_keeps_nobody_waiting(monkeypatch, own_speed):
    """It looks fast and idle, so the others would leave everything to it."""
    monkeypatch.setattr("postlab.network.answers.NOT_NOW_S", 0.01)

    async def work(answers):
        own, other = Mac(answers), Mac(answers)
        own.writer.speed, other.writer.speed = own_speed, 1e6

        async def write(sampler, asks, name):
            weights = asyncio.create_task(asyncio.sleep(10))
            weights.cancel()
            await asyncio.shield(weights)

        other.writer.write = write
        assert len(ids(await answers.ask("w", asked(8, seed=1, max_tokens=4)))) == 8

    run(work)


def test_after_a_mistake_or_a_wrong_reply_the_next_question_is_answered():
    async def work(answers):
        mac = Mac(answers)
        write = mac.writer.write

        async def mistake(*_):
            raise KeyError("x")

        async def too_few(*_):
            return types.AnswersResponse(answers=[])

        for wrong, error in ((mistake, KeyError), (too_few, ValueError)):
            mac.writer.write = wrong
            with pytest.raises(error):
                await answers.ask("w", asked(2, seed=1))
        mac.writer.write = write
        assert ids(await answers.ask("w", asked(2, seed=1))) == ["1/0", "1/1"]

    run(work)


def test_the_sdk_gets_every_probability_it_can_ask_for(gateway):
    sampler = trainer(gateway).save_weights_and_get_sampling_client()
    tokens = PROMPT.to_ints()
    n = len(tokens)
    targets = np.array([[7, -1]] * (n - 1))
    out = sampler.sample(
        PROMPT,
        3,
        tinker.SamplingParams(max_tokens=4, seed=1),
        include_prompt_logprobs=True,
        topk_prompt_logprobs=5,
        topk_sample_logprobs=2,
        target_prompt_logprobs=tinker.TensorData.from_numpy(targets),
        prompt_alt_tokens_k=3,
    ).result()
    assert len(out.sequences) == 3
    for s in out.sequences:
        assert len(s.topk_logprobs) == 4
        for row, token, logprob in zip(s.topk_logprobs, s.tokens, s.logprobs, strict=True):
            assert len(row) == 2 and row[0][1] >= row[1][1]
            assert logprob <= row[0][1] + 1e-6
            assert dict(row).get(token, logprob) == pytest.approx(logprob, abs=1e-5)
    assert out.topk_prompt_logprobs[0] is None
    for row, token, logprob in zip(
        out.topk_prompt_logprobs[1:], tokens[1:], out.prompt_logprobs[1:], strict=True
    ):
        assert len(row) == 5
        assert dict(row).get(token, logprob) == pytest.approx(logprob, abs=1e-5)
    found = out.target_prompt_logprobs.to_numpy()
    assert found.shape == (n - 1, 2) and (found[:, 0] < 0).all() and np.isnan(found[:, 1]).all()
    assert out.prompt_alt_tokens.tokens.to_numpy().shape == (n - 1, 3)
    assert (out.prompt_alt_tokens.logprobs.to_numpy() <= 0).all()

    last = sampler.compute_logprobs(PROMPT, prompt_logprobs_last_n=1).result()
    assert last[-1] == pytest.approx(out.prompt_logprobs[-1], abs=1e-5)
    assert all(x is None or math.isnan(x) for x in last[:-1])


def test_the_same_seed_gives_the_same_answers_however_many_are_asked(gateway):
    sampler = trainer(gateway).save_weights_and_get_sampling_client()
    params = tinker.SamplingParams(max_tokens=6, seed=3)
    many = sampler.sample(PROMPT, 100, params).result().sequences
    few = sampler.sample(PROMPT, 3, params).result().sequences
    assert [s.tokens for s in few] == [s.tokens for s in many[:3]]
    assert len({tuple(s.tokens) for s in many}) > 50


def test_a_mac_that_gets_the_weights_too_late_writes_nothing():
    """If it was a little too late, its share was a few less than none: all but those few."""

    async def work(answers):
        here, far = Mac(answers).writer, Mac(answers).writer
        here.speed = far.speed = 100.0
        done = asyncio.get_running_loop().create_future()
        takes = []
        for seconds in (3.0, 6.7, 60.0):  # the other one needs 6.4 for all of it
            far.bring_s = lambda _, seconds=seconds: seconds
            all_of_it = Asked("weights", asked(64, max_tokens=10), list(range(64)), done)
            answers.waiting = [all_of_it]
            takes.append(sum(count for _, _, count in answers._take(far)))
        answers.waiting = []
        return takes

    assert run(work) == [17, 0, 0]


def test_a_slow_way_to_a_mac_does_not_make_it_a_slow_writer():
    """The Mac that trains sends the new weights too, so its few answers were stuck behind them."""

    async def work(answers):
        here = Mac(answers, seconds=0.2)
        here.took = 0.01
        await answers.ask("weights", asked(10, max_tokens=10))
        return here.writer.speed

    assert run(work) == pytest.approx(10_000)
