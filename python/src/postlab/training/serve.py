"""An endpoint's own process: chat completions on localhost, for one model.

    python -m postlab.training.serve <the endpoint's folder>

``Endpoint.launch()`` starts it. PostLab's gateway answers (``gateway/chat.py``). This only knows
which model it is, and gives the Mac back when it's stopped.
"""

from __future__ import annotations

import hmac
import json
import os
import signal
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import httpx

from postlab import _connect

MAX_BODY = 4 << 20
ANSWERS = "/v1/chat/completions"
PATIENCE = httpx.Timeout(None, connect=10)  # an answer may be long, and PostLab says what's wrong


class Asker:
    def __init__(self, about: dict[str, Any]):
        self.name = about["model_name"]
        # A checkpoint's weights to go on from are beside the same ones to ask.
        path = (about["path"] or "").replace("/weights/", "/sampler_weights/")
        self.model = path.replace("postlab://", "tinker://") or self.name
        self.client = httpx.Client(timeout=PATIENCE)

    def ask(self, body: dict[str, Any]) -> Any:
        """The gateway's answer, to be read in pieces."""
        if body.get("model") not in (None, self.name):
            raise ValueError(f"This endpoint is {self.name}, not {body['model']}.")
        url, key = _connect.find()
        # The Mac is free again as soon as this process is gone.
        headers = {"Authorization": f"Bearer {key}", "PostLab-Asker": str(os.getpid())}
        body = {**body, "model": self.model}
        return self.client.stream("POST", f"{url.rstrip('/')}{ANSWERS}", json=body, headers=headers)


def handler(asker: Asker, key: str | None) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self) -> None:
            if self.path != "/v1/models":
                return self.answer(404, error(f"There's only /v1/models and {ANSWERS}."))
            if self.may_ask():  # an answer means that a Mac has it
                self.do({"messages": [{"role": "user", "content": "Hi"}], "max_tokens": 1}, True)

        def do_POST(self) -> None:
            size = int(self.headers.get("Content-Length") or 0)
            if size > MAX_BODY:
                self.close_connection = True
                return self.answer(413, error("Too long."))
            body = self.rfile.read(size)
            if self.path != ANSWERS:
                return self.answer(404, error(f"There's only /v1/models and {ANSWERS}."))
            if self.may_ask():
                try:
                    self.do(json.loads(body))
                except (ValueError, AttributeError) as e:
                    self.answer(400, error(str(e)))

        def do(self, body: dict[str, Any], only_whether: bool = False) -> None:
            try:
                with asker.ask(body) as r:
                    if r.headers.get("content-type", "").startswith("text/event-stream"):
                        return self.stream(r)
                    found = r.read()
            except (httpx.TransportError, _connect.PostLabError):
                return self.answer(502, error("PostLab isn't answering. Is it open?"))
            if r.status_code != 200:
                return self.answer(r.status_code, found)
            if only_whether:
                models = [{"id": asker.name, "object": "model"}]
                return self.answer(200, {"object": "list", "data": models})
            self.answer(200, {**json.loads(found), "model": asker.name})

        def stream(self, r: httpx.Response) -> None:
            self.close_connection = True  # its end is the end of the answer
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for piece in r.iter_raw():
                self.wfile.write(piece)
                self.wfile.flush()

        def may_ask(self) -> bool:
            """Web pages can reach localhost too."""
            port = self.server.server_address[1]
            here = self.headers.get("Host") in (f"127.0.0.1:{port}", f"localhost:{port}")
            if not here or self.headers.get("Origin") or self.headers.get("Sec-Fetch-Site"):
                self.answer(403, error("Only programs on this Mac may ask."))
                return False
            given = self.headers.get("Authorization") or ""
            if key is not None and not hmac.compare_digest(
                given.encode(), f"Bearer {key}".encode()
            ):
                self.answer(401, error("Wrong key."))
                return False
            return True

        def answer(self, status: int, content: dict[str, Any] | bytes) -> None:
            data = content if isinstance(content, bytes) else json.dumps(content).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_: Any) -> None:
            pass

    return Handler


def error(message: str) -> dict[str, Any]:
    return {"error": {"message": message, "type": "invalid_request_error"}}


def main(folder: Path) -> int:
    about = json.loads((folder / "settings.json").read_text())
    key = _connect.find()[1] if about["requires_proxy_auth"] else None
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler(Asker(about), key))
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    fresh = folder / "url.tmp"
    fresh.write_text(f"http://127.0.0.1:{server.server_address[1]}")
    os.replace(fresh, folder / "url")
    server.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1])))
