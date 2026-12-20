"""Try it: the base and fine-tuned models answer side by side (SPEC-recipes, Amendment A1).

    python -m postlab.recipes.chat --host URL --key-file KEY --sampler-path postlab://… \\
        [--base-model mlx-community/…]

Reads one JSON request per stdin line, ``{"id", "messages", "max_tokens"=256,
"temperature"=0.7}``, and writes one JSON line per request, ``{"id", "base", "finetuned"}``
or ``{"id", "error": {"code", "message"}}``. Runs until stdin closes. Each answer carries
its request's ``id``.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, TextIO

from pydantic import BaseModel, ConfigDict, Field, ValidationError

import postlab
from postlab import types
from postlab._client import load_tokenizer
from postlab._keys import read_key
from postlab._parent import watch_parent
from postlab.recipes.sl_basic import DEFAULT_MODEL, ROLES, _render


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
    ap = argparse.ArgumentParser(prog="python -m postlab.recipes.chat")
    ap.add_argument("--host", required=True)
    ap.add_argument("--key-file", type=Path, required=True)
    ap.add_argument("--sampler-path", required=True)
    ap.add_argument("--base-model", default=DEFAULT_MODEL)
    ap.add_argument("--parent-pid", type=int)
    return ap.parse_args(argv)


def _error(request_id: Any, code: str, message: str) -> dict:
    return {"id": request_id, "error": {"code": code, "message": message}}


def answer(line: str, tok: Any, base, finetuned) -> dict:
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
    prompt = types.ModelInput.from_ints(_render(tok, messages, add_generation_prompt=True))
    params = types.SamplingParams(max_tokens=req.max_tokens, temperature=req.temperature)
    try:
        futures = [c.sample(prompt, 1, params) for c in (base, finetuned)]
        texts = [
            tok.decode(f.result().sequences[0].tokens, skip_special_tokens=True).strip()
            for f in futures
        ]
    except postlab.APIError as e:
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
    service = postlab.ServiceClient(base_url=args.host, api_key=read_key(args.key_file))
    base = service.create_sampling_client(base_model=args.base_model)
    finetuned = service.create_sampling_client(model_path=args.sampler_path)
    tok = tokenizer or load_tokenizer(args.base_model)
    for line in stdin:
        if not line.strip():
            continue
        stdout.write(json.dumps(answer(line, tok, base, finetuned)) + "\n")
        stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
