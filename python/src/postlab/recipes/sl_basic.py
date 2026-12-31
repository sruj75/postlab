"""sl_basic: the supervised fine-tune job (SPEC-recipes). Runs on the renter's Mac.

    python -m postlab.recipes.sl_basic --host http://127.0.0.1:8790 --key-file KEY \\
        --data pirate_toy.jsonl --steps 50 --save-every 10 --out <job folder>

stdout carries only progress events (one JSON object per line) for the app, and the same
lines go to ``<out>/progress.jsonl``; logs for people go to stderr. Checkpoints are recorded
in ``<out>/state.json``. If the host loses the session (engine restart, idle unload), the job
resumes from the last checkpoint by itself.
"""

from __future__ import annotations

import argparse
import contextlib
import errno
import json
import os
import random
import signal
import sys
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import httpx

from postlab import _client, progress
from postlab import _types as types
from postlab import _weights as weights
from postlab._client import load_tokenizer
from postlab._keys import read_key
from postlab._parent import watch_parent
from postlab.recipes import pirate

DEFAULT_MODEL = "unsloth/Qwen2.5-0.5B-Instruct-bnb-4bit"
ROLES = {"system", "user", "assistant"}
MAX_AUTO_RESUMES = 3
# A host paused for its battery: ask every few seconds, for as long as it keeps the job's files.
WAIT_POLL_S = 5.0
WAIT_LIMIT_S = 24 * 3600.0
_PAUSED = frozenset({"on_battery", "low_battery", "not_available"})
COMPARE_MAX_TOKENS = 64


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


def _render(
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
        before = len(_render(tokenizer, messages[:i], template=template))
        start = _same(_render(tokenizer, messages[:i], True, template), full)
        turn = _render(tokenizer, messages[: i + 1], template=template)[start:]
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
    full = _render(tokenizer, messages, template=template)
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


def _batches(n_examples: int, batch_size: int, seed: int, skip: int = 0) -> Iterator[list[int]]:
    """Shuffled indices, cycling through the data, reshuffled every pass.

    ``skip`` drops the first batches, so a resumed job sees the batches it would have seen.
    """
    batches = _all_batches(n_examples, batch_size, seed)
    for _ in range(skip):
        next(batches)
    return batches


def _all_batches(n_examples: int, batch_size: int, seed: int) -> Iterator[list[int]]:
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
    ap.add_argument("--host", help="engine URL, e.g. http://127.0.0.1:8790")
    ap.add_argument("--key-file", type=Path)
    ap.add_argument("--data", type=Path, required=True)
    ap.add_argument("--base-model", default=DEFAULT_MODEL)
    ap.add_argument("--steps", type=int, default=50)
    ap.add_argument("--batch-size", type=int, default=4)
    ap.add_argument("--lr", type=float, default=1e-4)
    ap.add_argument("--rank", type=int, default=32)
    ap.add_argument("--max-seq-len", type=int, default=2048)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--save-every", type=int, default=10)
    ap.add_argument("--out", type=Path, default=None, help="job folder (default: rent/jobs/<id>)")
    ap.add_argument("--resume", action="store_true", help="continue from <out>/state.json")
    ap.add_argument("--eval-prompts", type=Path, default=None, help="JSON list of strings")
    ap.add_argument("--close-at-end", action="store_true", help="end the host session at done")
    ap.add_argument("--job-id", default=None)
    ap.add_argument("--validate-only", action="store_true", help="check the dataset and exit")
    ap.add_argument("--parent-pid", type=int, help="exit if this process (the app) goes away")
    args = ap.parse_args(argv)
    if not args.validate_only and (args.host is None or args.key_file is None):
        ap.error("--host and --key-file are required unless --validate-only")
    return args


def _eval_prompts(path: Path | None) -> list[str]:
    if path is None:
        return pirate.EVAL_PROMPTS
    try:
        prompts = json.loads(Path(path).read_text())
    except (OSError, json.JSONDecodeError) as e:
        raise DatasetError(f"{path}: {e}") from None
    if not isinstance(prompts, list) or not all(isinstance(x, str) and x for x in prompts):
        raise DatasetError(f"{path}: expected a JSON list of non-empty strings")
    return prompts


class Cancelled(BaseException):
    """Raised in the main thread on SIGTERM (the app's Cancel). BaseException, so that no
    ``except Exception`` on the way up can swallow it."""


class _CancelOnSigterm:
    """The first SIGTERM raises ``Cancelled``; later ones are ignored, so they can't cut the
    cleanup short. (The app's ``Process.terminate()`` reaches both uv and python, and uv
    forwards its own: python gets two.)"""

    def __init__(self) -> None:
        self.raised = False
        self.pending = False
        self.holding = 0

    def _handle(self, _signum, _frame) -> None:
        if self.raised:
            return
        if self.holding:
            self.pending = True
            return
        self.raised = True
        raise Cancelled

    @contextlib.contextmanager
    def installed(self) -> Iterator[None]:
        if threading.current_thread() is not threading.main_thread():
            yield  # signal handlers can only be set from the main thread
            return
        previous = signal.signal(signal.SIGTERM, self._handle)
        try:
            yield
        finally:
            signal.signal(signal.SIGTERM, previous)

    @contextlib.contextmanager
    def held(self) -> Iterator[None]:
        """Delays a cancel until the block ends. For creating a session: cancelled halfway,
        the host would finish creating it, and the cleanup wouldn't know its id to close it."""
        self.holding += 1
        try:
            yield
        finally:
            self.holding -= 1
        if not self.holding and self.pending and not self.raised:
            self.raised = True
            raise Cancelled


def default_out(job_id: str) -> Path:
    return Path.home() / "Library" / "Application Support" / "PostLab" / "rent" / "jobs" / job_id


@dataclass
class State:
    """``<out>/state.json``: where to resume from."""

    job_id: str
    checkpoint_step: int = 0
    checkpoint: str | None = None
    first_loss: float | None = None
    last_loss: float | None = None

    @classmethod
    def load(cls, folder: Path) -> State | None:
        path = folder / "state.json"
        return cls(**json.loads(path.read_text())) if path.exists() else None

    def save(self, folder: Path) -> None:
        tmp = folder / "state.json.tmp"
        with full_disk_is_fine():  # only --resume reads it, and the next save may fit
            tmp.write_text(json.dumps(asdict(self), indent=2))
            os.replace(tmp, folder / "state.json")


@contextlib.contextmanager
def full_disk_is_fine() -> Iterator[None]:
    try:
        yield
    except OSError as e:
        if e.errno != errno.ENOSPC:
            raise


class LogFile:
    """``<out>/progress.jsonl``. What doesn't fit on a full disk is written with a later line."""

    def __init__(self, path: Path):
        self.file = path.open("ab", buffering=0)
        self.unsaved = b""

    def add(self, line: str) -> None:
        self.unsaved += line.encode() + b"\n"
        with full_disk_is_fine():
            while self.unsaved:
                self.unsaved = self.unsaved[self.file.write(self.unsaved) :]


def main(
    argv: list[str] | None = None,
    tokenizer: Any = None,
    emit: Callable[[str], None] | None = None,
) -> int:
    args = parse_args(argv)
    if args.parent_pid is not None:
        watch_parent(args.parent_pid)
    emit_line = emit or (lambda line: print(line, flush=True))
    say = lambda msg: print(msg, file=sys.stderr, flush=True)  # noqa: E731

    def fail(code: str, message: str, out: Callable[[str], None] = emit_line) -> int:
        out(progress.Error(code=code, message=message).to_line())
        say(f"error: {code}: {message}")
        return 1

    try:
        examples = load_examples(args.data)
        tok = tokenizer or load_tokenizer(args.base_model)
        data, truncated = [], 0
        for i, ex in enumerate(examples, start=1):
            try:
                datum, cut = to_datum(tok, ex, args.max_seq_len)
            except DatasetError as e:
                raise DatasetError(f"example {i}: {e}") from None
            data.append(datum)
            truncated += cut
    except DatasetError as e:
        return fail("invalid_dataset", str(e))
    if truncated:
        say(f"{truncated} examples were longer than {args.max_seq_len} tokens and were cut")
    if args.validate_only:  # never contacts the host
        tokens = sum(d.model_input.length + 1 for d in data)
        validated = progress.Validated(examples=len(data), tokens=tokens, truncated=truncated)
        emit_line(validated.to_line())
        return 0
    try:
        prompts = _eval_prompts(args.eval_prompts)
    except DatasetError as e:
        return fail("invalid_eval_prompts", str(e))

    job_id = args.job_id or "j_" + uuid.uuid4().hex[:10]
    folder = args.out or default_out(job_id)
    folder.mkdir(parents=True, exist_ok=True)
    log_file = LogFile(folder / "progress.jsonl")

    def out(line: str) -> None:
        log_file.add(line)
        emit_line(line)

    try:
        job = _Job(args, tok, data, folder, job_id, prompts, out, say)
        with job.cancel.installed():
            try:
                return job.run()
            except (Cancelled, KeyboardInterrupt):
                return job.cancelled()
    except _client.APIError as e:
        return fail(e.code, e.message, out)
    except httpx.HTTPError as e:
        return fail("unavailable", f"cannot reach host {args.host}: {e}", out)
    finally:
        log_file.file.close()


class _Job:
    def __init__(self, args, tok, data, folder, job_id, prompts, out, say):
        self.args, self.tok, self.data, self.folder = args, tok, data, folder
        self.prompts, self.out, self.say = prompts, out, say
        self.service = _client.ServiceClient(base_url=args.host, api_key=read_key(args.key_file))
        self.state = State(job_id=job_id)
        self.stale_sessions: list[str] = []
        self.session_id: str | None = None  # the open host session, closed on cancel
        self.cancel = _CancelOnSigterm()
        self.last_step = 0
        self.resumes = 0

    # --- sessions ---

    def _open(self) -> _client.TrainingClient:
        a = self.args
        with self.cancel.held():
            if self.state.checkpoint is None:
                tc = self.service.create_lora_training_client(
                    base_model=a.base_model, rank=a.rank, seed=a.seed
                )
            else:
                tc = self.service.create_training_client_from_state_with_optimizer(
                    self.state.checkpoint
                )
            self.session_id = tc.session_id
            self.out(progress.Session(session_id=tc.session_id).to_line())
        return tc

    def _reopen(self, lost: _client.TrainingClient) -> _client.TrainingClient:
        """The host forgot the session: continue from the last checkpoint in a new one."""
        if lost.session_id not in self.stale_sessions:
            self.stale_sessions.append(lost.session_id)
        tc = self._open()
        self.out(progress.Resumed(from_step=self.state.checkpoint_step).to_line())
        self.say(f"back on the host; resumed from step {self.state.checkpoint_step}")
        return tc

    def _carry_on(self, tc: _client.TrainingClient, e: _client.APIError) -> _client.TrainingClient:
        """A new session at the last checkpoint, if that's what ``e`` calls for."""
        if e.code in _PAUSED:
            return self._wait(tc, e)
        if e.code != "session_not_found" or self.resumes >= MAX_AUTO_RESUMES:
            raise e
        self.resumes += 1
        try:
            return self._reopen(tc)
        except _client.APIError as refused:
            if refused.code not in _PAUSED:
                raise
            return self._wait(tc, refused)

    def _wait(self, tc: _client.TrainingClient, why: _client.APIError) -> _client.TrainingClient:
        """The host was unplugged: carry on when it takes jobs again. It may well be carried
        around until then, so not reaching it, or finding it busy, is no reason to give up."""
        self.out(progress.Waiting(reason=why.code).to_line())
        self.say(f"waiting for the host: {why.message}")
        until, refused = time.monotonic() + WAIT_LIMIT_S, 0
        while time.monotonic() < until:
            time.sleep(WAIT_POLL_S)
            ready = False
            try:
                info = self.service.get_server_capabilities()
                ready = not (
                    info.busy
                    or info.battery_low
                    or not info.available
                    or (info.on_battery and info.only_on_power)
                )
                if ready:
                    return self._reopen(tc)
            except _client.APIError as e:
                if e.code not in _PAUSED | {"busy", "unavailable"}:
                    raise
                # Ready, yet it says no: a host on 0.4.0 never takes a paused job back.
                refused += ready and e.code in _PAUSED
                if refused >= 3:
                    raise
        raise why

    def _forget_stale_sessions(self) -> None:
        """Once a newer checkpoint exists, older sessions' files on the host aren't needed."""
        for sid in self.stale_sessions:
            try:
                self.service._http.delete(f"/v1/sessions/{sid}", types.DeleteSessionResponse)
            except _client.APIError as e:
                if e.code != "session_not_found":
                    raise
        self.stale_sessions.clear()

    def cancelled(self) -> int:
        """Stopped on our side: free the host now rather than after its 30-minute idle
        unload, then say so. Best effort; the host's own cleanup covers a failure."""
        for sid in [*self.stale_sessions, *([self.session_id] if self.session_id else [])]:
            with contextlib.suppress(_client.APIError, httpx.HTTPError):
                self.service._http.delete(f"/v1/sessions/{sid}", types.DeleteSessionResponse)
        self.out(progress.Cancelled(step=self.last_step).to_line())
        self.say(f"cancelled at step {self.last_step}; the host session was closed")
        return 128 + signal.SIGTERM

    # --- the job ---

    def run(self) -> int:
        a = self.args
        if a.resume:
            saved = State.load(self.folder)
            if saved is None or saved.checkpoint is None:
                raise _client.APIError(0, "nothing_to_resume", f"no checkpoint in {self.folder}")
            self.state = saved
            self.stale_sessions.append(saved.checkpoint.split("/")[2])  # postlab://<sid>/…
        info = self.service.get_server_capabilities()
        host = progress.HostSummary(chip=info.chip, memory_gb=info.memory_gb)
        started = progress.Started(
            job_id=self.state.job_id, steps=a.steps, examples=len(self.data), host=host
        )
        self.out(started.to_line())
        self.say(f"training {a.base_model} on {len(self.data)} examples for {a.steps} steps")
        tc = self._open()
        if a.resume:
            self.out(progress.Resumed(from_step=self.state.checkpoint_step).to_line())

        began = time.monotonic()
        step = self.state.checkpoint_step
        batches = _batches(len(self.data), a.batch_size, a.seed, skip=step)
        while step < a.steps:
            batch = [self.data[i] for i in next(batches)]
            try:
                loss = self._train(tc, batch)
                if (step + 1) % a.save_every == 0 or step + 1 == a.steps:
                    self._checkpoint(tc, step + 1, loss, batch, began)
                else:
                    self._report(step + 1, loss, batch, began)
            except _client.APIError as e:
                tc = self._carry_on(tc, e)
                step = self.state.checkpoint_step
                batches = _batches(len(self.data), a.batch_size, a.seed, skip=step)
                continue
            step += 1

        adapter_dir, prompts = None, list(self.prompts)
        while True:
            try:
                sampler = tc.save_weights_and_get_sampling_client("final")
                self._forget_stale_sessions()
                adapter_dir = adapter_dir or self._download(sampler)
                while prompts:
                    self._compare(sampler, prompts[0])
                    prompts.pop(0)
                break
            except _client.APIError as e:
                tc = self._carry_on(tc, e)  # the last checkpoint is the final step

        first, final = self.state.first_loss or 0.0, self.state.last_loss or 0.0
        if a.close_at_end:
            tc.close()
            self.out(progress.Done(first_loss=first, final_loss=final).to_line())
        else:
            done = progress.Done(
                first_loss=first,
                final_loss=final,
                session_id=tc.session_id,
                sampler_path=sampler.model_path,
            )
            self.out(done.to_line())
        self.say(f"done: loss {first:.4f} -> {final:.4f}")
        return 0

    def _download(self, sampler: _client.SamplingClient) -> Path:
        folder = self.folder / "adapter"
        size, began, last = 0, time.monotonic(), time.monotonic()

        def report(done: int, total: int) -> None:
            nonlocal size, last
            size = total
            if done == total or time.monotonic() - last >= 1.0:
                last = time.monotonic()
                self.out(progress.Download(done_bytes=done, total_bytes=total).to_line())

        archive = weights.fetch(sampler.model_path, self.service, report)
        self._save(archive, folder)
        took = round(time.monotonic() - began, 1)
        self.out(progress.Adapter(dir=str(folder), bytes=size, seconds=took).to_line())
        return folder

    def _save(self, archive: bytes, folder: Path) -> None:
        """The result, once there's room for it: hours of training may be in it."""
        until, said = time.monotonic() + WAIT_LIMIT_S, False
        while time.monotonic() < until:
            with full_disk_is_fine():
                return weights.unpack_adapter(archive, folder)
            if not said:
                said = True
                self.out(progress.Waiting(reason="disk_full").to_line())
                self.say("waiting for room on this Mac's disk")
            time.sleep(WAIT_POLL_S)
        raise _client.APIError(0, "disk_full", "this Mac's disk stayed full")

    def _train(self, tc: _client.TrainingClient, batch: list[types.Datum]) -> float:
        fwd = tc.forward_backward(batch, "cross_entropy")
        opt = tc.optim_step(types.AdamParams(learning_rate=self.args.lr))
        total_w = sum(sum(d.loss_fn_inputs["weights"].data) for d in batch)
        loss = fwd.result().metrics["loss:sum"] / max(total_w, 1.0)
        opt.result()
        return loss

    def _report(self, step: int, loss: float, batch: list[types.Datum], began: float) -> None:
        if self.state.first_loss is None:
            self.state.first_loss = loss
        self.state.last_loss = loss
        self.last_step = step
        tokens = sum(d.model_input.length for d in batch)
        elapsed = round(time.monotonic() - began, 2)
        self.out(
            progress.Step(
                step=step, loss=loss, tokens=tokens, lr=self.args.lr, elapsed_s=elapsed
            ).to_line()
        )
        self.say(f"step {step}/{self.args.steps} loss {loss:.4f}")

    def _checkpoint(self, tc, step: int, loss: float, batch: list[types.Datum], began: float):
        path = tc.save_state(f"step-{step}").result().path
        self._report(step, loss, batch, began)
        self.state.checkpoint_step, self.state.checkpoint = step, path
        self.state.save(self.folder)
        self.out(progress.Checkpoint(step=step, path=path).to_line())
        self._forget_stale_sessions()

    def _compare(self, sampler: _client.SamplingClient, prompt: str) -> None:
        base = self.service.create_sampling_client(base_model=self.args.base_model)
        params = types.SamplingParams(max_tokens=COMPARE_MAX_TOKENS, temperature=0.0)
        ids = _render(self.tok, [{"role": "user", "content": prompt}], True)
        model_input = types.ModelInput.from_ints(ids)
        b = base.sample(model_input, 1, params)
        f = sampler.sample(model_input, 1, params)
        self.out(
            progress.Compare(
                prompt=prompt, base=self._text(b.result()), finetuned=self._text(f.result())
            ).to_line()
        )

    def _text(self, response: types.SampleResponse) -> str:
        return self.tok.decode(response.sequences[0].tokens, skip_special_tokens=True).strip()


if __name__ == "__main__":
    sys.exit(main())
