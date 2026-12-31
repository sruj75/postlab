"""Writing answers with the session's one model, adapter on or off (SPEC-engine: Sampling, SPEC-rl).

Many are written at the same time: on an M2, 32 of them are 9 times as fast as one after another.
A question with several answers is worked through once.

``base_model`` turns the LoRA layers off, so each layer returns exactly its base output.
``model_path`` swaps the checkpoint's adapter weights in, and the session's back afterwards. Neither
loads a second copy of the model, and the training state (adapter, gradient buffer, optimizer) is
the same afterwards.
"""

from __future__ import annotations

import contextlib
import copy
import math
import random
import secrets
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import torch
from torch import Tensor, nn

from postlab import _losses, models
from postlab import _types as types
from postlab.engine.errors import APIError
from postlab.engine.session import SCORED_AT_ONCE, Session

MOST_AT_ONCE = 64  # more isn't faster on an M2
RECORDED = _losses.TOP
RECORDED_FROM = math.log(1e-6)
PROMPT_CHUNK = 256  # tokens worked through at once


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


def _items(stop: Any) -> list[Any]:
    return [] if stop is None else [stop] if isinstance(stop, str) else list(stop)


def _stops(stop: Any, tokenizer: Any) -> tuple[set[int], list[str]]:
    items = _items(stop)
    ids = {s for s in items if isinstance(s, int)}
    strings = [s for s in items if isinstance(s, str) and s]
    if strings and tokenizer is None:
        raise APIError(422, "invalid_request", "string stops need a tokenizer for this model")
    return ids, strings


def _number(seed: str) -> float:
    """Between 0 and 1, never 0, and the same on every Mac."""
    return 1 - random.Random(seed).random()


class Choice:
    """How the next token of each row is chosen: temperature, then the top_k most likely, then the
    top_p share of those. One random number decides, so nothing else in the batch matters."""

    def __init__(self, params: list[types.SamplingParams], device: torch.device | str):
        column = lambda values: torch.tensor(values, device=device)[:, None]  # noqa: E731
        self.greedy = column([p.temperature <= 0 for p in params])
        self.temperature = column([p.temperature if p.temperature > 0 else 1.0 for p in params])
        self.top_k = column([p.top_k if p.top_k > 0 else 2**31 - 1 for p in params])
        self.top_p = column([p.top_p if 0 < p.top_p < 1 else 2.0 for p in params])
        self.all_greedy = bool(self.greedy.all())
        self.cut = any(p.top_k > 0 or 0 < p.top_p < 1 for p in params)

    def rows(self, which: Tensor) -> Choice:
        some = copy.copy(self)
        for name in ("greedy", "temperature", "top_k", "top_p"):
            setattr(some, name, getattr(self, name)[which])
        return some

    def pick(self, logprobs: Tensor, numbers: Tensor) -> Tensor:
        """``logprobs``: (rows, every token). ``numbers``: (rows, 1), between 0 and 1."""
        likeliest = logprobs.argmax(-1, keepdim=True)
        if self.all_greedy:
            return likeliest
        probs, order = (logprobs / self.temperature).softmax(-1), None
        if self.cut:
            probs, order = probs.sort(descending=True)
            place = torch.arange(probs.shape[-1], device=probs.device)
            probs = torch.where(place < self.top_k, probs, 0.0)
            before = probs.cumsum(-1) - probs  # so the first token always stays
            probs = torch.where(before < self.top_p * probs.sum(-1, keepdim=True), probs, 0.0)
        reached = probs.cumsum(-1)
        # The last token there is, if rounding leaves the number just above everything.
        last = probs.shape[-1] - 1
        found = (reached < numbers * reached[:, -1:]).sum(-1, keepdim=True).clamp_max(last)
        if order is not None:
            found = order.gather(1, found)
        return torch.where(self.greedy, likeliest, found)


@dataclass
class Row:
    """One answer while it's written."""

    ask: types.Ask
    number: int
    seed: str
    ends: set[int]
    tokens: list[int] = field(default_factory=list)
    logprobs: list[float] = field(default_factory=list)
    top: list[tuple[np.ndarray, np.ndarray]] = field(default_factory=list)
    stopped: bool = False

    @property
    def most(self) -> int:
        asked = self.ask.sampling_params.max_tokens
        return types.MOST_NEW_TOKENS if asked is None else asked


def _likely(logprobs: Tensor, k: int) -> tuple[Tensor, Tensor]:
    values, tokens = logprobs.topk(min(k, logprobs.shape[-1]), -1)
    return tokens, values


def _pack_recorded(tokens: np.ndarray, logprobs: np.ndarray) -> types.Likely:
    # Tokens with hardly any chance count with the rest. As zeros they take no room.
    keep = logprobs > RECORDED_FROM
    return types.Likely.pack(
        np.where(keep, tokens, 0), np.where(keep, logprobs, -np.inf), exact=False
    )


@torch.inference_mode()
def about_prompt(model: nn.Module, ask: types.Ask, seed: str) -> tuple[dict[str, Any], Any]:
    """What the model thinks of the prompt's tokens, each given those before it: all that was
    asked. The first token has nothing before it, so nothing is said about it. And the scores for
    what comes after the prompt, if anything was asked."""
    prompt = ask.prompt
    whole = ask.prompt_targets is not None or ask.prompt_others
    if not (whole or ask.prompt_logprobs or ask.prompt_top):
        return {}, None
    n = len(prompt) - 1  # nothing is asked about what comes after the last one
    scored_from = 0 if ask.prompt_last_n is None else max(0, n - ask.prompt_last_n)
    targets = None
    if ask.prompt_targets is not None:
        targets = torch.tensor(ask.prompt_targets.to_numpy())
        if targets.dim() != 2 or len(targets) != n:
            raise APIError(422, "invalid_request", f"target_prompt_logprobs needs {n} rows")
        if not (int(targets.min()) >= -1 and int(targets.max()) < model.config.vocab_size):
            raise APIError(422, "invalid_request", "target_prompt_logprobs has an unknown token")
    found, top, wanted, others = [], [], [], []
    cache = None
    for start in range(0, n + 1, PROMPT_CHUNK):
        end = min(start + PROMPT_CHUNK, n + 1)
        # Only a few different lengths, so that the scores of one piece take the place of
        # another's. Otherwise a Mac with 8 GB was full after a few prompts.
        ids = prompt[start:end] + [0] * (-(end - start) % SCORED_AT_ONCE)
        out = model(input_ids=torch.tensor([ids], device=model.device), cache=cache, use_cache=True)
        cache = out.cache
        if end == n + 1:
            next_scores = out.logits[:, n - start].clone()
            end = n
            if start == n:
                break
        logprobs = out.logits[0].float().log_softmax(-1)[: end - start]
        after = torch.tensor(prompt[start + 1 : end + 1], device=model.device)
        found += logprobs.gather(1, after[:, None])[:, 0].tolist()
        if ask.prompt_top:
            top.append([x.cpu().numpy() for x in _likely(logprobs, ask.prompt_top)])
        if targets is not None:
            some = targets[start:end].to(model.device)
            wanted.append(logprobs.gather(1, some.clamp_min(0)).cpu().numpy())
        if ask.prompt_others:
            choice = Choice(
                [types.SamplingParams(temperature=ask.sampling_params.temperature)], model.device
            )
            drawn = []
            for i in range(ask.prompt_others):
                numbers = [[_number(f"{seed}/others/{i}/{at}")] for at in range(start, end)]
                drawn.append(choice.pick(logprobs, torch.tensor(numbers, device=model.device)))
            tokens = torch.cat(drawn, 1)
            others.append((tokens.cpu().numpy(), logprobs.gather(1, tokens).cpu().numpy()))
    result: dict[str, Any] = {}
    if ask.prompt_logprobs:
        unscored = [None] * (1 + scored_from)
        result["prompt_logprobs"] = unscored + found[scored_from:]
    if ask.prompt_top and n:
        tokens, values = (np.concatenate(x) for x in zip(*top, strict=True))
        values[:scored_from] = -np.inf
        result["prompt_top"] = types.Likely.pack(tokens, values)
    if targets is not None:
        result["prompt_targets"] = types.TensorData.from_numpy(np.concatenate(wanted), "float32")
    if ask.prompt_others and n:
        tokens, values = (np.concatenate(x) for x in zip(*others, strict=True))
        result["prompt_others"] = types.Likely.pack(tokens, values)
    return result, next_scores


def _start(model: nn.Module, rows: list[Row]) -> tuple[Any, Tensor, Tensor | None]:
    """Works each different prompt through once, all of them together. Gives the cache and the last
    scores, one for each row, and which of the cache's places are real, if not all are."""
    prompts = list(dict.fromkeys(tuple(r.ask.prompt) for r in rows))
    longest = max(map(len, prompts))
    ids = torch.tensor([[0] * (longest - len(p)) + list(p) for p in prompts], device=model.device)
    real = None
    if any(len(p) < longest for p in prompts):
        lengths = torch.tensor([[len(p)] for p in prompts], device=model.device)
        real = (torch.arange(longest, device=model.device) >= longest - lengths).long()
    cache = None
    for start in range(0, longest, PROMPT_CHUNK):
        end = min(start + PROMPT_CHUNK, longest)
        out = model(
            input_ids=ids[:, start:end], cache=cache, use_cache=True, logits_to_keep=1,
            **_places(real, start, end),
        )  # fmt: skip
        cache = out.cache
    which = torch.tensor([prompts.index(tuple(r.ask.prompt)) for r in rows], device=model.device)
    if which.tolist() != list(range(len(prompts))):
        cache.batch_select_indices(which)
        real = None if real is None else real[which]
    return cache, out.logits[which, -1], real


def _places(real: Tensor | None, start: int, end: int) -> dict[str, Tensor]:
    """Shorter prompts are filled up on the left, and the model mustn't look there."""
    if real is None:
        return {}
    places = (real[:, :end].cumsum(-1) - 1).clamp_min(0)
    return {"attention_mask": real[:, :end], "position_ids": places[:, start:end]}


@torch.inference_mode()
def write(
    model: nn.Module,
    tokenizer: Any,
    rows: list[Row],
    check: Callable[[int], None] = lambda _: None,
    scores: Tensor | None = None,
) -> None:
    """Writes all of these answers at the same time. ``check`` is called before each token
    with how many are being written, and raises if they're no longer wanted. ``scores``: for their
    first token, if they're known and there's no second one."""
    rows = [r for r in rows if r.most > 0]
    if not rows:
        return
    cache, logits, real = _start(model, rows) if scores is None else (None, scores, None)
    choice = Choice([r.ask.sampling_params for r in rows], model.device)
    random_numbers = [random.Random(r.seed) for r in rows]
    top = max(max(r.ask.top, RECORDED if r.ask.record else 0) for r in rows)
    active = list(range(len(rows)))  # the row of each line of the batch, and None once it's over
    while True:
        check(sum(i is not None for i in active))
        logprobs = logits.float().log_softmax(-1)
        # A line that's over still uses its numbers up, which nobody sees.
        numbers = [[1 - random_numbers[i].random() if i is not None else 1.0] for i in active]
        tokens = choice.pick(logprobs, torch.tensor(numbers, device=model.device))
        chosen = logprobs.gather(1, tokens)[:, 0].tolist()
        likely = [x.cpu().numpy() for x in _likely(logprobs, top)] if top else None
        for line, token in enumerate(tokens[:, 0].tolist()):
            if active[line] is None:
                continue
            row = rows[active[line]]
            row.tokens.append(token)
            row.logprobs.append(chosen[line])
            if likely is not None and (row.ask.top or row.ask.record):
                row.top.append((likely[0][line], likely[1][line]))
            row.stopped = token in row.ends or _said(row, tokenizer)
            if row.stopped or len(row.tokens) >= row.most:
                active[line] = None
        left = [line for line, i in enumerate(active) if i is not None]
        if not left:
            return
        if len(left) <= len(active) * 3 // 4:  # moving the rest together costs a little
            keep = torch.tensor(left, device=model.device)
            cache.batch_select_indices(keep)
            tokens, choice = tokens[keep], choice.rows(keep)
            real = None if real is None else real[keep]
            active = [active[line] for line in left]
        if real is not None:
            real = torch.cat([real, real.new_ones(len(real), 1)], 1)
        length = cache.get_seq_length()
        out = model(
            input_ids=tokens, cache=cache, use_cache=True, logits_to_keep=1,
            **_places(real, length, length + 1),
        )  # fmt: skip
        cache, logits = out.cache, out.logits[:, -1]


def _said(row: Row, tokenizer: Any) -> bool:
    """Whether the newest token completed one of the texts to stop at."""
    texts = [s for s in _items(row.ask.sampling_params.stop) if isinstance(s, str) and s]
    if not texts:
        return False
    # A token has at least one byte, and a letter at most four.
    tail = tokenizer.decode(row.tokens[-4 * max(map(len, texts)) - 4 :])
    return any(text in tail for text in texts)


def answer(
    model: nn.Module,
    tokenizer: Any,
    asks: list[types.Ask],
    at_once: Callable[[int], int] = lambda tokens: MOST_AT_ONCE,
    check: Callable[[int], None] = lambda _: None,
    longest: int = models.ANYWHERE,
) -> list[types.SampleResponse]:
    """``at_once``: how many answers fit in memory together, if each has so many tokens with its
    prompt. ``longest``: a prompt."""
    for i, ask in enumerate(asks):
        if len(ask.prompt) > longest:
            why = f"A prompt has {len(ask.prompt):,} tokens. This Mac takes up to {longest:,}."
            raise APIError(413, "too_large", why)
        most = ask.sampling_params.max_tokens
        if most is not None and most > types.MOST_NEW_TOKENS:
            raise APIError(413, "too_large", f"max_tokens {most} > {types.MOST_NEW_TOKENS}")
        known = model.config.get_text_config().vocab_size
        if not (min(ask.prompt) >= 0 and max(ask.prompt) < known):
            raise APIError(422, "invalid_request", f"prompt {i} has an unknown token")
    rows: list[Row] = []
    unwritten: list[Row] = []
    abouts = []
    for ask in asks:
        params = ask.sampling_params
        # Without a seed, one that nobody knows.
        seed = secrets.token_hex(8) if params.seed is None else str(params.seed)
        ends, _ = _stops(params.stop, tokenizer)
        if params.stop != []:  # as with Tinker, an empty list means not even the model's own end
            ends |= _eos_ids(model, tokenizer)
        numbers = range(ask.first, ask.first + ask.num_samples)
        its = [Row(ask, n, f"{seed}/{n}", ends) for n in numbers]
        rows += its
        check(0)
        about, scores = about_prompt(model, ask, seed)
        abouts.append(about)
        if scores is not None and params.max_tokens == 1:
            # What a script asks that only wants to know how likely a text is.
            write(model, tokenizer, its, check, scores.expand(len(its), -1))
        else:
            unwritten += its
    start = 0
    while start < len(unwritten):
        together = unwritten[start : start + MOST_AT_ONCE]
        fit = max(1, min(at_once(max(len(r.ask.prompt) + r.most for r in together)), MOST_AT_ONCE))
        write(model, tokenizer, together[:fit], check)
        start += fit
    responses = []
    left = iter(rows)
    for ask, about in zip(asks, abouts, strict=True):
        sequences = [_finished(next(left)) for _ in range(ask.num_samples)]
        responses.append(types.SampleResponse(sequences=sequences, **about))
    return responses


def _finished(row: Row) -> types.SampledSequence:
    more = {}
    if row.top:
        tokens, logprobs = (np.stack(x) for x in zip(*row.top, strict=True))
        if row.ask.top:
            k = row.ask.top
            more["top"] = types.Likely.pack(tokens[:, :k], logprobs[:, :k])
        if row.ask.record:
            more["recorded"] = _pack_recorded(tokens[:, :RECORDED], logprobs[:, :RECORDED])
    return types.SampledSequence(
        stop_reason="stop" if row.stopped else "length",
        sequence_id=f"q_{row.number}",
        tokens=row.tokens,
        logprobs=row.logprobs,
        **more,
    )
