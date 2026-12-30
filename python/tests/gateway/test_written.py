"""What a run's page shows of the answers a script has written (SPEC-rl: What you see)."""

import json
import time

import numpy as np
import pytest
import tinker
from tokenizers import AddedToken, Tokenizer, decoders, models, pre_tokenizers

from postlab.gateway import shown
from postlab.gateway.journal import Clock

from .conftest import until
from .test_saving import ADAM, PROMPT, train, trainer
from .test_stable_reinforce import example, written


def learn(tc, data, loss="importance_sampling"):
    learned = tc.forward_backward(data, loss)
    tc.optim_step(ADAM).result()
    learned.result()


def sampler_of(tc, **kw):
    return tc.save_weights_and_get_sampling_client(**kw).result()


# How much, and by whom


def test_each_step_says_what_was_written_for_it(gateway):
    tc = trainer(gateway)
    answers = written(sampler_of(tc), n=4, tokens=6)
    written(sampler_of(tc), n=3, tokens=2)
    learn(tc, [example(a, bare=True) for a in answers])
    train(tc, 1)  # nothing was written for this one
    (one,) = gateway.progress("wrote")
    ended = sum(a.stop_reason == "stop" for a in answers)
    assert one["step"] == 1 and one["answers"] == 7
    assert one["tokens"] == sum(len(a.tokens) for a in answers) + 6 and one["ended"] >= ended
    (mac,) = one["macs"]
    assert mac["name"] == "Asha's MacBook" and mac["answers"] == 7
    assert mac["tokens"] == one["tokens"] and mac["seconds"] > 0


def test_it_shows_while_they_are_still_being_written(gateway):
    tc = trainer(gateway)
    written(sampler_of(tc), n=2)
    seen = [e["progress"] for e in gateway.events if e["event"] == "progress"]
    (now,) = [e for e in seen if e["event"] == "wrote"]
    assert now["step"] == 1 and now["answers"] == 2
    assert gateway.progress("wrote") == []  # the file has each step once


def test_answers_that_no_step_followed_are_counted_at_the_end(gateway):
    tc = trainer(gateway)
    train(tc, 1)
    written(sampler_of(tc), n=2)
    gateway.stop_run()
    until(lambda: gateway.progress("cancelled"))
    (one,) = gateway.progress("wrote")
    assert (one["step"], one["answers"]) == (2, 2)


def test_the_time_for_writing_is_a_part_of_its_own(gateway):
    tc = trainer(gateway)
    train(tc, 1)
    sampler = sampler_of(tc)
    began = time.monotonic()
    answers = written(sampler, n=4, tokens=6)
    wrote = time.monotonic() - began
    learn(tc, [example(a, bare=True) for a in answers])
    before, step = gateway.progress("step")
    assert "writing_s" not in before
    assert 0 < step["writing_s"] <= wrote
    parts = sum(step[k] for k in ("writing_s", "mac_s", "sending_s", "script_s"))
    assert parts == pytest.approx(step["elapsed_s"] - before["elapsed_s"], abs=0.05)


def test_the_parts_when_calls_overlap(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(time, "monotonic", lambda: now[0])

    def at(t, what, *a):
        now[0] = t
        return what(*a)

    clock = Clock()
    at(0, clock.start, 100.0)
    at(1, clock.asked, True)  # the script: 1
    at(2, clock.asked, True)
    at(5, clock.answered, True)
    clock.wrote(4.0)  # what the Mac computed for it isn't training
    at(6, clock.asked)  # writing: 5
    at(8, clock.answered, True)
    at(10, clock.answered)  # training and sending: 4
    parts = at(12, clock.step, 107.0)  # the script: 2
    assert parts == {"writing_s": 5, "mac_s": 3, "sending_s": 1, "script_s": 3}
    assert at(13, clock.step, 107.0) == {"mac_s": 0, "sending_s": 0, "script_s": 1}


# The answers themselves

QWEN = ["<|im_start|>", "<|im_end|>"]
LLAMA = ["<|start_header_id|>", "<|end_header_id|>", "<|eot_id|>"]


def tokenizer(special, *texts):
    """One token for each letter."""
    letters = sorted({c for t in texts for c in t})
    made = Tokenizer(models.WordLevel({c: i for i, c in enumerate(letters)}, unk_token=letters[0]))
    made.pre_tokenizer = pre_tokenizers.Split("", "isolated")
    made.add_special_tokens([AddedToken(s, special=True) for s in special])
    made.decoder = decoders.Fuse()
    return made


@pytest.mark.parametrize(
    ("special", "chat"),
    [
        (
            QWEN,
            "<|im_start|>system\nBe kind.<|im_end|>\n"
            "<|im_start|>user\nHow many?\nTell me.<|im_end|>\n"
            "<|im_start|>assistant\n<think>\n\n</think>\n\n",
        ),
        (
            LLAMA,
            "<|start_header_id|>user<|end_header_id|>\n\nAn example<|eot_id|>"
            "<|start_header_id|>assistant<|end_header_id|>\n\nYes<|eot_id|>"
            "<|start_header_id|>user<|end_header_id|>\n\nHow many?\nTell me.<|eot_id|>"
            "<|start_header_id|>assistant<|end_header_id|>\n\n",
        ),
        ([], "How many?\nTell me."),
    ],
)
def test_the_question_is_what_the_user_asked_last(special, chat):
    words = shown.Words(tokenizer(special, chat))
    ids = words.tokenizer.encode(chat, add_special_tokens=False).ids
    assert words.question(ids) == "How many?\nTell me."


class Letters:
    """Any token as a letter."""

    def question(self, tokens):
        return "Q" + ",".join(map(str, tokens))

    def answer(self, tokens):
        return ",".join(map(str, tokens))


@pytest.fixture
def words(monkeypatch):
    asked = []
    monkeypatch.setattr(shown, "words_of", lambda model: asked.append(model) or Letters())
    return asked


def seen(gateway):
    file = max(gateway.jobs.glob("*/job.json"), key=lambda f: f.stat().st_mtime_ns).parent
    file = file / "answers.jsonl"
    return [json.loads(x) for x in file.read_text().splitlines()] if file.exists() else []


def test_the_answers_and_how_strongly_each_was_rewarded(gateway, words):
    tc = trainer(gateway)
    a, b, c = written(sampler_of(tc), n=3)
    learn(tc, [example(a, 0.75, bare=True), example(b, -0.25, bare=True), example(c, 0, bare=True)])
    until(lambda: seen(gateway))
    (one,) = seen(gateway)
    assert one["step"] == 1 and one["left_out"] == 0
    (question,) = one["questions"]
    assert question["question"] == "Q" + ",".join(map(str, PROMPT.to_ints()))
    texts = [",".join(map(str, x.tokens)) for x in (a, b, c)]
    assert [x["text"] for x in question["answers"]] == texts
    assert [x["strength"] for x in question["answers"]] == [0.75, -0.25, 0]
    about = json.loads(next(gateway.jobs.glob("*/job.json")).read_text())
    assert about["loss"] == "importance_sampling"


def test_ordinary_training_and_checks_write_nothing_down(gateway, words):
    tc = trainer(gateway)
    answers = written(sampler_of(tc), n=2)
    tc.forward([example(a, bare=True) for a in answers], "importance_sampling").result()
    train(tc, 1)
    assert seen(gateway) == [] and words == []


def test_only_some_of_many_and_only_the_newest_steps(gateway, words, monkeypatch):
    monkeypatch.setattr(shown, "QUESTIONS", 1)
    monkeypatch.setattr(shown, "ANSWERS", 2)
    monkeypatch.setattr(shown, "STEPS", 2)
    tc = trainer(gateway)
    answers = written(sampler_of(tc), n=3)
    for step in range(1, 6):
        learn(tc, [example(a, bare=True) for a in answers])
        until(lambda step=step: seen(gateway)[-1:] and seen(gateway)[-1]["step"] == step)
    assert [one["step"] for one in seen(gateway)][-2:] == [4, 5] and len(seen(gateway)) <= 4
    assert len(seen(gateway)[-1]["questions"][0]["answers"]) == 2
    assert seen(gateway)[-1]["left_out"] == 1


def test_a_batch_sent_in_parts_is_one_step(gateway, words, monkeypatch):
    monkeypatch.setattr(shown, "ANSWERS", 3)
    tc = trainer(gateway)
    data = [example(a, bare=True) for a in written(sampler_of(tc), n=4)]
    first = tc.forward_backward(data[:2], "ppo")
    learn(tc, data[2:], "ppo")
    first.result()
    until(lambda: len(seen(gateway)) == 2)
    assert [len(p["questions"][0]["answers"]) for p in seen(gateway)] == [2, 1]
    assert [(p["step"], p["left_out"]) for p in seen(gateway)] == [(1, 0), (1, 1)]


def test_without_the_models_words_training_goes_on(gateway, monkeypatch, capsys):
    def offline(_):
        raise OSError("no internet")

    monkeypatch.setattr(shown, "words_of", offline)
    tc = trainer(gateway)
    data = [example(a, bare=True) for a in written(sampler_of(tc), n=2)]
    learn(tc, data)
    learn(tc, data)
    assert len(gateway.progress("step")) == 2 and seen(gateway) == []
    until(lambda: "no internet" in capsys.readouterr().err)


def test_long_texts_are_cut():
    long = "x" * 10_000
    assert shown.short(long, end=True) == "…" + "x" * (shown.LONGEST - 1)
    assert shown.short(long) == "x" * (shown.LONGEST - 1) + "…"
    assert shown.short("short") == "short"


def test_where_an_answer_begins_and_how_strong(gateway):
    """Scripts differ in what they send for the question."""
    n = PROMPT.length
    d = tinker.Datum(
        model_input=PROMPT.append(tinker.EncodedTextChunk(tokens=[7, 8])),
        loss_fn_inputs={
            "target_tokens": np.array([*PROMPT.to_ints()[1:], 7, 8, 9]),
            "logprobs": np.array([0.0] * (n - 1) + [-1, 0, -1], np.float32),
            "advantages": np.array([0.0] * (n - 1) + [0.5, 0.5, 0], np.float32),
        },
    )
    assert shown.split(d) == (PROMPT.to_ints(), [7, 8, 9], pytest.approx(1 / 3))
