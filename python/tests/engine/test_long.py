"""Examples longer than what a Mac can hold every token of against every other."""

import pytest
import torch

from postlab import _types as types
from postlab.engine import attention
from postlab.engine.session import Session

from .conftest import datum, tiny_factory


def made(monkeypatch, name, lengths):
    monkeypatch.setattr(attention, "LONG", 16)
    monkeypatch.setattr(attention, "AT_ONCE", 7)
    s = Session.create("s", types.CreateSessionRequest(base_model="tiny", seed=1), tiny_factory())
    s.model.config.get_text_config()._attn_implementation = name
    data = [datum([(i * 7) % 60 + 1 for i in range(n + 1)], 2) for n in lengths]
    out = s.forward_backward(data)
    return out.loss_fn_outputs[0]["logprobs"].data, s.grads


@pytest.mark.parametrize("lengths", [[40], [40, 23, 9]])
@pytest.mark.parametrize("layers_again", [False, True])
def test_long_examples_give_the_same_numbers(monkeypatch, lengths, layers_again):
    if layers_again:
        monkeypatch.setattr(Session, "_room", lambda _: 0.0)
    (a, a_grads), (b, b_grads) = (
        made(monkeypatch, name, lengths) for name in ("sdpa", attention.NAME)
    )
    assert a == pytest.approx(b, abs=1e-5)
    assert len(a_grads) == len(b_grads) > 0
    for x, y in zip(a_grads, b_grads, strict=True):
        torch.testing.assert_close(x, y, atol=2e-4, rtol=1e-3)
