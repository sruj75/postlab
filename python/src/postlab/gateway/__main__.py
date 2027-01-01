"""The gateway (SPEC-gateway): Tinker's API on this Mac, for scripts that train on others.

    python -m postlab.gateway --jobs DIR [--port 8791] [--parent-pid N]

Reads one JSON command per stdin line, and listens once it has the scripts' key:
``{"cmd":"key","key":"tml-…"}``, also later, for a new one.
``{"cmd":"macs","version","new","macs":[…],"own","own_for":[…]}`` says which Macs there are
(``Macs`` in network/pick.py), again whenever that changes. ``{"cmd":"stop","id":"<job>"}`` stops a
run.

Writes ``{"event":"ready","port"}``, ``{"event":"run","id"}`` when a run's ``job.json`` changed, and
``{"event":"progress","id","progress":{…}}`` for each line of its ``progress.jsonl``. When stdin
closes it ends the run, frees the Mac, and exits.

Keys only come in here: never in arguments, files or what's written.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import threading
from pathlib import Path
from typing import Annotated, Any, Literal

import uvicorn
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from postlab._bind import bind
from postlab._parent import watch_parent
from postlab.gateway.api import create_app
from postlab.network import Macs, Network
from postlab.runs.runs import Runs


class _Command(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Key(_Command):
    cmd: Literal["key"]
    key: str = Field(pattern=r"^tml-[\x21-\x7e]{16,}$")


class WhichMacs(Macs):
    cmd: Literal["macs"]


class Stop(_Command):
    cmd: Literal["stop"]
    id: str


Command = TypeAdapter(Annotated[Key | WhichMacs | Stop, Field(discriminator="cmd")])


def say(**event: Any) -> None:
    sys.stdout.write(json.dumps(event, separators=(",", ":")) + "\n")
    sys.stdout.flush()


class Helper:
    def __init__(self, jobs: Path):
        self.network = Network(jobs.with_name("speeds.json"))
        self.runs = Runs(self.network, jobs, say)
        self.key = ""
        self.has_key = asyncio.Event()
        self.quitting = asyncio.Event()

    def handle(self, line: str) -> None:
        try:
            command = Command.validate_json(line)
        except ValidationError as e:  # not the line itself: a key may be in it
            print(f"bad command: {e.errors()[0]['msg']}", file=sys.stderr, flush=True)
            return
        if isinstance(command, Key):
            self.key = command.key
            self.has_key.set()
        elif isinstance(command, WhichMacs):
            self.network.hear(command)
        else:
            self.runs.stop(command.id)

    def quit(self) -> None:
        self.quitting.set()
        self.has_key.set()
        self.network.quit()

    def read(self, loop: asyncio.AbstractEventLoop) -> None:
        for line in sys.stdin:
            if line.strip():
                loop.call_soon_threadsafe(self.handle, line)
        loop.call_soon_threadsafe(self.quit)


async def serve(jobs: Path, port: int) -> None:
    sock = bind("127.0.0.1", port)
    helper = Helper(jobs)
    reader = threading.Thread(target=helper.read, args=(asyncio.get_running_loop(),), daemon=True)
    reader.start()
    await helper.has_key.wait()
    if helper.quitting.is_set():
        return
    app = create_app(lambda: helper.key, helper.runs)
    config = uvicorn.Config(app, log_level="warning", access_log=False)
    server = uvicorn.Server(config)
    serving = asyncio.create_task(server.serve(sockets=[sock]))
    while not server.started and not serving.done():
        await asyncio.sleep(0.01)
    say(event="ready", port=sock.getsockname()[1])
    quitting = asyncio.create_task(helper.quitting.wait())
    await asyncio.wait([serving, quitting], return_when=asyncio.FIRST_COMPLETED)
    await helper.runs.close()
    server.should_exit = server.force_exit = True
    await serving


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m postlab.gateway")
    ap.add_argument("--jobs", type=Path, required=True)
    ap.add_argument("--port", type=int, default=8791)
    ap.add_argument("--parent-pid", type=int)
    args = ap.parse_args(argv)
    if args.parent_pid is not None:
        watch_parent(args.parent_pid)
    asyncio.run(serve(args.jobs, args.port))
    return 0


if __name__ == "__main__":
    sys.exit(main())
