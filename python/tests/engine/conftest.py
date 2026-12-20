"""Tiny randomly initialized Llama, float32, so tests are fast, offline and exact."""

import mlx.core as mx
import pytest
from mlx_lm.models import llama

from postlab import types

VOCAB = 64


def tiny_factory(tie_word_embeddings: bool = True):
    def factory(base_model: str):
        mx.random.seed(0)
        args = llama.ModelArgs(
            model_type="llama",
            hidden_size=32,
            num_hidden_layers=2,
            intermediate_size=64,
            num_attention_heads=4,
            num_key_value_heads=2,
            rms_norm_eps=1e-5,
            vocab_size=VOCAB,
            tie_word_embeddings=tie_word_embeddings,
        )
        model = llama.Model(args)
        mx.eval(model.parameters())
        return model, None

    return factory


def datum(tokens: list[int], n_prompt: int) -> types.Datum:
    """Tinker shift: inputs = tokens[:-1], targets = tokens[1:], weight 0 on the prompt."""
    weights = [0.0] * n_prompt + [1.0] * (len(tokens) - n_prompt)
    return types.Datum(
        model_input=types.ModelInput.from_ints(tokens[:-1]),
        loss_fn_inputs={"target_tokens": tokens[1:], "weights": weights[1:]},
    )


@pytest.fixture
def batch4():
    return [
        datum([1, 5, 9, 13, 17, 21], 2),
        datum([2, 6, 10, 14], 1),
        datum([3, 7, 11, 15, 19, 23, 27, 31], 3),
        datum([4, 8, 12, 16, 20], 2),
    ]
