"""Chat with a saved model, or an untrained one, from any program that speaks one of the two usual
chat interfaces (SPEC-parity): ``/v1/chat/completions`` and ``/v1/messages``, on this Mac only.

The model's name is a saved state's path, or a model's own name. An idle Mac of a connection
answers, and is given back after 5 minutes without a message. What can't be done is refused, never
left out.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import re
import secrets
import sys
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, StreamingResponse

from postlab import _types as types
from postlab import models
from postlab._client import APIError, load_tokenizer
from postlab.gateway.runs import Runs, Sampler, Script, in_short
from postlab.gateway.wire import MAX_NEW_TOKENS, Refused
from postlab.recipes.sl_basic import _render

NO_MAC_S = 60.0  # then who asks is told. The Mac is still waited for, so asking again may work
FIRST_PIECE = 32  # tokens, when the answer comes in pieces. Each is twice as long as the last
USUAL_TOKENS = 1024  # when nobody says how many
# These change no answer.
FINE = {"cache_control", "metadata", "service_tier", "store", "stream_options", "user"}
OPENAI = {
    *("chat_template_kwargs", "logprobs", "max_completion_tokens", "max_tokens", "messages"),
    *("model", "n", "seed", "stop", "stream", "temperature", "tools", "top_k", "top_p"),
}
ANTHROPIC = {
    *("max_tokens", "messages", "model", "stop_sequences", "stream", "system", "temperature"),
    *("thinking", "top_k", "top_p"),
}
_CALL = re.compile(r"<tool_call>\s*(\{.*?\})\s*</tool_call>", re.S)


@dataclass
class Question:
    model: str
    messages: list[dict[str, Any]]
    most: int
    how: dict[str, Any]
    stops: list[str] = field(default_factory=list)
    template: dict[str, Any] = field(default_factory=dict)
    count: int = 1
    stream: bool = False
    pid: int | None = None


@dataclass
class Answer:
    thought: str = ""
    text: str = ""
    tokens: list[int] = field(default_factory=list)
    done: bool = False
    stopped_by: str | None = None  # one of the asked ones
    ended: bool = False  # by itself, and not because it got too long


class NoMac(Exception):
    pass


def parts_of(text: str) -> tuple[str, str]:
    """What it thought before it answered, and the answer. After training on plain answers the
    first is often there, and empty."""
    if not text.lstrip().startswith("<think>"):
        return "", text
    thought, _, answer = text.lstrip().removeprefix("<think>").partition("</think>")
    return thought.strip(), answer.lstrip()


def _text(content: Any, where: str) -> str:
    if content is None or isinstance(content, str):
        return content or ""
    if not isinstance(content, list):
        raise Refused(f"{where}: content must be text.")
    for part in content:
        if not isinstance(part, dict) or part.get("type") != "text":
            kind = part.get("type") if isinstance(part, dict) else part
            raise Refused(f"{where}: PostLab's models read only text, not {kind!r}.")
    return "".join(part["text"] for part in content)


def _known(b: dict[str, Any], names: set[str]) -> None:
    given = {name for name, value in b.items() if value is not None}
    if unknown := sorted(given - names - FINE):
        raise Refused(f"PostLab doesn't support {', '.join(unknown)} here yet.")
    if not isinstance(b.get("messages"), list) or not b["messages"]:
        raise Refused("messages must be a list with at least one message.")
    if not isinstance(b.get("model"), str):
        raise Refused("model must be a saved state's path or a model's name.")


def _messages(given: list[Any]) -> list[dict[str, Any]]:
    found = []
    for i, m in enumerate(given, start=1):
        if not isinstance(m, dict) or not isinstance(m.get("role"), str):
            raise Refused(f"message {i} needs a role.")
        role = "system" if m["role"] == "developer" else m["role"]
        one = {**m, "role": role, "content": _text(m.get("content"), f"message {i}")}
        found.append(one)
    return found


def _how(b: dict[str, Any]) -> dict[str, Any]:
    names = ("temperature", "top_p", "top_k", "seed")
    return {name: b[name] for name in names if b.get(name) is not None}


def from_openai(b: dict[str, Any]) -> Question:
    _known(b, OPENAI)
    if b.get("logprobs"):
        raise Refused("PostLab doesn't support logprobs here yet. The training SDK gives them.")
    count = b.get("n") or 1
    if count > 1 and b.get("stream"):
        raise Refused("With stream there's one answer at a time.")
    stops = b.get("stop") or []
    template = dict(b.get("chat_template_kwargs") or {})
    if b.get("tools"):
        template["tools"] = b["tools"]
    return Question(
        model=b["model"],
        messages=_messages(b["messages"]),
        most=b.get("max_completion_tokens") or b.get("max_tokens") or USUAL_TOKENS,
        how=_how(b),
        stops=[stops] if isinstance(stops, str) else list(stops),
        template=template,
        count=count,
        stream=bool(b.get("stream")),
    )


def from_anthropic(b: dict[str, Any]) -> Question:
    _known(b, ANTHROPIC)
    if not b.get("max_tokens"):
        raise Refused("max_tokens is missing.")
    messages = _messages(b["messages"])
    if system := _text(b.get("system"), "system"):
        messages.insert(0, {"role": "system", "content": system})
    thinking = (b.get("thinking") or {}).get("type")
    return Question(
        model=b["model"],
        messages=messages,
        most=b["max_tokens"],
        how=_how(b),
        stops=list(b.get("stop_sequences") or []),
        template={} if thinking is None else {"enable_thinking": thinking != "disabled"},
        stream=bool(b.get("stream")),
    )


@lru_cache(maxsize=2)
def tokenizer_of(base_model: str) -> Any:
    return load_tokenizer(models.file_for(base_model))


class Chat:
    def __init__(self, runs: Runs, tokenizer: Callable[[str], Any] | None = None):
        self.runs, self._load = runs, tokenizer
        self._samplers: dict[tuple[str, int | None], Sampler] = {}

    async def tokenizer(self, base_model: str) -> Any:
        try:
            return await asyncio.to_thread(self._load or tokenizer_of, base_model)
        except OSError as e:
            print(f"no tokenizer for {base_model}: {e}", file=sys.stderr, flush=True)
            raise Refused(f"The chat format of {base_model} couldn't be downloaded.") from None

    def sampler(self, model: str, pid: int | None = None) -> Sampler:
        """The same one each time, so that its weights are brought only once. ``pid``: the process
        it's for, if the Mac can be given back once that ends."""
        saved = None
        if "://" in model:
            saved = self.runs.state(model)
            if saved.kind == "external_weights" and saved.here is None:
                raise Refused(f"{saved.path} isn't on this Mac.")
        else:
            try:
                models.file_for(model)
            except ValueError as e:
                raise Refused(str(e)) from None
        known = self._samplers.get((model, pid))
        if known is None or known.saved is not saved:
            script = Script("chat-" + secrets.token_hex(6), "Chat", {}, pid)
            base_model = saved.run.base_model if saved is not None else model
            known = Sampler(script.id, script, base_model, saved=saved)
            known.path = saved.path if saved is not None else None
            self._samplers[model, pid] = known
        return known

    async def answer(self, q: Question, number: int = 0) -> AsyncIterator[Answer]:
        """The whole answer so far, again and again until it's ``done``."""
        sampler = self.sampler(q.model, q.pid)
        tokenizer = await self.tokenizer(sampler.base_model)
        prompt = await asyncio.to_thread(_prompt, tokenizer, q)
        so_far = Answer()
        size = FIRST_PIECE if q.stream else MAX_NEW_TOKENS
        for piece in itertools.count():
            how = dict(q.how)
            if how.get("seed") is not None:
                how["seed"] += 1000 * number + piece
            left = q.most - len(so_far.tokens)
            params = types.SamplingParams(
                max_tokens=min(size, left, MAX_NEW_TOKENS), stop=q.stops or None, **how
            )
            ask = types.Ask(prompt=prompt + so_far.tokens, sampling_params=params)
            (found,) = (await self._ask(sampler, ask)).sequences
            so_far.tokens += found.tokens
            text = tokenizer.decode(so_far.tokens, skip_special_tokens=True)
            at = [(text.find(stop), stop) for stop in q.stops if stop in text]
            if at:
                cut, so_far.stopped_by = min(at)
                text = text[:cut]
            so_far.ended = bool(at) or found.stop_reason == "stop"
            so_far.done = so_far.ended or len(so_far.tokens) >= q.most
            so_far.thought, so_far.text = parts_of(text if so_far.done else _sure(text, q.stops))
            yield so_far
            if so_far.done:
                return
            size *= 2

    async def _ask(self, sampler: Sampler, ask: types.Ask) -> types.SampleResponse:
        asking = asyncio.create_task(self.runs.sample(sampler, ask))
        waited = 0.0
        try:
            while True:
                began = time.monotonic()
                done, _ = await asyncio.wait([asking], timeout=1.0)
                if done:
                    return asking.result()
                why = sampler.at.waits_for if sampler.at is not None else None
                waited = waited + time.monotonic() - began if why else 0.0
                if waited >= NO_MAC_S:
                    raise NoMac(why)
        finally:
            asking.cancel()


def _prompt(tokenizer: Any, q: Question) -> list[int]:
    try:
        return _render(tokenizer, q.messages, True, q.template)
    except Exception as e:  # each model's format has its own rules, and says which one was broken
        raise Refused(f"The model's chat format can't take these messages: {e}") from None


def _sure(text: str, stops: list[str]) -> str:
    """Without an end that may still change: half a letter, or the beginning of a stop."""
    text = text.rstrip("\ufffd").rstrip()
    longest = max((len(stop) for stop in stops), default=0)
    for size in range(min(longest, len(text)), 0, -1):
        if any(stop.startswith(text[-size:]) for stop in stops):
            return text[:-size]
    return text


def calls_in(text: str) -> tuple[str, list[dict[str, Any]]]:
    """Which tools it wants to use, as most open models write it."""
    found = []
    for match in _CALL.finditer(text):
        try:
            call = json.loads(match[1])
            what = {"name": call["name"], "arguments": json.dumps(call.get("arguments") or {})}
        except (ValueError, KeyError, TypeError):
            return text, []
        id_ = "call_" + secrets.token_hex(8)
        found.append({"id": id_, "type": "function", "function": what})
    return (_CALL.sub("", text).strip(), found) if found else (text, [])


# The two interfaces


def openai_choice(q: Question, i: int, a: Answer) -> dict[str, Any]:
    text, calls = calls_in(a.text) if q.template.get("tools") else (a.text, [])
    message: dict[str, Any] = {"role": "assistant", "content": text}
    if a.thought:
        message["reasoning_content"] = a.thought
    if calls:
        message |= {"content": text or None, "tool_calls": calls}
    why = "tool_calls" if calls else "stop" if a.ended else "length"
    return {"index": i, "message": message, "finish_reason": why, "logprobs": None}


def usage(prompt: int, written: int) -> dict[str, int]:
    return {
        "prompt_tokens": prompt,
        "completion_tokens": written,
        "total_tokens": prompt + written,
    }


def sse(data: Any, event: str | None = None) -> str:
    start = f"event: {event}\n" if event else ""
    return f"{start}data: {data if isinstance(data, str) else json.dumps(data)}\n\n"


def _new(before: str, now: str) -> str:
    return now[len(before) :] if now.startswith(before) else ""


def routes(runs: Runs, chat: Chat | None = None) -> APIRouter:
    api, chat = APIRouter(prefix="/v1"), chat or Chat(runs)

    async def whole(q: Question) -> list[Answer]:
        async def one(number: int) -> Answer:
            async for answer in chat.answer(q, number):
                last = answer
            return last

        return list(await asyncio.gather(*(one(i) for i in range(q.count))))

    async def size_of_prompt(q: Question) -> int:
        tokenizer = await chat.tokenizer(chat.sampler(q.model).base_model)
        return len(await asyncio.to_thread(_prompt, tokenizer, q))

    @api.get("/models")
    async def models_there():
        saved = [s for s in runs.saved.values() if s.there]
        names = [m.name for m in models.MODELS] + [s.path for s in saved]
        made = {s.path: int(s.time.timestamp()) for s in saved}
        about = {"object": "model", "owned_by": "you"}
        return {
            "object": "list",
            "data": [{"id": name, "created": made.get(name, 0), **about} for name in names],
        }

    @api.post("/chat/completions")
    async def chat_completions(request: Request):
        try:
            q = from_openai(await request.json())
            asker = request.headers.get("postlab-asker", "")
            q.pid = int(asker) if asker.isdecimal() else None
            about = {
                "id": "chatcmpl-" + secrets.token_hex(12),
                "created": int(time.time()),
                "model": q.model,
            }
            prompt = await size_of_prompt(q)
            if q.stream:
                pieces = chat.answer(q)
                first = await anext(pieces)  # what's wrong is said at once, and not in the stream
                return _stream(openai_pieces(q, about, prompt, first, pieces))
            answers = await whole(q)
        except Exception as e:
            return JSONResponse(*_openai_error(e), headers={"x-should-retry": "false"})
        return {
            **about,
            "object": "chat.completion",
            "choices": [openai_choice(q, i, a) for i, a in enumerate(answers)],
            "usage": usage(prompt, sum(len(a.tokens) for a in answers)),
        }

    async def openai_pieces(
        q: Question, about: dict[str, Any], prompt: int, first: Answer, rest: AsyncIterator[Answer]
    ) -> AsyncIterator[str]:
        def chunk(delta: dict[str, Any], why: str | None = None, **more: Any) -> str:
            choice = {"index": 0, "delta": delta, "finish_reason": why, "logprobs": None}
            return sse({**about, "object": "chat.completion.chunk", "choices": [choice], **more})

        thought, text = "", ""
        yield chunk({"role": "assistant", "content": ""})
        try:
            async for a in _with(first, rest):
                message = openai_choice(q, 0, a)["message"]
                now, thinks = message["content"] or "", message.get("reasoning_content", "")
                if q.template.get("tools") and not a.done:
                    now = ""  # it may turn out to be a call
                if new := _new(thought, thinks):
                    yield chunk({"reasoning_content": new})
                    thought = thinks
                if new := _new(text, now):
                    yield chunk({"content": new})
                    text = now
                if a.done:
                    choice = openai_choice(q, 0, a)
                    if calls := message.get("tool_calls"):
                        calls = [{"index": i, **c} for i, c in enumerate(calls)]
                        yield chunk({"tool_calls": calls})
                    yield chunk({}, choice["finish_reason"], usage=usage(prompt, len(a.tokens)))
        except Exception as e:
            yield sse(_openai_error(e)[0])
        yield sse("[DONE]")

    @api.post("/messages")
    async def messages(request: Request):
        try:
            q = from_anthropic(await request.json())
            about = {
                "id": "msg_" + secrets.token_hex(12),
                "type": "message",
                "role": "assistant",
                "model": q.model,
            }
            prompt = await size_of_prompt(q)
            if q.stream:
                pieces = chat.answer(q)
                first = await anext(pieces)
                return _stream(anthropic_pieces(about, prompt, first, pieces))
            (a,) = await whole(q)
        except Exception as e:
            return JSONResponse(*_anthropic_error(e), headers={"x-should-retry": "false"})
        content = (
            [{"type": "thinking", "thinking": a.thought, "signature": ""}] if a.thought else []
        )
        return {
            **about,
            "content": [*content, {"type": "text", "text": a.text}],
            **_why(a),
            "usage": {"input_tokens": prompt, "output_tokens": len(a.tokens)},
        }

    async def anthropic_pieces(
        about: dict[str, Any], prompt: int, first: Answer, rest: AsyncIterator[Answer]
    ) -> AsyncIterator[str]:
        def event(kind: str, **more: Any) -> str:
            return sse({"type": kind, **more}, kind)

        empty = {"content": [], "stop_reason": None, "stop_sequence": None}
        used = {"input_tokens": prompt, "output_tokens": 0}
        yield event("message_start", message={**about, **empty, "usage": used})
        blocks = (
            ("thinking", "thinking_delta", {"thinking": "", "signature": ""}),
            ("text", "text_delta", {"text": ""}),
        )
        index, open_, had = -1, None, {"thinking": "", "text": ""}
        try:
            async for a in _with(first, rest):
                for (kind, delta, start), now in zip(blocks, (a.thought, a.text), strict=True):
                    new = _new(had[kind], now)
                    if not new and not (kind == "text" and a.done and open_ != "text"):
                        continue
                    if open_ != kind:
                        if open_:
                            yield event("content_block_stop", index=index)
                        index, open_ = index + 1, kind
                        block = {"type": kind, **start}
                        yield event("content_block_start", index=index, content_block=block)
                    if new:
                        piece = {"type": delta, kind: new}
                        yield event("content_block_delta", index=index, delta=piece)
                        had[kind] = now
                if a.done:
                    yield event("content_block_stop", index=index)
                    used = {"output_tokens": len(a.tokens)}
                    yield event("message_delta", delta=_why(a), usage=used)
            yield event("message_stop")
        except Exception as e:
            yield sse(_anthropic_error(e)[0], "error")

    return api


async def _with(first: Answer, rest: AsyncIterator[Answer]) -> AsyncIterator[Answer]:
    yield first
    async for one in rest:
        yield one


def _stream(pieces: AsyncIterator[str]) -> StreamingResponse:
    return StreamingResponse(pieces, media_type="text/event-stream")


def _why(a: Answer) -> dict[str, Any]:
    if a.stopped_by is not None:
        return {"stop_reason": "stop_sequence", "stop_sequence": a.stopped_by}
    return {"stop_reason": "end_turn" if a.ended else "max_tokens", "stop_sequence": None}


def _said(e: Exception) -> tuple[str, int]:
    from postlab.gateway.api import in_words

    if isinstance(e, NoMac):
        return f"No Mac can answer now: {e}", 503
    if isinstance(e, ValueError | KeyError) and not isinstance(e, Refused | APIError):
        return f"This can't be read: {in_short(e)}", 400
    return in_words(e), 400


def _openai_error(e: Exception) -> tuple[dict[str, Any], int]:
    why, status = _said(e)
    kind = "invalid_request_error" if status == 400 else "server_error"
    return {"error": {"message": why, "type": kind, "param": None, "code": None}}, status


def _anthropic_error(e: Exception) -> tuple[dict[str, Any], int]:
    why, status = _said(e)
    kind = "invalid_request_error" if status == 400 else "overloaded_error"
    return {"type": "error", "error": {"type": kind, "message": why}}, status
