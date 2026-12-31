"""Chats as examples: reading them, and turning one into tokens in the model's own format."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from postlab import _types as types

ROLES = {"system", "user", "assistant"}


class DatasetError(ValueError):
    pass


def _prompt_completion(obj: dict, n: int) -> list[dict[str, str]]:
    prompt, completion = obj.get("prompt"), obj.get("completion")
    if not isinstance(prompt, str) or not isinstance(completion, str) or not completion:
        raise DatasetError(f'line {n}: "prompt" and "completion" must be non-empty strings')
    return [{"role": "user", "content": prompt}, {"role": "assistant", "content": completion}]


def load_examples(path: Path) -> list[list[dict[str, str]]]:
    """JSONL, one example per line: {"messages": [...]} or {"prompt", "completion"}.

    Errors name the line number. Prompt/completion becomes a user turn and an assistant turn.
    """
    examples = []
    for n, line in enumerate(Path(path).read_text("utf-8").split("\n"), start=1):
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            raise DatasetError(f"line {n}: not valid JSON") from None
        if isinstance(obj, dict) and "messages" not in obj and "prompt" in obj:
            examples.append(_prompt_completion(obj, n))
            continue
        msgs = obj.get("messages") if isinstance(obj, dict) else None
        if not isinstance(msgs, list):
            raise DatasetError(f'line {n}: expected a "messages" list')
        for m in msgs:
            if not isinstance(m, dict) or not isinstance(m.get("content"), str):
                raise DatasetError(f"line {n}: each message needs a role and string content")
            if m.get("role") not in ROLES:
                raise DatasetError(f"line {n}: unknown role {m.get('role')!r}")
        roles = {m["role"] for m in msgs}
        if not {"user", "assistant"} <= roles:
            raise DatasetError(f"line {n}: needs at least one user and one assistant message")
        examples.append([{"role": m["role"], "content": m["content"]} for m in msgs])
    if not examples:
        raise DatasetError("dataset is empty")
    return examples


def render(
    tokenizer: Any,
    messages: list[dict],
    add_generation_prompt: bool = False,
    template: dict[str, Any] | None = None,
) -> list[int]:
    out = tokenizer.apply_chat_template(
        messages, add_generation_prompt=add_generation_prompt, tokenize=True, **(template or {})
    )
    if isinstance(out, dict) or hasattr(out, "input_ids"):  # transformers may return an encoding
        out = out["input_ids"]
    return list(out)


def _same(a: list[int], b: list[int]) -> int:
    """How many tokens both begin with."""
    return next(
        (i for i, (x, y) in enumerate(zip(a, b, strict=False)) if x != y), min(len(a), len(b))
    )


def _answers(
    tokenizer: Any, messages: list[dict], full: list[int], template: dict[str, Any] | None
) -> Iterator[tuple[int, int]]:
    """Where the assistant's turns are in ``full``, without the words that announce them.

    A format may write a turn differently once others follow: Qwen 3 takes the thinking out.
    """
    for i, m in enumerate(messages):
        if m["role"] != "assistant":
            continue
        before = len(render(tokenizer, messages[:i], template=template))
        start = _same(render(tokenizer, messages[:i], True, template), full)
        turn = render(tokenizer, messages[: i + 1], template=template)[start:]
        while turn and full[start : start + len(turn)] != turn:
            turn = turn[1:]
        if start < before or not turn:
            raise DatasetError("the model's chat template is not prefix-stable")
        yield start, start + len(turn)


def to_datum(
    tokenizer: Any,
    messages: list[dict],
    max_seq_len: int,
    template: dict[str, Any] | None = None,
) -> tuple[types.Datum, bool]:
    """One chat → one Datum. Weight 1 on assistant tokens, 0 elsewhere; Tinker's shift by one.

    Too-long examples lose tokens from the left, as long as no weighted token is dropped.
    ``template`` is for the chat format, such as ``enable_thinking``.
    Returns (datum, truncated).
    """
    full = render(tokenizer, messages, template=template)
    weights = [0.0] * len(full)
    for start, end in _answers(tokenizer, messages, full, template):
        weights[start:end] = [1.0] * (end - start)
    inputs, targets, w = full[:-1], full[1:], weights[1:]
    cut = len(inputs) - max_seq_len
    if cut > 0:
        if any(w[:cut]):
            raise DatasetError(
                f"example too long: {len(inputs)} tokens, and its answer does not fit in "
                f"max_seq_len={max_seq_len}"
            )
        inputs, targets, w = inputs[cut:], targets[cut:], w[cut:]
    datum = types.Datum(
        model_input=types.ModelInput.from_ints(inputs),
        loss_fn_inputs={"target_tokens": targets, "weights": w},
    )
    return datum, cut > 0
