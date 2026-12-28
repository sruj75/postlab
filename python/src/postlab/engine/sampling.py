"""Generation with the session's one model, adapter on or off (SPEC-engine: Sampling).

``base_model`` sampling turns the LoRA layers off, so each layer returns exactly its base
output. ``model_path`` sampling swaps the checkpoint's adapter weights in and the session's
back afterwards. Neither loads a second copy of the model, and the training state (adapter,
gradient buffer, optimizer) is the same afterwards.
"""

from __future__ import annotations

import contextlib
from collections.abc import Iterator
from typing import Any

import torch
from torch import Tensor, nn

from postlab import _types as types
from postlab.engine.errors import APIError
from postlab.engine.session import MAX_SEQ_LEN, Session

MAX_TOKENS = 1024
PROMPT_CHUNK = 256  # tokens scored at once: a long text's scores for every word would fill a Mac


@contextlib.contextmanager
def adapter_swapped(session: Session, weights: dict[str, Tensor]) -> Iterator[None]:
    original = session.adapter_weights()
    session.load_adapter_weights(weights)
    try:
        yield
    finally:
        session.load_adapter_weights(original)


def _ids(value: int | list[int] | None) -> set[int]:
    return set() if value is None else {value} if isinstance(value, int) else set(value)


def _eos_ids(model: nn.Module, tokenizer: Any) -> set[int]:
    """Chat models end a turn with their own token, which only the generation config lists."""
    config = getattr(model, "generation_config", None)
    return _ids(getattr(config, "eos_token_id", None)) | _ids(
        getattr(tokenizer, "eos_token_id", None)
    )


def _stops(stop: Any, tokenizer: Any) -> tuple[set[int], list[str]]:
    if stop is None:
        return set(), []
    items = [stop] if isinstance(stop, str) else list(stop)
    ids = {s for s in items if isinstance(s, int)}
    strings = [s for s in items if isinstance(s, str) and s]
    if strings and tokenizer is None:
        raise APIError(422, "invalid_request", "string stops need a tokenizer for this model")
    return ids, strings


def _pick(logprobs: Tensor, params: types.SamplingParams, rng: torch.Generator) -> int:
    """The next token: temperature, then the top_k most likely, then the top_p share of those."""
    if params.temperature <= 0:
        return int(logprobs.argmax())
    probs, order = (logprobs / params.temperature).softmax(-1).sort(descending=True)
    if params.top_k > 0:
        probs[params.top_k :] = 0
        probs /= probs.sum()
    if 0 < params.top_p < 1:
        before = probs.cumsum(-1) - probs  # the first token always stays
        probs[before >= params.top_p] = 0
    return int(order[torch.multinomial(probs, 1, generator=rng)])


@torch.inference_mode()
def prompt_logprobs(model: nn.Module, prompt: list[int]) -> list[float | None]:
    """How likely the model found each token, given those before it. The first has none."""
    found: list[float | None] = [None]
    cache = None
    # The last token is only looked up: nothing comes after it.
    for start in range(0, len(prompt) - 1, PROMPT_CHUNK):
        end = min(start + PROMPT_CHUNK, len(prompt) - 1)
        ids = torch.tensor([prompt[start:end]], device=model.device)
        out = model(input_ids=ids, cache=cache, use_cache=True)
        cache = out.cache
        after = torch.tensor(prompt[start + 1 : end + 1], device=model.device)
        logprobs = out.logits[0].float().log_softmax(-1).gather(1, after[:, None])
        found += logprobs[:, 0].tolist()
    return found


@torch.inference_mode()
def generate(
    model: nn.Module,
    tokenizer: Any,
    prompt: list[int],
    num_samples: int,
    params: types.SamplingParams,
    with_prompt_logprobs: bool = False,
) -> types.SampleResponse:
    if not prompt:
        raise APIError(422, "invalid_request", "prompt is empty")
    if len(prompt) > MAX_SEQ_LEN:
        raise APIError(413, "too_large", f"prompt length {len(prompt)} > {MAX_SEQ_LEN}")
    if params.max_tokens is not None and params.max_tokens > MAX_TOKENS:
        raise APIError(413, "too_large", f"max_tokens {params.max_tokens} > {MAX_TOKENS}")
    max_tokens = params.max_tokens if params.max_tokens is not None else MAX_TOKENS
    stop_ids, stop_strings = _stops(params.stop, tokenizer)
    if params.stop != []:  # as with Tinker, an empty list means not even the model's own end
        stop_ids |= _eos_ids(model, tokenizer)
    # Tokens are picked on the CPU with a generator of our own: the training state's random
    # numbers aren't touched, and a seed means the same on every machine.
    rng = torch.Generator()
    if params.seed is not None:
        rng.manual_seed(params.seed)
    else:
        rng.seed()
    sequences = []
    for i in range(num_samples):
        tokens: list[int] = []
        logprobs: list[float] = []
        reason: types.StopReason = "length"
        ids, cache = prompt, None
        while len(tokens) < max_tokens:
            out = model(
                input_ids=torch.tensor([ids], device=model.device),
                cache=cache,
                use_cache=True,
                logits_to_keep=1,
            )
            lp = out.logits[0, -1].float().cpu().log_softmax(-1)
            token = _pick(lp, params, rng)
            ids, cache = [token], out.cache
            tokens.append(token)
            logprobs.append(lp[token].item())
            if token in stop_ids or (
                stop_strings and any(s in tokenizer.decode(tokens) for s in stop_strings)
            ):
                reason = "stop"
                break
        sequences.append(
            types.SampledSequence(
                stop_reason=reason, sequence_id=f"q_{i}", tokens=tokens, logprobs=logprobs
            )
        )
    return types.SampleResponse(
        sequences=sequences,
        prompt_logprobs=prompt_logprobs(model, prompt) if with_prompt_logprobs else None,
    )
