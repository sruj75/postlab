"""The gateway (SPEC-gateway): Tinker's API on this Mac, for scripts that train on others.

    python -m postlab.gateway --jobs DIR [--port 8791] [--parent-pid N]

Reads one JSON command per stdin line, and listens once it has the scripts' key:
``{"cmd":"key","key":"tml-…"}``, also later, for a new one. ``{"cmd":"use","ask":1,"url",
"key","id","name"}`` or ``{"cmd":"none","ask":1,"why","room_gb","wait"}`` answers ``need_mac``
(``wait``: one may get free, so the run asks again in a moment), and
``{"cmd":"room","ask":1,"rooms_gb":[…]}`` answers ``room``: the biggest model that each Mac online
now takes. ``{"cmd":"macs","version","new","macs":[…],"own","own_for":[…]}`` says which Macs there
are (``Macs`` in network/pick.py), again whenever that changes. ``{"cmd":"stop","id":"<job>"}``
stops a run.

Writes ``{"event":"ready","port"}``, and ``{"event":"need_mac","ask":1,"id":"<job>","name",
"base_model","only":"<endpoint id>"|null,"refused":"<code>"|null,"taken":[…],"not_on":[…]}``:
``only`` is the one Mac that has the saved state, ``refused`` what the last one said, ``taken`` the
Macs with other runs of this user, and ``not_on`` those that this run was sent away from.
``{"event":"room","ask":1}`` when a
script wants to know which models there are, or how long a text may be.
``{"event":"run","id"}`` when a run's
``job.json`` changed, and ``{"event":"progress","id","progress":{…}}`` for each line of its
``progress.jsonl``. When stdin closes it ends the run, frees the Mac, and exits.

Keys only come in here: never in arguments, files or what's written.
"""

from __future__ import annotations

import argparse
import asyncio
import itertools
import json
import sys
import threading
from pathlib import Path
from typing import Annotated, Any, Literal

import uvicorn
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from postlab import models
from postlab._bind import bind
from postlab._parent import watch_parent
from postlab._refused import Refused
from postlab.gateway.api import create_app
from postlab.network import Macs
from postlab.network.place import Facts, Place
from postlab.network.plan import Plan
from postlab.network.sharing import Candidate, NotAll, could_hold, split
from postlab.network.team import Hand
from postlab.runs.run import Run
from postlab.runs.runs import NeedsOwnMac, NoMacNow, Runs, SomebodyWasFaster


class _Command(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Key(_Command):
    cmd: Literal["key"]
    key: str = Field(pattern=r"^tml-[\x21-\x7e]{16,}$")


class Use(_Command):
    cmd: Literal["use"]
    ask: int
    url: str
    key: str
    id: str
    name: str
    facts: Facts = Facts()

    def place(self) -> Place:
        return Place(self.url, self.key, self.name, self.id, self.facts)


class Part(BaseModel):
    """A Mac that could hold some layers of a model."""

    url: str
    key: str
    id: str
    name: str
    facts: Facts
    free: bool


class NoMac(_Command):
    cmd: Literal["none"]
    ask: int
    why: str
    room_gb: float
    wait: bool = False
    together: list[Part] = []
    own: Part | None = None  # the user's Mac, if it could hold some too
    own_allowed: bool = False  # and they said that it may


class Room(_Command):
    cmd: Literal["room"]
    ask: int
    rooms_gb: list[float]


class WhichMacs(Macs):
    cmd: Literal["macs"]


class Stop(_Command):
    cmd: Literal["stop"]
    id: str


Command = TypeAdapter(
    Annotated[Key | Use | NoMac | Room | WhichMacs | Stop, Field(discriminator="cmd")]
)


def say(**event: Any) -> None:
    sys.stdout.write(json.dumps(event, separators=(",", ":")) + "\n")
    sys.stdout.flush()


class Helper:
    def __init__(self, jobs: Path):
        self.runs = Runs(self.find_place, jobs, say, self.find_helper)
        self.macs = Macs()
        self.key = ""
        self.has_key = asyncio.Event()
        self.quitting = asyncio.Event()
        self._asks: dict[int, asyncio.Future[Use | NoMac | Room]] = {}
        self._numbers = itertools.count(1)

    async def find_place(
        self, run: Run, only: str | None, refused: str | None
    ) -> Place | list[Hand]:
        """The app knows the Macs, so it picks."""
        answer = await self._ask(
            "need_mac",
            id=run.journal.id,
            name=run.name,
            base_model=models.file_for(run.base_model),
            only=only,
            refused=refused,
            taken=self.runs.taken(run),
            not_on=list(run.not_there),
            tokens=run.tokens_left,
        )
        if isinstance(answer, Use):
            return answer.place()
        if answer.together:  # else there's no other Mac at all, or one that's soon free
            return await self._together(run, answer)
        if answer.wait:
            raise NoMacNow(answer.why)
        raise Refused(answer.why + models.instead_of(run.base_model, answer.room_gb))

    async def _together(self, run: Run, answer: NoMac) -> list[Hand]:
        """The model fits none of them, or not now, but maybe all together. The user's own Mac only
        takes part if it doesn't work without, and never without asking them."""
        rank, macs = run.lora.get("rank", 32), answer.together

        def whole(macs: list[Part]) -> Plan:
            return could_hold(run.base_model, rank, [m.facts.room_gb or 0.0 for m in macs])

        own_may = answer.own_allowed or not answer.wait
        if answer.own is not None and own_may and not whole(macs).holds:
            if whole([*macs, answer.own]).holds and not answer.own_allowed:
                raise NeedsOwnMac(
                    f"{answer.why} Together with your own Mac they have room for it. "
                    "It will be slow to use meanwhile."
                )
            macs = [*macs, answer.own]
        free = [Candidate(Place(m.url, m.key, m.name, m.id, m.facts)) for m in macs if m.free]
        if whole(macs).holds and not whole([m for m in macs if m.free]).holds:
            for mac in free:
                await mac.place.close()
            raise NoMacNow(f"{answer.why} It takes several Macs together, and some are busy.")
        try:
            hands = await split(run.base_model, rank, free) if whole(macs).holds else []
        except NotAll as e:
            raise SomebodyWasFaster(str(e)) from None
        if not hands and answer.wait:
            raise NoMacNow(answer.why)
        if not hands:
            instead = models.instead_of(run.base_model, answer.room_gb)
            raise Refused(f"{answer.why} {whole(macs).why}" + instead)
        return hands

    async def find_helper(self, run: Run, not_on: list[str], part: bool) -> Place | None:
        """Another idle Mac, to help with the run. The app says at once if there's none.
        ``part``: also one that has no room for all of the model."""
        answer = await self._ask(
            "need_helper",
            id=run.journal.id,
            base_model=models.file_for(run.base_model),
            not_on=not_on,
            part=part,
            tokens=run.tokens_left,
        )
        return answer.place() if isinstance(answer, Use) else None

    async def rooms_gb(self) -> list[float]:
        return (await self._ask("room")).rooms_gb

    async def _ask(self, event: str, **about: Any) -> Any:
        if self.quitting.is_set():
            raise Refused("PostLab was quit.")
        ask, answer = next(self._numbers), asyncio.get_running_loop().create_future()
        self._asks[ask] = answer
        say(event=event, ask=ask, **about)
        return await answer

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
            self.macs = command
        elif isinstance(command, Stop):
            self.runs.stop(command.id)
        elif (answer := self._asks.pop(command.ask, None)) is not None:
            answer.set_result(command)

    def quit(self) -> None:
        self.quitting.set()
        self.has_key.set()
        for answer in self._asks.values():
            answer.set_exception(Refused("PostLab was quit."))
        self._asks.clear()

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
    app = create_app(lambda: helper.key, helper.runs, helper.rooms_gb)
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
