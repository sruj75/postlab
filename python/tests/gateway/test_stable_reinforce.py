"""Training on answers with the cookbook's default loss (SPEC-rl): what was recorded while they were
written is found again by their ``sequence_id``. And sampling while the weights change."""

import numpy as np
import pytest
import tinker

from postlab import _types as types
from postlab.engine import sampling

from ..engine.test_losses import new_session
from .conftest import until
from .test_saving import ADAM, PROMPT, train, trainer

N = PROMPT.length
Prompt, Written = tinker.PromptProvenanceSpan, tinker.SampledProvenanceSpan


def written(sampler, n=4, tokens=6, seed=1):
    params = tinker.SamplingParams(max_tokens=tokens, seed=seed)
    return sampler.sample(PROMPT, n, params).result().sequences


def example(answer, advantage=1.0, **changes):
    """As the cookbook's rl_loop.py makes it: 0 as the target where nothing was written."""
    n, m, name = N, len(answer.tokens), changes.get("name", answer.sequence_id)
    tokens = changes.get("tokens", answer.tokens)
    d = tinker.Datum(
        model_input=PROMPT.append(tinker.EncodedTextChunk(tokens=tokens[:-1])),
        loss_fn_inputs={
            "target_tokens": np.array([0] * (n - 1) + tokens),
            "logprobs": np.array([0.0] * (n - 1) + answer.logprobs, np.float32),
            "advantages": np.array(
                [changes.get("before", 0.0)] * (n - 1) + [advantage] * m, np.float32
            ),
        },
    )
    if changes.get("bare"):
        return d
    return d.with_provenance(
        model_input=[
            Prompt(sequence_id=name, length=n),
            Written(sequence_id=name, length=m - 1),
        ],
        loss_fn_inputs=[
            Prompt(sequence_id=name, offset=1, length=n - 1),
            Written(sequence_id=name, offset=changes.get("offset", 0), length=m),
        ],
    )


@pytest.fixture
def tc(gateway):
    return trainer(gateway)


@pytest.fixture
def answers(tc):
    return written(tc.save_weights_and_get_sampling_client(record_stability_info=True).result())


def test_it_trains_with_the_engines_numbers(tc, answers):
    """The same as an engine that has the recording itself."""
    direct = new_session(lora_alpha=32)
    ask = types.Ask(
        prompt=PROMPT.to_ints(),
        num_samples=4,
        sampling_params=types.SamplingParams(max_tokens=6, seed=1),
        record=True,
    )
    (there,) = sampling.answer(direct.model, None, [ask])
    assert [a.tokens for a in answers] == [s.tokens for s in there.sequences]
    advantages = [1.0, -0.5, -0.5, 0.25]
    data = []
    for s, a in zip(there.sequences, advantages, strict=True):
        tokens = PROMPT.to_ints() + s.tokens
        data.append(
            types.Datum(
                model_input=types.ModelInput.from_ints(tokens[:-1]),
                loss_fn_inputs={
                    "target_tokens": [0] * (N - 1) + s.tokens,
                    "logprobs": [0.0] * (N - 1) + s.logprobs,
                    "advantages": [0.0] * (N - 1) + [a] * 6,
                },
                recorded=types.Recorded(
                    rows=6, packed=s.recorded.packed, places=list(range(N - 1, N + 5))
                ),
            )
        )
    batch = [example(s, a) for s, a in zip(answers, advantages, strict=True)]
    for step in range(3):
        ours = direct.forward_backward(data, "stable_reinforce", {"kl_coeff": 0.05})
        out = tc.forward_backward(batch, "stable_reinforce", {"kl_coeff": 0.05}).result()
        assert out.metrics == pytest.approx(ours.metrics, rel=1e-3, abs=1e-5), step
        direct.optim_step(types.AdamParams(learning_rate=ADAM.learning_rate))
        tc.optim_step(ADAM).result()


def test_an_answer_that_goes_on_after_another_one(tc, gateway):
    """Two turns in one example: the second prompt has the first answer in it."""
    sampler = tc.save_weights_and_get_sampling_client(record_stability_info=True).result()
    one = written(sampler, 1)[0]
    second = PROMPT.append(tinker.EncodedTextChunk(tokens=[*one.tokens, 9, 10]))
    params = tinker.SamplingParams(max_tokens=4, seed=2)
    two = sampler.sample(second, 1, params).result().sequences[0]
    whole = [*second.to_ints(), *two.tokens]
    logprobs = [0.0] * (N - 1) + one.logprobs + [0.0, 0.0] + two.logprobs
    advantages = [0.0] * (N - 1) + [1.0] * 6 + [0.0, 0.0] + [1.0] * 4
    a, b = one.sequence_id, two.sequence_id
    d = tinker.Datum(
        model_input=tinker.ModelInput.from_ints(whole[:-1]),
        loss_fn_inputs={
            "target_tokens": np.array(whole[1:]),
            "logprobs": np.array(logprobs, np.float32),
            "advantages": np.array(advantages, np.float32),
        },
    ).with_provenance(
        model_input=[
            Prompt(sequence_id=a, length=N),
            Written(sequence_id=a, length=6),
            Prompt(sequence_id=b, offset=N + 6, length=2),
            Written(sequence_id=b, length=3),
        ],
        loss_fn_inputs=[
            Prompt(sequence_id=a, offset=1, length=N - 1),
            Written(sequence_id=a, length=6),
            Prompt(sequence_id=b, offset=N + 6, length=2),
            Written(sequence_id=b, length=4),
        ],
    )
    assert "loss:sum" in tc.forward_backward([d], "stable_reinforce").result().metrics


@pytest.mark.parametrize(
    ("changes", "why"),
    [
        ({"bare": True}, "doesn't say which answers"),
        ({"name": "postlab-0:sample:0:0:0"}, "nothing is recorded for"),
        ({"name": "nonsense"}, "nothing is recorded for"),
        ({"tokens": [1, 2, 3, 4, 5, 6]}, "doesn't have the tokens of"),
        ({"offset": 2}, "ends after the answer"),
        ({"before": 0.5}, "no answer wrote"),
    ],
)
def test_the_wrong_answer_is_refused(tc, answers, changes, why):
    with pytest.raises(tinker.TinkerError, match=why):
        tc.forward_backward([example(answers[0], **changes)], "stable_reinforce").result()
    # And the run goes on.
    tc.forward_backward([example(answers[0])], "stable_reinforce").result()


def test_an_answer_number_that_isnt_there(tc, answers):
    name = answers[0].sequence_id[:-1] + "4"
    with pytest.raises(tinker.TinkerError, match="there's no answer"):
        tc.forward_backward([example(answers[0], name=name)], "stable_reinforce").result()


def test_only_what_was_asked_for_is_recorded_and_only_for_its_script(tc, gateway):
    plain = written(tc.save_weights_and_get_sampling_client().result())
    with pytest.raises(tinker.TinkerError, match="record_stability_info=True"):
        tc.forward_backward([example(plain[0])], "stable_reinforce").result()
    recorded = written(tc.save_weights_and_get_sampling_client(record_stability_info=True).result())
    gateway.runs.recordings._kept[recorded[0].sequence_id[:-2]].script = "somebody else's"
    with pytest.raises(tinker.TinkerError, match="nothing is recorded"):
        tc.forward_backward([example(recorded[0])], "stable_reinforce").result()


def test_a_recording_is_kept_for_a_day_after_its_last_use(tc, gateway, monkeypatch):
    sampler = tc.save_weights_and_get_sampling_client(record_stability_info=True).result()
    old, used = written(sampler), written(sampler, seed=2)
    kept = gateway.runs.recordings._kept
    for one in kept.values():
        one.used -= 25 * 3600
    tc.forward_backward([example(used[0])], "stable_reinforce").result()  # that renews it
    written(sampler, seed=3)
    assert len(kept) == 2
    with pytest.raises(tinker.TinkerError, match="nothing is recorded"):
        tc.forward_backward([example(old[0])], "stable_reinforce").result()
    monkeypatch.setattr("postlab.gateway.recordings.MOST_BYTES", 1)  # a full disk
    new = written(sampler, seed=4)
    assert len(kept) == 1
    tc.forward_backward([example(new[0])], "stable_reinforce").result()


def test_when_the_run_is_over_nothing_is_left(tc, answers, gateway):
    folder = gateway.runs.recordings.folder
    assert len(list(folder.iterdir())) == 1
    gateway.stop_run()
    until(lambda: not list(folder.iterdir()))


# Sampling while the weights change


def test_an_inflight_client_always_has_the_newest_weights(tc):
    kind = {"kind": "inflight"}
    first = tc.save_weights_and_get_sampling_client(**kind).result()
    fixed = tc.save_weights_and_get_sampling_client().result()
    before = [s.logprobs for s in written(first)]
    for _ in range(10):  # more than are kept
        train(tc, 1)
        last = tc.save_weights_and_get_sampling_client(**kind).result()
    after = [s.logprobs for s in written(first)]
    assert after == [s.logprobs for s in written(last)] != before
    with pytest.raises(tinker.TinkerError, match="too old"):
        written(fixed)


def test_it_doesnt_follow_other_saves(tc):
    first = tc.save_weights_and_get_sampling_client(kind="inflight").result()
    before = [s.logprobs for s in written(first)]
    train(tc, 1)
    for _ in range(9):  # more than are kept
        tc.save_weights_and_get_sampling_client().result()
    assert [s.logprobs for s in written(first)] == before
