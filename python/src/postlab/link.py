"""The app's way to paired hosts (SPEC-network): one localhost port per host, over iroh.

    python -m postlab.link [--identity-file <path>] [--relay public] [--parent-pid N]

Reads one JSON command per stdin line:
``{"cmd":"open","id":"<endpoint id>","port":0}`` and ``{"cmd":"close","id":"<endpoint id>"}``.
Writes ``{"event":"link_open","id","port"}``, ``{"event":"link_closed","id"}``,
``{"event":"link_error","id","message"}``, and whenever it changes
``{"event":"path","id","kind":"direct"|"relay"|"none","rtt_ms"}``. Runs until stdin closes.
It never sees a pairing key: that's in the HTTP requests passing through.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from postlab._keys import read_identity
from postlab._parent import watch_parent
from postlab.net import endpoint
from postlab.net.dial import Dialer

EndpointId = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class Open(BaseModel):
    model_config = ConfigDict(extra="forbid")
    cmd: Literal["open"]
    id: EndpointId
    port: int = Field(default=0, ge=0, le=65535)
    addresses: list[str] = []  # only for tests with the relay off


class Close(BaseModel):
    model_config = ConfigDict(extra="forbid")
    cmd: Literal["close"]
    id: EndpointId


Command = TypeAdapter(Annotated[Open | Close, Field(discriminator="cmd")])


def say(**event: Any) -> None:
    # One write per line: paths are reported from the network thread.
    sys.stdout.write(json.dumps(event, separators=(",", ":")) + "\n")
    sys.stdout.flush()


def handle(dialer: Dialer, line: str) -> None:
    try:
        command = Command.validate_json(line)
    except ValidationError as e:
        return say(event="link_error", id=None, message=f"bad command: {e.errors()[0]['msg']}")
    if isinstance(command, Close):
        endpoint.run(dialer.close(command.id)).result()
        return say(event="link_closed", id=command.id)
    try:
        opened = dialer.open(command.id, command.port, command.addresses)
        port = endpoint.run(opened).result()
    except OSError as e:
        return say(event="link_error", id=command.id, message=f"port {command.port}: {e.strerror}")
    return say(event="link_open", id=command.id, port=port)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m postlab.link")
    ap.add_argument("--identity-file", type=Path, help="what hosts know this Mac by")
    ap.add_argument("--relay", default="public", help='"public", "off", or relay URLs')
    ap.add_argument("--parent-pid", type=int)
    args = ap.parse_args(argv)
    identity = read_identity(args.identity_file) if args.identity_file else None
    if args.parent_pid is not None:
        watch_parent(args.parent_pid)
    endpoint.allow_many_files()
    on_path = lambda **path: say(event="path", **path)  # noqa: E731
    dialer = Dialer(relay=args.relay, on_path=on_path, identity=identity)
    for line in sys.stdin:
        if line.strip():
            handle(dialer, line)
    endpoint.run(dialer.shutdown()).result(5)
    return 0


if __name__ == "__main__":
    sys.exit(main())
