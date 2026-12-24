"""The memory estimate reads the real model's size from the Hugging Face cache."""

import pytest

pytestmark = pytest.mark.slow


def test_qwen_size_from_the_cache():
    from postlab.engine.guards import hf_model_bytes
    from postlab.recipes.sl_basic import DEFAULT_MODEL

    size = hf_model_bytes(DEFAULT_MODEL)
    assert size is not None and 200 * 2**20 < size < 500 * 2**20
