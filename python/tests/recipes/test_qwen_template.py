"""With the real Qwen chat template, weight-1 tokens decode to exactly the assistant answer."""

import pytest

from postlab._client import load_tokenizer
from postlab.recipes.sl_basic import DEFAULT_MODEL, to_datum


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
