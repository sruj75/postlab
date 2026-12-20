"""sl_basic: the supervised fine-tune job (SPEC-recipes). Runs on the renter's Mac.

    python -m postlab.recipes.sl_basic --host http://127.0.0.1:8790 --key-file KEY \\
        --data pirate_toy.jsonl --steps 50

stdout carries only progress events (one JSON object per line) for the app; logs for people
go to stderr.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

import postlab
from postlab import progress, types
from postlab._client import load_tokenizer
from postlab._keys import read_key
from postlab._parent import watch_parent

DEFAULT_MODEL = "mlx-community/Qwen2.5-0.5B-Instruct-4bit"
ROLES = {"system", "user", "assistant"}


class DatasetError(ValueError):
    pass


def load_examples(path: Path) -> list[list[dict[str, str]]]:
    """Chat JSONL: one {"messages": [...]} per line. Errors name the line number."""
    examples = []
    for n, line in enumerate(Path(path).read_text().splitlines(), start=1):
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            raise DatasetError(f"line {n}: not valid JSON") from None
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


def _render(tokenizer: Any, messages: list[dict], add_generation_prompt: bool = False) -> list[int]:
    out = tokenizer.apply_chat_template(
        messages, add_generation_prompt=add_generation_prompt, tokenize=True
    )
    if isinstance(out, dict) or hasattr(out, "input_ids"):  # transformers may return an encoding
        out = out["input_ids"]
    return list(out)


def to_datum(tokenizer: Any, messages: list[dict], max_seq_len: int) -> tuple[types.Datum, bool]:
    """One chat → one Datum. Weight 1 on assistant tokens, 0 elsewhere; Tinker's shift by one.

    Too-long examples lose tokens from the left, as long as no weighted token is dropped.
    Returns (datum, truncated).
    """
    full = _render(tokenizer, messages)
    weights = [0.0] * len(full)
    for i, m in enumerate(messages):
        if m["role"] != "assistant":
            continue
        start = len(_render(tokenizer, messages[:i], add_generation_prompt=True))
        upto = _render(tokenizer, messages[: i + 1])
        if full[: len(upto)] != upto:
            raise DatasetError("the model's chat template is not prefix-stable")
        weights[start : len(upto)] = [1.0] * (len(upto) - start)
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


def _batches(n_examples: int, batch_size: int, seed: int):
    """Shuffled indices, cycling through the data, reshuffled every pass."""
    rng = random.Random(seed)
    order: list[int] = []
    while True:
        if len(order) < batch_size:
            fresh = list(range(n_examples))
            rng.shuffle(fresh)
            order += fresh
        yield order[:batch_size]
        del order[:batch_size]


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(prog="python -m postlab.recipes.sl_basic")
    ap.add_argument("--host", required=True, help="engine URL, e.g. http://127.0.0.1:8790")
    ap.add_argument("--key-file", type=Path, required=True)
    ap.add_argument("--data", type=Path, required=True)
    ap.add_argument("--base-model", default=DEFAULT_MODEL)
    ap.add_argument("--steps", type=int, default=50)
    ap.add_argument("--batch-size", type=int, default=4)
    ap.add_argument("--lr", type=float, default=1e-4)
    ap.add_argument("--rank", type=int, default=32)
    ap.add_argument("--max-seq-len", type=int, default=2048)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--job-id", default=None)
    ap.add_argument("--parent-pid", type=int, help="exit if this process (the app) goes away")
    return ap.parse_args(argv)


def main(
    argv: list[str] | None = None,
    tokenizer: Any = None,
    emit: Callable[[str], None] | None = None,
) -> int:
    args = parse_args(argv)
    if args.parent_pid is not None:
        watch_parent(args.parent_pid)
    out = emit or (lambda line: print(line, flush=True))
    say = lambda msg: print(msg, file=sys.stderr, flush=True)  # noqa: E731

    def fail(code: str, message: str) -> int:
        out(progress.Error(code=code, message=message).to_line())
        say(f"error: {code}: {message}")
        return 1

    try:
        examples = load_examples(args.data)
        tok = tokenizer or load_tokenizer(args.base_model)
        data = []
        for i, ex in enumerate(examples, start=1):
            try:
                data.append(to_datum(tok, ex, args.max_seq_len)[0])
            except DatasetError as e:
                raise DatasetError(f"example {i}: {e}") from None
    except DatasetError as e:
        return fail("invalid_dataset", str(e))

    job_id = args.job_id or "j_" + uuid.uuid4().hex[:10]
    try:
        service = postlab.ServiceClient(base_url=args.host, api_key=read_key(args.key_file))
        tc = service.create_lora_training_client(
            base_model=args.base_model, rank=args.rank, seed=args.seed
        )
        out(progress.Started(job_id=job_id, steps=args.steps, examples=len(data)).to_line())
        say(f"training {args.base_model} on {len(data)} examples for {args.steps} steps")
        started = time.monotonic()
        first_loss = loss = 0.0
        batches = _batches(len(data), args.batch_size, args.seed)
        for step in range(1, args.steps + 1):
            batch = [data[i] for i in next(batches)]
            fwd = tc.forward_backward(batch, "cross_entropy")
            opt = tc.optim_step(types.AdamParams(learning_rate=args.lr))
            total_w = sum(sum(d.loss_fn_inputs["weights"].data) for d in batch)
            loss = fwd.result().metrics["loss:sum"] / max(total_w, 1.0)
            opt.result()
            first_loss = first_loss or loss
            tokens = sum(d.model_input.length for d in batch)
            elapsed = round(time.monotonic() - started, 2)
            out(
                progress.Step(
                    step=step, loss=loss, tokens=tokens, lr=args.lr, elapsed_s=elapsed
                ).to_line()
            )
            say(f"step {step}/{args.steps} loss {loss:.4f}")
        out(progress.Done(first_loss=first_loss, final_loss=loss).to_line())
        return 0
    except postlab.APIError as e:
        return fail(e.code, e.message)
    except httpx.HTTPError as e:
        return fail("unavailable", f"cannot reach host {args.host}: {e}")


if __name__ == "__main__":
    sys.exit(main())
