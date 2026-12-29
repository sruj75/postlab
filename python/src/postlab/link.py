"""The app's side of the network (SPEC-connections: From Mac to Mac). Runs as long as PostLab does.

    python -m postlab.link [--identity-file <path>] [--relay public] [--parent-pid N]

Reads one JSON command per stdin line until that closes, and writes one JSON event per stdout line.

Everybody we know (``net/peers.py``):

    peers   macs: {"<id>": []}             all of them; whoever isn't on it is cut off
    say     id, state: {…} or null         what this one is told about this Mac
    send    id, n, sealed                  a message, if it's there
    took    id, n, how                     what became of one of theirs: saved, ended,
                                           used (somebody else did) or later
    sleep · wake                           goodbye to everybody, then ``asleep`` · back

    listening id                           once, when others can reach us, with our own ID
    peer    id, there, kind, rtt_ms        connected ("direct" or "relay"), or gone
    state   id, state                      how it's doing
    message id, n, sealed                  one of theirs
    took    id, n, how                     what became of ours

Strangers:

    ask     id, n, sealed, slowly          leave a message with somebody who may not know us;
                                           answered with ``took``, whenever they're there
    stop    n                              no longer
    answer  n, how                         what became of a stranger's

    stranger n, id, sealed                 somebody who isn't known left a message

And for runs, one localhost port per host (SPEC-network): ``open`` with ``id`` and ``port``, and
``close`` with ``id``. They're answered with ``link_open`` (``id``, ``port``), ``link_closed`` and
``link_error`` (``id``, ``message``), and followed by ``path`` (``id``, ``kind``, ``rtt_ms``)
whenever that changes. A command that makes no sense is a ``link_error`` without an ``id``.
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
from postlab.net import endpoint, peers
from postlab.net.dial import Dialer

EndpointId = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


How = Literal["saved", "ended", "used", "later"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Peers(Strict):
    cmd: Literal["peers"]
    macs: dict[EndpointId, list[str]]  # addresses only for tests with the relay off


class Say(Strict):
    cmd: Literal["say"]
    id: EndpointId
    state: dict[str, Any] | None


class Send(Strict):
    cmd: Literal["send"]
    id: EndpointId
    n: int
    sealed: str


class Took(Strict):
    cmd: Literal["took"]
    id: EndpointId
    n: int
    how: How


class Ask(Strict):
    cmd: Literal["ask"]
    id: EndpointId
    n: int
    sealed: str
    slowly: bool = False
    addresses: list[str] = []


class Stop(Strict):
    cmd: Literal["stop"]
    n: int


class Answer(Strict):
    cmd: Literal["answer"]
    n: int
    how: How


class Sleep(Strict):
    cmd: Literal["sleep"]


class Wake(Strict):
    cmd: Literal["wake"]


class Open(Strict):
    cmd: Literal["open"]
    id: EndpointId
    port: int = Field(default=0, ge=0, le=65535)
    addresses: list[str] = []  # only for tests with the relay off


class Close(Strict):
    cmd: Literal["close"]
    id: EndpointId


Any_ = Peers | Say | Send | Took | Ask | Stop | Answer | Sleep | Wake | Open | Close
Command = TypeAdapter(Annotated[Any_, Field(discriminator="cmd")])


def say(**event: Any) -> None:
    # One write per line: paths are reported from the network thread.
    sys.stdout.write(json.dumps(event, separators=(",", ":")) + "\n")
    sys.stdout.flush()


async def tell(net: peers.Peers, command: Any_) -> None:
    match command:
        case Peers(macs=macs):
            net.know(macs)
        case Say(id=mac, state=state):
            net.say(mac, state)
        case Send(id=mac, n=n, sealed=sealed):
            net.send(mac, n, sealed)
        case Took(id=mac, n=n, how=how):
            net.took(mac, n, how)
        case Ask(id=mac, n=n, sealed=sealed, slowly=slowly, addresses=addresses):
            net.ask(mac, n, sealed, addresses, slowly)
        case Stop(n=n):
            net.stop_asking(n)
        case Answer(n=n, how=how):
            net.answer(n, how)
        case Sleep():
            await net.sleep()
            say(event="asleep")
        case Wake():
            await net.wake()


def handle(dialer: Dialer, net: peers.Peers, line: str) -> None:
    try:
        command = Command.validate_json(line)
    except ValidationError as e:
        return say(event="link_error", id=None, message=f"bad command: {e.errors()[0]['msg']}")
    if not isinstance(command, Open | Close):
        return endpoint.run(tell(net, command)).result()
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
    ap.add_argument("--bind", help="a fixed address, for tests with the relay off")
    ap.add_argument("--parent-pid", type=int)
    args = ap.parse_args(argv)
    identity = read_identity(args.identity_file) if args.identity_file else None
    if args.parent_pid is not None:
        watch_parent(args.parent_pid)
    endpoint.allow_many_files()
    on_path = lambda **path: say(event="path", **path)  # noqa: E731
    dialer = Dialer(args.relay, on_path, identity=identity, alpns=peers.ALPNS, at=args.bind)
    net = peers.Peers(dialer, say)
    endpoint.run(net.run())
    for line in sys.stdin:
        if line.strip():
            handle(dialer, net, line)
    endpoint.run(net.close()).result(5)
    endpoint.run(dialer.shutdown()).result(5)
    return 0


if __name__ == "__main__":
    sys.exit(main())
