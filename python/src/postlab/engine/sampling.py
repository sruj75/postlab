"""Generation with the session's one model, adapter on or off (SPEC-engine: Sampling).

``base_model`` sampling sets every LoRA ``scale`` to 0, so each layer returns exactly its base
output. ``model_path`` sampling swaps the checkpoint's adapter weights in and the session's
back afterwards. Neither loads a second copy of the model, and the training state (adapter,
gradient buffer, optimizer) is the same afterwards.
"""

from __future__ import annotations

import contextlib
from collections.abc import Iterator
from typing import Any

import mlx.core as mx
import mlx.nn as nn
from mlx_lm.generate import generate_step
from mlx_lm.sample_utils import make_sampler
from mlx_lm.tuner.lora import LoRALinear

from postlab import types
from postlab.engine.errors import APIError
from postlab.engine.session import MAX_SEQ_LEN, Session

MAX_TOKENS = 1024


@contextlib.contextmanager
def adapter_off(model: nn.Module) -> Iterator[None]:
    layers = [m for _, m in model.named_modules() if isinstance(m, LoRALinear)]
    scales = [m.scale for m in layers]
    for m in layers:
        m.scale = 0.0
    try:
        yield
    finally:
        for m, s in zip(layers, scales, strict=True):
            m.scale = s


@contextlib.contextmanager
def adapter_swapped(session: Session, weights: dict[str, mx.array]) -> Iterator[None]:
    original = session.adapter_weights()  # mx arrays are immutable: these references suffice
    session.load_adapter_weights(weights)
    try:
        yield
    finally:
        session.model.load_weights(list(original.items()), strict=False)


def _stops(stop: Any, tokenizer: Any) -> tuple[set[int], list[str]]:
    if stop is None:
        return set(), []
    items = [stop] if isinstance(stop, str) else list(stop)
    ids = {s for s in items if isinstance(s, int)}
    strings = [s for s in items if isinstance(s, str) and s]
    if strings and tokenizer is None:
        raise APIError(422, "invalid_request", "string stops need a tokenizer for this model")
    return ids, strings


def generate(
    model: nn.Module,
    tokenizer: Any,
    prompt: list[int],
    num_samples: int,
    params: types.SamplingParams,
) -> types.SampleResponse:
    if not prompt:
        raise APIError(422, "invalid_request", "prompt is empty")
    if len(prompt) > MAX_SEQ_LEN:
        raise APIError(413, "too_large", f"prompt length {len(prompt)} > {MAX_SEQ_LEN}")
    if params.max_tokens is not None and params.max_tokens > MAX_TOKENS:
        raise APIError(413, "too_large", f"max_tokens {params.max_tokens} > {MAX_TOKENS}")
    max_tokens = params.max_tokens if params.max_tokens is not None else MAX_TOKENS
    stop_ids, stop_strings = _stops(params.stop, tokenizer)
    stop_ids |= set(getattr(tokenizer, "eos_token_ids", None) or ())
    sampler = make_sampler(
        temp=params.temperature,
        top_p=params.top_p if 0 < params.top_p < 1 else 0.0,
        top_k=max(params.top_k, 0),
    )
    if params.seed is not None:
        mx.random.seed(params.seed)
    sequences = []
    for i in range(num_samples):
        tokens: list[int] = []
        logprobs: list[float] = []
        reason: types.StopReason = "length"
        steps = generate_step(mx.array(prompt), model, max_tokens=max_tokens, sampler=sampler)
        try:
            for token, lp in steps:
                tokens.append(token)
                logprobs.append(lp[token].item())
                if token in stop_ids or (
                    stop_strings and any(s in tokenizer.decode(tokens) for s in stop_strings)
                ):
                    reason = "stop"
                    break
        finally:
            steps.close()  # before the caller restores the adapter
        sequences.append(
            types.SampledSequence(
                stop_reason=reason, sequence_id=f"q_{i}", tokens=tokens, logprobs=logprobs
            )
        )
    return types.SampleResponse(sequences=sequences)
