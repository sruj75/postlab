"""Try it: the base and fine-tuned models answer side by side (SPEC-progress).

    python -m postlab.app.tryit --host URL --key-file KEY --sampler-path postlab://… \\
        --base-model unsloth/…

Reads one JSON request per stdin line, ``{"id", "messages", "max_tokens"=256,
"temperature"=0.7}``, and writes one JSON line per request, ``{"id", "base", "finetuned"}``
or ``{"id", "error": {"code", "message"}}``. Runs until stdin closes. Each answer carries
its request's ``id``.

A run from code has already left the host when it's tried. Then the first question loads the
model again, and the host is free once stdin closes.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import re
import signal
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any, TextIO

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from postlab import _types as types
from postlab import models
from postlab._client import APIError, Engine, load_tokenizer
from postlab._keys import read_key
from postlab._parent import watch_parent
from postlab.chats import ROLES, render

NO_THOUGHT = re.compile(r"^\s*<think>\s*</think>")


class Message(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: str
    content: str


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str | int
    messages: list[Message] = Field(min_length=1)
    max_tokens: int = Field(default=256, ge=1)
    temperature: float = Field(default=0.7, ge=0)


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(prog="python -m postlab.app.tryit")
    ap.add_argument("--host", required=True)
    ap.add_argument("--key-file", type=Path, required=True)
    ap.add_argument("--sampler-path", required=True)
    ap.add_argument("--base-model", required=True)
    ap.add_argument("--parent-pid", type=int)
    return ap.parse_args(argv)


def _error(request_id: Any, code: str, message: str) -> dict:
    return {"id": request_id, "error": {"code": code, "message": message}}


def answer(
    line: str,
    tok: Any,
    ask: Callable[[types.ModelInput, types.SamplingParams], list[types.SampleResponse]],
    load: Callable[[], None] | None = None,
) -> dict:
    """``ask`` gets the base model's answer and the fine-tuned one's. ``load`` puts the model on a
    host that has none loaded."""
    try:
        raw = json.loads(line)
    except json.JSONDecodeError:
        return _error(None, "invalid_request", "not valid JSON")
    request_id = raw.get("id") if isinstance(raw, dict) else None
    try:
        req = ChatRequest.model_validate(raw)
    except ValidationError as e:
        first = e.errors()[0]
        where = ".".join(str(p) for p in first["loc"])
        return _error(request_id, "invalid_request", f"{where}: {first['msg']}")
    if any(m.role not in ROLES for m in req.messages):
        return _error(request_id, "invalid_request", f"roles must be one of {sorted(ROLES)}")
    messages = [m.model_dump() for m in req.messages]
    prompt = types.ModelInput.from_ints(render(tok, messages, add_generation_prompt=True))
    params = types.SamplingParams(max_tokens=req.max_tokens, temperature=req.temperature)
    try:
        texts = [
            # Trained on plain answers, a model that can think says that it didn't.
            NO_THOUGHT.sub(
                "", tok.decode(answered.sequences[0].tokens, skip_special_tokens=True)
            ).strip()
            for answered in ask(prompt, params)
        ]
    except APIError as e:
        if e.code == "session_not_found" and load is not None:
            try:
                load()
            except APIError as refused:
                return _error(req.id, refused.code, refused.message)
            return answer(line, tok, ask)
        return _error(req.id, e.code, e.message)
    return {"id": req.id, "base": texts[0], "finetuned": texts[1]}


def main(
    argv: list[str] | None = None,
    tokenizer: Any = None,
    stdin: TextIO | None = None,
    stdout: TextIO | None = None,
) -> int:
    args = parse_args(argv)
    if args.parent_pid is not None:
        watch_parent(args.parent_pid)
    stdin, stdout = stdin or sys.stdin, stdout or sys.stdout
    engine = Engine(args.host, read_key(args.key_file))
    with contextlib.suppress(ValueError):  # Tinker's name, from a run from code
        args.base_model = models.file_for(args.base_model)
    tok = tokenizer or load_tokenizer(args.base_model)
    ours: list[str] = []  # sessions

    def ask(prompt: types.ModelInput, params: types.SamplingParams) -> list[types.SampleResponse]:
        which = ({"base_model": args.base_model}, {"model_path": args.sampler_path})
        asked = [types.SampleRequest(prompt=prompt, sampling_params=params, **w) for w in which]
        return [engine.post("/v1/sample", a, types.SampleResponse) for a in asked]

    def load() -> None:
        state = types.FromStateRequest(path=args.sampler_path)
        loaded = engine.post("/v1/sessions/from_state", state, types.CreateSessionResponse)
        ours.append(loaded.session_id)

    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))  # how the app closes the pane
    try:
        for line in stdin:
            if not line.strip():
                continue
            stdout.write(json.dumps(answer(line, tok, ask, load)) + "\n")
            stdout.flush()
    finally:
        for session in ours:
            with contextlib.suppress(APIError):  # it may have let go by itself
                engine.delete(f"/v1/sessions/{session}", types.DeleteSessionResponse)
    return 0


if __name__ == "__main__":
    sys.exit(main())
