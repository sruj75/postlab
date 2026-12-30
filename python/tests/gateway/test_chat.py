"""Chat with a saved model, with the packages people use for it, and nothing that trains."""

import json
import threading
import time

import anthropic
import openai
import pytest
import tinker

from postlab import _types as types
from postlab.gateway import chat as chat_module
from postlab.gateway.chat import Answer, Chat, _sure, calls_in, from_openai, parts_of

from ..recipes.test_sl_basic import FakeTokenizer
from .conftest import BASE, TOKEN, tiny_copies, until
from .test_saving import train, trainer

ASK = [{"role": "user", "content": "one"}]
COLD = {"temperature": 0, "max_tokens": 70}
COLD_TOO = {"max_tokens": 70, "extra_body": {"temperature": 0}}  # its package dropped the name


@pytest.fixture
def here(gateway, monkeypatch):
    monkeypatch.setattr(chat_module, "tokenizer_of", lambda _: FakeTokenizer())
    model = tiny_copies()
    gateway.engine.engine.factory = lambda *of: (model(*of)[0], FakeTokenizer())
    return gateway


def one(gateway, **kw):
    return openai.OpenAI(base_url=f"{gateway.url}/v1", api_key=TOKEN, max_retries=0, **kw)


def other(gateway):
    return anthropic.Anthropic(base_url=gateway.url, api_key=TOKEN, max_retries=0)


def learned(gateway):
    """A saved state, and nothing going on any more."""
    client = gateway.client()
    tc = client.create_lora_training_client(base_model=BASE, rank=4, seed=1).result()
    train(tc, 6)
    path = tc.save_weights_for_sampler("six").result().path
    until(lambda: gateway.runs.saved[path].here)
    client.close("success").result()
    until(lambda: not gateway.runs.going)
    return path


def test_a_saved_model_answers_over_both_interfaces(here):
    path = learned(here)
    gpt = one(here)
    assert path in [m.id for m in gpt.models.list()]
    said = gpt.chat.completions.create(model=path, messages=ASK, **COLD)
    text = said.choices[0].message.content
    assert text and said.choices[0].finish_reason in ("stop", "length")
    assert said.usage.completion_tokens <= 70 and said.usage.prompt_tokens == 6
    untrained = gpt.chat.completions.create(model=BASE, messages=ASK, **COLD)
    assert untrained.choices[0].message.content != text
    assert len(here.runs.going) == 1  # the same Mac, for both

    same = other(here).messages.create(model=path, messages=ASK, **COLD_TOO)
    assert same.content[0].text == text and same.usage.input_tokens == 6
    assert (
        same.stop_reason
        == {"stop": "end_turn", "length": "max_tokens"}[said.choices[0].finish_reason]
    )


def test_it_comes_in_pieces(here):
    path = learned(here)
    gpt = one(here)
    whole = gpt.chat.completions.create(model=path, messages=ASK, **COLD).choices[0]
    pieces = list(gpt.chat.completions.create(model=path, messages=ASK, stream=True, **COLD))
    texts = [p.choices[0].delta.content for p in pieces if p.choices[0].delta.content]
    assert "".join(texts) == whole.message.content and len(texts) > 1
    assert pieces[-1].choices[0].finish_reason == whole.finish_reason
    with other(here).messages.stream(model=path, messages=ASK, **COLD_TOO) as stream:
        assert stream.get_final_text() == whole.message.content
        assert stream.get_final_message().stop_reason in ("end_turn", "max_tokens")


def test_a_stop_and_several_answers(here):
    path = learned(here)
    gpt = one(here)
    text = gpt.chat.completions.create(model=path, messages=ASK, **COLD).choices[0].message.content
    stop = text[4:6]
    cut = gpt.chat.completions.create(model=path, messages=ASK, stop=stop, **COLD).choices[0]
    assert (cut.message.content, cut.finish_reason) == (text[: text.index(stop)], "stop")
    same = other(here).messages.create(model=path, messages=ASK, stop_sequences=[stop], **COLD_TOO)
    assert (same.stop_reason, same.stop_sequence) == ("stop_sequence", stop)
    warm = {"temperature": 1.0, "max_tokens": 8, "seed": 3, "n": 3}
    a, b = (gpt.chat.completions.create(model=path, messages=ASK, **warm).choices for _ in "ab")
    assert len({c.message.content for c in a}) > 1
    assert [c.message.content for c in a] == [c.message.content for c in b]


def test_what_it_cannot_do_is_refused(here):
    path = learned(here)
    gpt = one(here)
    picture = [{"type": "image_url", "image_url": {"url": "x"}}]
    for how, why in (
        ({"logit_bias": {}}, "doesn't support logit_bias"),
        ({"logprobs": True}, "doesn't support logprobs"),
        ({"messages": [{"role": "user", "content": picture}]}, "read only text"),
        ({"messages": []}, "at least one message"),
        ({"model": "openai/gpt-oss-20b"}, "mixture of experts"),
        ({"model": "tinker://x/weights/y"}, "no saved state"),
        ({"stream": True, "n": 2}, "one answer at a time"),
    ):
        with pytest.raises(openai.BadRequestError, match=why):
            gpt.chat.completions.create(**{"model": path, "messages": ASK, **how})
    with pytest.raises(anthropic.BadRequestError, match="doesn't support tools"):
        tool = {"name": "a", "input_schema": {"type": "object"}}
        other(here).messages.create(model=path, messages=ASK, max_tokens=5, tools=[tool])
    with pytest.raises(openai.AuthenticationError):
        openai.OpenAI(base_url=f"{here.url}/v1", api_key="wrong").models.list()


def test_nobody_there_is_said(here, monkeypatch):
    from postlab.gateway.runs import NoMacNow

    async def nobody(*_):
        raise NoMacNow("Every Mac is busy.")

    here.runs.find_place = nobody
    monkeypatch.setattr(chat_module, "NO_MAC_S", 0.5)
    with pytest.raises(openai.InternalServerError, match="Every Mac is busy"):
        one(here).chat.completions.create(model=BASE, messages=ASK, **COLD)


def test_the_mac_is_given_back(here, monkeypatch):
    path = learned(here)
    ask = {"model": path, "messages": ASK, **COLD}
    first = one(here).chat.completions.create(**ask).choices[0].message.content
    assert here.engine.engine.session is not None
    monkeypatch.setattr("postlab.gateway.runs.SILENT_S", 0.3)
    until(lambda: not here.runs.going and here.engine.engine.session is None)
    assert here.progress()[-1]["why"] == "Nobody asked it anything for 5 minutes."
    assert here.progress("wrote")
    abouts = [json.loads(f.read_text()) for f in here.jobs.glob("*/job.json")]
    assert [(a["name"], a["only_asks"]) for a in abouts if a["only_asks"]] == [("Asking six", True)]
    monkeypatch.setattr("postlab.gateway.runs.SILENT_S", 60)
    assert one(here).chat.completions.create(**ask).choices[0].message.content == first
    # It isn't a run of the user's.
    r = tinker.RestClient(base_url=here.url, api_key=TOKEN)
    assert len(r.list_training_runs().result().training_runs) == 1


def test_a_run_gets_the_mac_from_a_chat(here, monkeypatch):
    monkeypatch.setattr("postlab.gateway.runs.QUIET_S", 0.2)
    monkeypatch.setattr("postlab.gateway.runs.WAIT_S", 0.1)
    path = learned(here)
    one(here).chat.completions.create(model=path, messages=ASK, **COLD)
    assert len(train(trainer(here), 2)) == 2
    assert not any(run.script.only_asks for run in here.runs.going.values())


def test_a_script_samples_without_training(here):
    """An evaluation on its own, as cookbooks have them."""
    path = learned(here)
    client = here.client()
    prompt = tinker.ModelInput.from_ints([3, 7, 11])
    params = tinker.SamplingParams(max_tokens=5, temperature=0)
    samplers = [
        client.create_sampling_client(model_path=path),
        client.create_sampling_client(base_model=BASE),
    ]
    found = [s.sample(prompt, 2, params).result() for s in samplers]
    assert all(len(f.sequences) == 2 for f in found)
    assert len(here.runs.going) == 1
    client.close("success").result()


def test_a_model_of_another_shape_gets_a_mac_that_is_set_up_for_it(here, monkeypatch):
    monkeypatch.setattr("postlab.gateway.runs.QUIET_S", 0.2)
    monkeypatch.setattr("postlab.gateway.runs.WAIT_S", 0.1)
    path = learned(here)
    tc = trainer(here, rank=8)
    train(tc, 1)
    said = one(here).chat.completions.create(model=path, messages=ASK, **COLD)  # rank 4
    assert said.choices[0].message.content
    assert len(train(tc, 1)) == 1


# Without a Mac


class Slow:
    """Gives fixed tokens, as many as were asked for."""

    def __init__(self, tokens):
        self.tokens, self.asked = tokens, []

    async def sample(self, _, ask):
        had = len(ask.prompt) - 1
        self.asked.append(ask.sampling_params.max_tokens)
        now = self.tokens[had : had + ask.sampling_params.max_tokens]
        why = "stop" if had + len(now) == len(self.tokens) else "length"
        s = types.SampledSequence(
            sequence_id="q", stop_reason=why, tokens=now, logprobs=[0.0] * len(now)
        )
        return types.SampleResponse(sequences=[s])


class Letters:
    def apply_chat_template(self, *_, **__):
        return [0]

    def decode(self, ids, **_):
        return "".join(map(chr, ids))


async def _all(text, **how):
    runs = Slow([ord(c) for c in text])
    chat = Chat(runs, lambda _: Letters())
    q = from_openai({"model": BASE, "messages": ASK, "max_tokens": 5000, **how})
    return [
        Answer(a.thought, a.text, list(a.tokens), a.done, a.stopped_by, a.ended)
        async for a in chat.answer(q)
    ], runs.asked


def test_long_answers_and_stops_across_pieces():
    import asyncio

    text = "<think>\nhm\n</think>\n\n" + "ab " * 700 + "END of it"
    (whole,), asked = asyncio.run(_all(text[:900]))
    assert whole.ended and (whole.thought, whole.text) == ("hm", text[21:900]) and asked == [1024]
    found, asked = asyncio.run(_all(text))
    assert asked == [1024, 1024, 1024] and found[-1].text == text[21:] and found[-1].ended
    found, asked = asyncio.run(_all(text, stream=True, stop="END"))
    assert asked[:4] == [32, 64, 128, 256]
    assert found[-1].text == "ab " * 700 and found[-1].stopped_by == "END"
    assert all(found[-1].text.startswith(a.text) for a in found)
    found, _ = asyncio.run(_all(text, max_tokens=30))
    assert (len(found[-1].tokens), found[-1].ended, found[-1].done) == (30, False, True)


def test_small_things():
    assert _sure("so far EN", ["END"]) == "so far "
    assert _sure("a\ufffd", []) == "a"
    assert parts_of("What does <think> do?") == ("", "What does <think> do?")
    assert parts_of("Hello") == parts_of("<think>\n\n</think>\n\nHello") == ("", "Hello")
    assert parts_of("<think>\nA greeting.\n</think>\n\nHi") == ("A greeting.", "Hi")
    assert parts_of("<think>\nIt was cut off") == ("It was cut off", "")
    text = 'Wait. <tool_call>\n{"name": "add", "arguments": {"a": 1}}\n</tool_call>'
    said, (call,) = calls_in(text)
    assert said == "Wait." and json.loads(call["function"]["arguments"]) == {"a": 1}
    assert calls_in("<tool_call>{nonsense}</tool_call>")[1] == []


def test_many_at_once(here):
    path = learned(here)
    found, began = [], time.monotonic()

    def ask():
        said = one(here).chat.completions.create(model=path, messages=ASK, **COLD)
        found.append(said.choices[0].message.content)

    threads = [threading.Thread(target=ask) for _ in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(found) == 6 and len(set(found)) == 1 and time.monotonic() - began < 30
