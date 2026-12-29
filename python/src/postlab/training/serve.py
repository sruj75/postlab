"""An endpoint's own process: OpenAI's chat completions on localhost, answered on another Mac.

    python -m postlab.training.serve <the endpoint's folder>

``Endpoint.launch()`` starts it. The Mac is only taken when a question comes, and given back after
a few minutes without one.
"""

from __future__ import annotations

import contextlib
import hmac
import json
import os
import signal
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import tinker

from postlab import _connect
from postlab._own_code import ServiceClient
from postlab.recipes.sl_basic import _render
from postlab.training.asking import in_words, tokenizer_for

IDLE_S = 5 * 60.0
ENDING_S = 20.0
MAX_BODY = 4 << 20
MOST_TOKENS = 1024  # what one answer can have, for now
KNOWN = {
    "chat_template_kwargs",
    "max_completion_tokens",
    "max_tokens",
    "messages",
    "model",
    "n",
    "seed",
    "stop",
    "stream",
    "temperature",
    "tools",
    "top_p",
    "user",
}


class No(Exception):
    pass


class Model:
    """The model on the other Mac, while it has it."""

    def __init__(self, about: dict[str, Any], name: str, tokenizer: Any = None):
        self.about, self.name = about, name
        self.tokenizer = tokenizer or tokenizer_for(about["model_name"], about["revision"])
        self.service: tinker.ServiceClient | None = None
        self.sampler: tinker.SamplingClient | None = None
        self.lock = threading.Lock()
        self.asked, self.asking = time.monotonic(), 0

    def open(self) -> tinker.SamplingClient:
        with self.lock:
            self.asked = time.monotonic()
            if self.sampler is None:
                self._let_go()
                service = self.service = ServiceClient(display_name=f"Endpoint {self.name}")
                model, path = self.about["model_name"], self.about["path"]
                # A Mac is only had by training, for now. This run never takes a step.
                if path is None:
                    service.create_lora_training_client(model, rank=1).result()
                    self.sampler = service.create_sampling_client(base_model=model)
                else:
                    service.create_training_client_from_state(path, model).result()
                    path = path.replace("/weights/", "/sampler_weights/").replace(
                        "postlab://", "tinker://"
                    )
                    self.sampler = service.create_sampling_client(model_path=path)
            return self.sampler

    def sample(self, prompt: list[int], count: int, params: tinker.SamplingParams) -> Any:
        self.asking += 1
        try:
            for again in (True, False):
                sampler = self.open()
                try:
                    return sampler.sample(
                        tinker.ModelInput.from_ints(prompt), count, params
                    ).result()
                except tinker.TinkerError:
                    with self.lock:
                        self.sampler = None if self.sampler is sampler else self.sampler
                    if not again:
                        raise
        finally:
            self.asked = time.monotonic()
            self.asking -= 1

    def _let_go(self) -> None:
        service, self.service, self.sampler = self.service, None, None
        if service is not None:
            with contextlib.suppress(tinker.TinkerError, TimeoutError):
                service.close("success").result(timeout=ENDING_S)

    def let_go(self) -> None:
        with self.lock:
            self._let_go()

    def watch(self) -> None:
        while True:
            time.sleep(min(1.0, IDLE_S))
            if self.service and not self.asking and time.monotonic() - self.asked > IDLE_S:
                self.let_go()

    def chat(self, body: dict[str, Any]) -> dict[str, Any]:
        if unknown := sorted(set(body) - KNOWN):
            raise No(f"PostLab doesn't support {', '.join(unknown)} here yet.")
        if body.get("stream"):
            raise No("PostLab doesn't support stream here yet.")
        if body.get("model") not in (None, self.about["model_name"]):
            raise No(f"This endpoint is {self.about['model_name']}, not {body['model']}.")
        if not isinstance(body.get("messages"), list) or not body["messages"]:
            raise No("messages must be a list with at least one message.")
        most = body.get("max_completion_tokens") or body.get("max_tokens") or MOST_TOKENS
        if most > MOST_TOKENS:
            raise No(f"An answer can have up to {MOST_TOKENS:,} tokens for now.")
        template = {**(body.get("chat_template_kwargs") or {})}
        if body.get("tools"):
            template["tools"] = body["tools"]
        prompt = _render(self.tokenizer, body["messages"], True, template)
        params = tinker.SamplingParams(
            max_tokens=most,
            temperature=_or(body.get("temperature"), 1.0),
            top_p=_or(body.get("top_p"), 1.0),
            seed=body.get("seed"),
            stop=body.get("stop"),
        )
        answers = self.sample(prompt, body.get("n") or 1, params).sequences
        written = sum(len(a.tokens) for a in answers)
        return {
            "id": f"chatcmpl-{time.time_ns():x}",
            "object": "chat.completion",
            "created": int(time.time()),
            "model": self.about["model_name"],
            "choices": [
                {
                    "index": i,
                    "message": message(self.tokenizer.decode(a.tokens, skip_special_tokens=True)),
                    "finish_reason": str(a.stop_reason),
                }
                for i, a in enumerate(answers)
            ],
            "usage": {
                "prompt_tokens": len(prompt),
                "completion_tokens": written,
                "total_tokens": len(prompt) + written,
            },
        }


def message(text: str) -> dict[str, str]:
    """What it thought before it answered is apart, as other servers have it. After training on
    plain answers that's often there, and empty."""
    thought, content = "", text
    if text.lstrip().startswith("<think>"):
        thought, _, content = text.lstrip().removeprefix("<think>").partition("</think>")
    found = {"role": "assistant", "content": content.lstrip() if content != text else text}
    return found | ({"reasoning_content": thought.strip()} if thought.strip() else {})


def _or(value: Any, usual: Any) -> Any:
    return usual if value is None else value


def handler(model: Model, key: str | None) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self) -> None:
            if self.path != "/v1/models":
                return self.answer(404, error("There's only /v1/models and /v1/chat/completions."))
            self.do(lambda: models_of(model))

        def do_POST(self) -> None:
            size = int(self.headers.get("Content-Length") or 0)
            if size > MAX_BODY:
                self.close_connection = True
                return self.answer(413, error("Too long."))
            body = self.rfile.read(size)
            if self.path != "/v1/chat/completions":
                return self.answer(404, error("There's only /v1/models and /v1/chat/completions."))
            self.do(lambda: model.chat(json.loads(body)))

        def do(self, work: Any) -> None:
            if why := self.refused():
                return self.answer(*why)
            try:
                self.answer(200, work())
            except tinker.TinkerError as e:
                self.answer(400, error(in_words(e)))
            except Exception as e:  # what was asked is wrong: the chat format says how
                self.answer(400, error(str(e) or type(e).__name__))

        def refused(self) -> tuple[int, dict] | None:
            """Web pages can reach localhost too."""
            port = self.server.server_address[1]
            here = self.headers.get("Host") in (f"127.0.0.1:{port}", f"localhost:{port}")
            if not here or self.headers.get("Origin") or self.headers.get("Sec-Fetch-Site"):
                return 403, error("Only programs on this Mac may ask.")
            given = self.headers.get("Authorization") or ""
            if key is not None and not hmac.compare_digest(
                given.encode(), f"Bearer {key}".encode()
            ):
                return 401, error("Wrong key.")
            return None

        def answer(self, status: int, content: dict[str, Any]) -> None:
            data = json.dumps(content).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_: Any) -> None:
            pass

    return Handler


def models_of(model: Model) -> dict[str, Any]:
    model.open()  # so an answer means that a Mac has it
    return {"object": "list", "data": [{"id": model.about["model_name"], "object": "model"}]}


def error(message: str) -> dict[str, Any]:
    return {"error": {"message": message, "type": "invalid_request_error"}}


def main(folder: Path) -> int:
    about = json.loads((folder / "settings.json").read_text())
    model = Model(about, folder.name)
    key = _connect.find()[1] if about["requires_proxy_auth"] else None
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler(model, key))
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    threading.Thread(target=model.watch, daemon=True).start()
    fresh = folder / "url.tmp"
    fresh.write_text(f"http://127.0.0.1:{server.server_address[1]}")
    os.replace(fresh, folder / "url")
    try:
        server.serve_forever()
    finally:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        model.let_go()
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1])))
