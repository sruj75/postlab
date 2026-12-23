"""Loading the real model: its size from the Hugging Face cache, and how it's read."""

import pytest

pytestmark = pytest.mark.slow


def test_qwen_size_from_the_cache():
    from postlab.engine.guards import hf_model_bytes
    from postlab.recipes.sl_basic import DEFAULT_MODEL

    size = hf_model_bytes(DEFAULT_MODEL)
    assert size is not None and 200 * 2**20 < size < 500 * 2**20


def test_weights_are_read_by_one_thread(monkeypatch):
    """Two threads reading at once can deadlock inside safetensors (see ``load_model``)."""
    from transformers import core_model_loading

    from postlab.engine.session import load_model
    from postlab.recipes.sl_basic import DEFAULT_MODEL

    def refuse(*_, **__):
        raise AssertionError("weights are read by a thread pool")

    monkeypatch.setattr(core_model_loading, "ThreadPoolExecutor", refuse)
    model, tokenizer = load_model(DEFAULT_MODEL)
    assert model.config.quantization_config.bnb_4bit_compute_dtype is not None and tokenizer
