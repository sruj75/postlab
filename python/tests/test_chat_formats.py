"""With the real chat formats, weight-1 tokens decode to exactly the assistant's answers."""

import pytest

from postlab._client import load_tokenizer
from postlab.app.selftest import DEFAULT_MODEL
from postlab.chats import to_datum


@pytest.mark.slow
def test_qwen_weights_cover_exactly_the_answer():
    tok = load_tokenizer(DEFAULT_MODEL)
    msgs = [
        {"role": "user", "content": "What is 2 + 2?"},
        {"role": "assistant", "content": "Arr, that be four, ye clever landlubber!"},
    ]
    d, truncated = to_datum(tok, msgs, max_seq_len=2048)
    targets = d.loss_fn_inputs["target_tokens"].data
    weights = d.loss_fn_inputs["weights"].data
    trained = tok.decode([t for t, w in zip(targets, weights, strict=True) if w == 1.0])
    assert trained.startswith("Arr, that be four, ye clever landlubber!<|im_end|>")
    assert not truncated
    untrained = tok.decode([t for t, w in zip(targets, weights, strict=True) if w == 0.0])
    assert "What is 2 + 2?" in untrained and "Arr" not in untrained


CHAT = [
    {"role": "system", "content": "Be brief."},
    {"role": "user", "content": "What is 2 + 2?"},
    {"role": "assistant", "content": "Four."},
    {"role": "user", "content": "And 3 + 3?"},
    {"role": "assistant", "content": "Six."},
]
THOUGHT = "<think>\n\n</think>\n\n"


@pytest.mark.slow
@pytest.mark.parametrize(
    ("model", "template", "learned"),
    [
        (DEFAULT_MODEL, {}, ["Four.<|im_end|>\n", "Six.<|im_end|>\n"]),
        # Qwen 3 writes an empty thought before the last answer only.
        ("Qwen/Qwen3-0.6B", {}, ["Four.<|im_end|>\n", THOUGHT + "Six.<|im_end|>\n"]),
        (
            "Qwen/Qwen3-0.6B",
            {"enable_thinking": False},
            ["Four.<|im_end|>\n", "Six.<|im_end|>\n"],
        ),
        (
            "unsloth/Llama-3.2-1B-Instruct-bnb-4bit",
            {},
            ["Four.<|eot_id|>", "Six.<|eot_id|>"],
        ),
    ],
)
def test_only_the_answers_count_in_every_chat_format(model, template, learned):
    tok = load_tokenizer(model)
    d, _ = to_datum(tok, CHAT, 2048, template)
    targets, weights = (d.loss_fn_inputs[k].data for k in ("target_tokens", "weights"))
    spans, before = [], 0.0
    for t, w in zip(targets, weights, strict=True):
        if w and not before:
            spans.append([])
        if w:
            spans[-1].append(t)
        before = w
    assert [tok.decode(s) for s in spans] == learned
