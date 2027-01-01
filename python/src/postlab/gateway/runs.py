"""All runs: whose turn it is, which Macs they get, and who helps them (SPEC-gateway,
SPEC-movable-runs)."""

from __future__ import annotations

import asyncio
import contextlib
import random
import secrets
import shutil
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Coroutine
from pathlib import Path
from typing import Any, Literal

from postlab import _types as types
from postlab import models, progress
from postlab._client import RETRY_BUDGET_S, APIError
from postlab._refused import Refused, in_short
from postlab.gateway import place as places
from postlab.gateway.helping import Helper
from postlab.gateway.journal import Journal, Numbers, Say
from postlab.gateway.keep import Keep
from postlab.gateway.place import LOST, Place
from postlab.gateway.run import KEPT, Run, shape
from postlab.gateway.saved import Sampler, Saved, is_team, now
from postlab.gateway.script import Script
from postlab.gateway.sharing import MOVES, TOO_SOON_S
from postlab.gateway.shelf import Shelf, check_name, until
from postlab.gateway.team import CANT_WRITE, Hand, Team

KEEP_ANSWERS = 1000  # the SDK asks again for one it didn't get
GONE_S = 35.0  # a script that's silent for so long is over, if another run waits for a Mac
SAME_MAC_S = 120.0  # a closed lid or a change of Wi-Fi is usually over by then
WAIT_S = 2.0  # between two looks for a Mac
AFTER_A_NO_S = 1.0, 6.0  # the same after one of several Macs said no: some moment in between
WAIT_AT_MOST_S = 24 * 3600.0
QUIET_S = 10.0  # then a run lends its Mac to another one of the same script
HELP_EVERY_S = 1.0  # between two looks for a Mac that could help a run with its answers
HELP_FROM_S = 4.0  # when each Mac, with one more, would still write for so long
NO_HELP_FOR_S = 15.0  # one that was busy, or gave way
LEFT_FOR_S = 31 * 60.0  # by then a Mac has freed itself of a run that left it
FULL = (
    "This Mac's disk was full, so PostLab couldn't keep what the run needs to go on at another Mac."
)
LENT = "Its script is using this Mac for another run. It goes on here when it's called again."
# A Mac that says no before the first step, in the engine's codes: another may say yes. The same
# as the app's ``Cant::refusal`` for its own jobs.
SAID_NO = {
    "no_way",
    "busy",
    "on_battery",
    "low_battery",
    "not_available",
    "insufficient_memory",
    "unavailable",
    "unauthorized",
}
NO_LONGER_THERE = (
    "The Mac no longer has this run in its memory. It frees it after 30 minutes without a call, "
    "or when PostLab is restarted there."
)
STOPPED = "You stopped this run in PostLab."
GAVE_WAY = "A run of yours needed the Mac."
# The run is gone from that Mac, or the Mac itself is. Its owner may have wanted that, so it isn't
# asked again.
NOT_THERE_AGAIN = {"stopped_by_host", "unauthorized", "not_connected"}
TOO_SMALL = {"insufficient_memory", "gpu_failed"}

SAVED = {"weights": "save_weights", "sampler_weights": "save_weights_for_sampler"}

# (run, the only Mac that will do or None, the last one's refusal or None) → a Mac, or several with
# some layers each, ``NoMacNow`` if one may get free, or ``Refused``
FindPlace = Callable[["Run", str | None, str | None], Awaitable[Place | list[Hand]]]
# Not the Macs with these IDs. None: there's no other that's idle and fits.
FindHelper = Callable[["Run", list[str], bool], Awaitable[Place | None]]


class NoMacNow(Refused):
    """None that can take the run, but one may later."""

    reason: Literal["no_mac", "own_mac"] = "no_mac"
    wait_s: float | None = None  # until the next look. None: as always


class SomebodyWasFaster(NoMacNow):
    """Of the Macs that the run needs at once, one was taken a moment before. Whoever took it may
    want the others too, so they don't ask again at the same time."""

    @property
    def wait_s(self) -> float:
        return random.uniform(*AFTER_A_NO_S)


class NeedsOwnMac(NoMacNow):
    """With the user's own Mac it could begin. They're asked first."""

    reason = "own_mac"


class Runs:
    def __init__(
        self,
        find_place: FindPlace,
        jobs: Path,
        say: Say = lambda **_: None,
        find_helper: FindHelper | None = None,
    ):
        self.find_place, self.jobs, self.say = find_place, jobs, say
        self.find_helper, self._helping = find_helper, False
        self.script_over: Callable[[str], None] = lambda script_id: None
        self.scripts: dict[str, Script] = {}
        self.runs: dict[str, Run] = {}
        self.going: dict[str, Run] = {}  # each has a Mac, or waits for one
        self.saved: dict[str, Saved] = {}
        self.samplers: dict[str, Sampler] = {}
        self._answers: OrderedDict[str, tuple[Run | Sampler, asyncio.Task]] = OrderedDict()
        self._tasks: set[asyncio.Task] = set()  # runs that end, and Macs that runs left
        self.rooms_gb: Callable[[], Awaitable[list[float]]] = _no_macs
        self._longest: dict[str, int] = {}  # by model
        self._one_asks = asyncio.Lock()
        self._picking = asyncio.Lock()  # one run at a time, so that no two get the same Mac
        for folder in jobs.glob("*/moving-*"):  # PostLab ended without a word
            shutil.rmtree(folder, ignore_errors=True)
        self.shelf = Shelf(jobs.parent, self)
        for run_id, about in self.shelf.read():
            run = self.runs[run_id] = Run.kept(run_id, about)
            run.keep_it = self.shelf.keep_run
            self.saved |= {s.path: s for s in run.states}
        self.shelf.tidy()

    @property
    def active(self) -> Run | None:
        """The newest that's going."""
        return next(reversed(self.going.values()), None)

    def script(
        self, name: str | None, metadata: dict[str, str] | None, pid: int | None = None
    ) -> Script:
        script = Script("postlab-" + secrets.token_hex(6), name, metadata or {}, pid)
        self.scripts[script.id] = script
        return script

    def run(self, run_id: str) -> Run:
        if run_id not in self.runs:
            raise Refused(f"PostLab doesn't know the run {run_id!r}. Was it restarted?")
        self.runs[run_id].script.is_there()
        return self.runs[run_id]

    def of_process(self, pid: int) -> Run:
        """The newest that's going."""
        run = next((r for r in reversed(self.going.values()) if r.script.pid == pid), None)
        if run is None:
            raise Refused("No run of this script is going now.")
        return run

    def script_of(self, script_id: str) -> Script:
        if script_id not in self.scripts:
            raise Refused("PostLab was restarted. Make a new ServiceClient.")
        self.scripts[script_id].is_there()
        return self.scripts[script_id]

    def create(
        self,
        script_id: str,
        number: int,
        base_model: str,
        lora: dict[str, Any],
        metadata: dict[str, str] | None,
    ) -> Run:
        """``number`` is the SDK's: the same one twice is the same call."""
        try:
            models.file_for(base_model)
        except ValueError as e:
            raise Refused(str(e)) from None
        if lora.get("seed") is None:
            lora = {**lora, "seed": secrets.randbits(31)}
        run = Run(self.script_of(script_id), number, base_model, lora, metadata)
        run.move, run.keep_it = self.move, self.shelf.keep_run
        return self.runs.setdefault(run.id, run)

    def state(self, path: str) -> Saved:
        path = path.replace("postlab://", "tinker://", 1)  # as the run's page shows it
        if path not in self.saved:
            raise Refused(f"PostLab has no saved state {path}. {KEPT}")
        return self.saved[path]

    def save(
        self,
        run: Run,
        number: int,
        kind: Literal["weights", "sampler_weights"],
        name: str,
        overwrite: bool,
        metadata: dict[str, str] | None,
        ttl_s: int | None = None,
    ) -> str:
        check_name(name)
        saved = Saved(run, kind, name, metadata, expires=until(ttl_s))
        if saved.path in self.saved and not overwrite and not self.asked(run, number):
            raise Refused(
                f"This run already has a saved state {name!r}. overwrite=True replaces it."
            )
        self.saved.setdefault(saved.path, saved)

        async def work():
            await run.save(saved)
            self.saved[saved.path] = saved
            return {"type": SAVED[kind], "path": saved.path}

        return self.later(run, number, work)

    def sampler(self, script_id: str, number: int, **what: Any) -> Sampler:
        sampler = Sampler(f"{script_id}:sample:{number}", self.script_of(script_id), **what)
        return self.samplers.setdefault(sampler.id, sampler)

    async def start(
        self, run: Run, saved: Saved | None = None, with_optimizer: bool = False
    ) -> None:
        if saved is not None:
            run.line, run.origin = saved.run.line, (saved, with_optimizer)
        self.going[run.id] = run
        if self.find_helper is not None and not self._helping:
            self._helping = True
            self._soon(self._help_out())
        async with run.order:
            await self._whole(run, self._start(run))

    async def _whole(self, run: Run, work: Coroutine[Any, Any, None]) -> None:
        """Not stopped halfway: the Mac would go on loading the model, for nobody."""
        run.starting = asyncio.create_task(work)
        await asyncio.shield(run.starting)

    async def _start(self, run: Run) -> None:
        run.journal = Journal(
            self.jobs,
            self.say,
            name=run.script.name,
            base_model=run.base_model,
            rank=run.lora.get("rank"),
            seed=run.lora.get("seed"),
            run_id=run.id,
            from_state=run.origin[0].path if run.origin else None,
            only_asks=run.script.only_asks,
        )
        run.home = run.journal.folder
        run.numbers = Numbers(run.journal, run.says("step") or 0)
        run.calls = Keep(run.journal.folder / f"moving-{run.id.replace(':', '-')}")
        run.copied_at = time.monotonic()
        host, _ = await self._or_finish(run, self._settle(run))
        if run.script.only_asks and not run.team.writers:
            await self.finish(run, progress.Error(code="cant_write", message=CANT_WRITE))
            raise Refused(CANT_WRITE)
        run.keep()
        run.journal.add(
            progress.Started(
                job_id=run.journal.id,
                steps=run.says("steps"),
                examples=run.says("examples"),
                host=host,
            )
        )
        run.journal.add(progress.Session(session_id=run.session_id))

    async def move(self, run: Run, e: APIError | None) -> None:
        """Its Mac is gone, or lent (None). The caller has ``run.order``."""
        await self._whole(run, self._move(run, e))

    async def _move(self, run: Run, e: APIError | None) -> None:
        run.lent = False
        if e is not None:
            why = NO_LONGER_THERE if e.code == "session_not_found" else e.message
            if e.code in NOT_THERE_AGAIN:
                run.not_there |= dict.fromkeys(run.team.to_blame, why)
            run.journal.add(progress.Waiting(reason="moving", why=why))
            self._leave(run)
        host, again = await self._or_finish(run, self._settle(run, moves=True))
        run.journal.add(progress.Moved(step=run.numbers.step, again=again, host=host))
        run.journal.add(progress.Session(session_id=run.session_id))
        run.keep()
        run.bring_soon()

    async def _or_finish(self, run: Run, work: Awaitable[Any]) -> Any:
        try:
            return await work
        except (Refused, APIError) as e:
            if run.ended is None:  # else it was stopped meanwhile: ``finish`` waits for us
                code, message = (
                    (e.code, e.message) if isinstance(e, APIError) else ("no_mac", str(e))
                )
                await self.finish(run, progress.Error(code=code, message=message))
            raise

    async def _settle(self, run: Run, moves: bool = False) -> tuple[progress.HostSummary, int]:
        """Gets the run a Mac, and brings it to where it was. Returns the steps done again."""
        if not run.calls.whole:
            raise Refused(FULL)
        began, refused, tried = time.monotonic(), None, {}
        while run.ended is None:
            try:
                team = await self._pick(run, refused, tried)
            except Refused as e:
                # Once it waits, it's no reason to give up that every Mac is offline for a moment.
                waits = moves or run.waits_for is not None or isinstance(e, NoMacNow)
                if not waits or time.monotonic() - began > WAIT_AT_MOST_S:
                    raise
                refused, tried = None, {}
                await self._wait(
                    run, str(e), getattr(e, "reason", "no_mac"), getattr(e, "wait_s", None)
                )
                continue
            first = team.hands[0].place
            run.journal.about(host_name=first.name, host_id=first.id)
            try:
                info = await first.info()
                await run.begin(team)
                team.be_patient(SAME_MAC_S)
                again = await run.do_again()
            except (APIError, Refused) as e:
                self._leave(run, team)
                code = getattr(e, "code", None)
                if code not in SAID_NO | LOST and not (moves and code == "gpu_failed"):
                    raise
                who = team.to_blame or [first.id]
                refused = code
                tried |= dict.fromkeys(who, e.message)
                if code in NOT_THERE_AGAIN | TOO_SMALL:
                    run.not_there |= dict.fromkeys(who, e.message)
                continue
            if run.ended is None:
                run.waits_for = None
                run.numbers.clock.start(team.worked)
                return progress.HostSummary(chip=info.chip, memory_gb=info.memory_gb), again
        raise Refused(run.ended)

    async def _pick(self, run: Run, refused: str | None, tried: dict[str, str]) -> Team:
        only = None
        if run.origin is not None and run.calls.copy is None and run.origin[0].here is None:
            only = next((mac for mac in reversed(run.origin[0].on) if not is_team(mac)), None)
        async with self._picking:
            found = await self.find_place(run, only, refused)
            hands = found if isinstance(found, list) else [Hand(found)]
            team = Team(hands, lambda hand: self._gone(run, hand))
            macs = [hand.id for hand in team.hands]
            never = next((run.not_there[mac] for mac in macs if mac in run.not_there), run.ended)
            if never or any(mac in tried for mac in macs):
                await team.close()
                if never:
                    raise Refused(never)
                raise NoMacNow(next(tried[mac] for mac in macs if mac in tried))
            run.macs = macs
            return team

    def taken(self, run: Run) -> list[str]:
        """Macs that other runs of this user have."""
        return [mac for r in self.going.values() if r is not run for mac in r.macs]

    def _leave(self, run: Run, team: Team | None = None) -> None:
        """Whenever those Macs can be reached again, they're told that they're free."""
        team = team or run.team
        run.team, run.macs, run.session_id = None, [], ""
        for hand in team.hands if team is not None else []:
            if helper := run.helpers.get(hand.id):
                helper.hand = None if helper.why_gone else _anew(hand)
            else:
                self._free(hand)

    def _gone(self, run: Run, hand: Hand) -> None:
        """The others train the run without it."""
        if helper := run.helpers.get(hand.id):
            helper.why_gone = helper.why_gone or hand.lost.code
            return
        self._free(hand)
        own = [h for h in run.team.hands if h.id not in run.helpers]
        for other in run.team.hands:
            if run.team.cover(own):
                break
            if other in own or run.team.cover_more(own, other) == 0:
                continue
            # From now on the run is there, and nobody else's takes its place.
            helper = run.helpers.pop(other.id)
            run.answers and run.answers.leave(helper.writer)
            self._soon(helper.stays())
            own.append(other)
        first, macs = run.team.hands[0], [h.id for h in own]
        if set(macs) - {*run.macs}:
            self._soon(self._said(run, own[-1], hand.lost.message))
        run.macs, run.session_id = macs, first.session_id
        run.journal.about(host_name=first.place.name, host_id=first.id)

    async def _said(self, run: Run, first: Hand, why: str) -> None:
        """The run never stopped, but its page tells where it is now."""
        step = run.numbers.step
        with contextlib.suppress(APIError):
            info = await first.place.info()
            if run.ended is None and first.id in run.macs:
                run.journal.add(progress.Waiting(reason="moving", why=why))
                host = progress.HostSummary(chip=info.chip, memory_gb=info.memory_gb)
                run.journal.add(progress.Moved(step=step, again=0, host=host))

    def _free(self, hand: Hand) -> None:
        async def tell() -> None:
            hand.place.patience_s = LEFT_FOR_S
            if hand.session_id:
                with contextlib.suppress(APIError):
                    await hand.place.end(hand.session_id)
            await hand.place.close()

        self._soon(tell())

    async def _wait(self, run: Run, why: str, reason: str, wait_s: float | None = None) -> None:
        """For a Mac: until it's worth asking again."""
        if wait_s is None and await self._make_room(run):
            return
        waits = [r for r in self.going.values() if r.waits_for is not None or r is run]
        waits.sort(key=lambda r: -models.need_gb(r.base_model))
        if why != run.waits_for:
            run.waits_for = why
            run.journal.add(progress.Waiting(reason=reason, why=why))
        with contextlib.suppress(TimeoutError):
            # The one that needs the most memory asks first.
            async with asyncio.timeout(wait_s or WAIT_S + 0.02 * waits.index(run)):
                await run.ending.wait()

    async def _make_room(self, run: Run) -> bool:
        """Another run may be over without having said so. Or it's one that this script doesn't use
        now: a script that needs two would otherwise wait forever with one Mac."""
        others = [r for r in self.going.values() if r is not run and r.ended is None]
        for other in others:
            if (why := other.script.why_over()) or other.script.silent_for() > GONE_S:
                await self.finish(other, progress.Done(why=why or "The script went silent."))
                return True
            if other.script.only_asks and other.is_quiet and _quiet_for(other) > QUIET_S:
                await self.finish(other, progress.Done(why=GAVE_WAY))
                return True
        for other in sorted(others, key=lambda r: r.quiet_since):
            pids = {other.script.pid, run.script.pid}
            same = (
                run.script.only_asks
                or other.script is run.script
                or len(pids) == 1
                or None in pids  # it may be the same script, which would wait forever
            )
            goes_on = run.origin is not None and run.origin[0].run is other
            quiet = _quiet_for(other) > (0 if goes_on else QUIET_S)
            if same and quiet and await self._lend(other):
                return True
        return False

    async def _lend(self, run: Run) -> bool:
        if not run.is_quiet or run.team is None or run.order.locked():
            return False
        async with run.order:
            if any(run.calls.since()):
                await run.copy_now()
                if run.bringing is not None:
                    await asyncio.wait([run.bringing])
            if run.team is None or run.ended:
                return False
            run.lent = True
            self._leave(run)
            run.journal.add(progress.Waiting(reason="lent", why=LENT))
            return True

    async def finish(
        self,
        run: Run,
        how: progress.Done | progress.Cancelled | progress.Error,
    ) -> None:
        """Ends a run: its calls get an answer, the Mac is free, and the result comes here."""
        if run.ended is not None:
            await run.over.wait()
            return
        run.ended = how.message if isinstance(how, progress.Error) else how.why
        run.ending.set()
        for of, task in self._answers.values():
            if of is run or (isinstance(of, Sampler) and of.at is run):
                task.cancel()
        if run.answers is not None:
            run.answers.close()
        for helper in list(run.helpers.values()):
            self._let_go(run, helper)
        me = asyncio.current_task()
        if run.starting is not None and run.starting is not me:
            await asyncio.gather(run.starting, return_exceptions=True)
        try:
            if run.team is not None:
                run.team.be_patient(RETRY_BUDGET_S)
                await run.team.end()  # one that's gone already frees itself soon
        finally:
            self.going.pop(run.id, None)
            run.over.set()
        how = await self._bring(run, how)
        if isinstance(how, progress.Done):
            how.first_loss, how.final_loss = run.numbers.first, run.numbers.last
            how.session_id = run.session_id or None
        elif isinstance(how, progress.Cancelled):
            how.step = run.numbers.step
        run.numbers.checked()
        if run.script.only_asks:
            run.numbers.written()
        run.journal.add(how)
        run.journal.close()
        run.calls.close()
        run.keep()
        if not any(r.script is run.script for r in self.going.values()):
            self.script_over(run.script.id)
        self._soon(self._last_states(run))

    async def _last_states(self, run: Run) -> None:
        """Those that aren't here yet. The Mac keeps them for a day, and has its next job."""
        try:
            if run.bringing is not None:
                await asyncio.wait([run.bringing])
            run.bring_soon()
            await run.bringing
        finally:
            run.bringing.cancel()
            if run.team is not None:
                await run.team.close()

    async def _bring(self, run: Run, how: Any) -> Any:
        """The newest named weights to sample from, onto this Mac."""
        newest = next((s for s in reversed(run.states) if s.kind == "sampler_weights"), None)
        if newest is None:
            return how
        folder, team = run.journal.folder, run.team
        try:
            if newest.here is not None:
                event = await asyncio.to_thread(places.adapter_of, newest.here, folder)
            elif team is not None and team.has(newest.on):
                event = await team.bring(newest.on, folder, run.journal.add)
            else:
                raise OSError("The Mac that had it is gone.")
        except (APIError, OSError, ValueError) as e:
            if not isinstance(how, progress.Done):
                return how
            why = f"The run is over, but its result couldn't be copied to this Mac: {in_short(e)}"
            return progress.Error(code="not_copied", message=why)
        run.journal.add(event)
        if isinstance(how, progress.Done):
            how.sampler_path = newest.on.get(team.hands[0].id) if team is not None else None
        return how

    def soon(self, work: Coroutine[Any, Any, None]) -> asyncio.Task:
        return self._soon(work)

    def _soon(self, work: Coroutine[Any, Any, None]) -> asyncio.Task:
        task = asyncio.create_task(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    def finish_soon(self, run: Run, how: Any) -> asyncio.Task:
        task = self._soon(self.finish(run, how))
        task.set_name("finish")
        return task

    def stop(self, journal_id: str) -> None:
        for run in list(self.going.values()):
            if run.journal is not None and run.journal.id == journal_id:
                self.finish_soon(run, progress.Cancelled(step=0, why=STOPPED))

    async def watch(self) -> None:
        """Ends runs whose script is no longer there, and deletes states whose time is over."""
        while True:
            await asyncio.sleep(1)
            self.shelf.tidy()
            for run in list(self.going.values()):
                if run.script.only_asks and not run.is_quiet:
                    run.script.is_there()
                if run.ended is None and (why := run.script.why_over()):
                    self.finish_soon(run, progress.Done(why=why))

    async def close(self) -> None:
        """PostLab is quitting."""
        for run in list(self.going.values()):
            if run.ended is None:
                self.finish_soon(run, progress.Cancelled(step=0, why="PostLab was quit."))
        ends = [task for task in self._tasks if task.get_name() == "finish"]
        await asyncio.gather(*ends, return_exceptions=True)
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)

    # Other Macs that help with a run

    async def _help_out(self) -> None:
        """Idle Macs go to the run that has the most left to write, one after another."""
        while True:
            await asyncio.sleep(HELP_EVERY_S)
            for run in self.going.values():
                for mac, helper in list(run.helpers.items()):
                    if helper.why_gone and helper.why_gone != MOVES:
                        ever = helper.why_gone in NOT_THERE_AGAIN | TOO_SMALL
                        after = float("inf") if ever else time.monotonic() + NO_HELP_FOR_S
                        run.no_help[mac] = after
                    trains = run.team is not None and helper.hand in run.team.hands
                    if helper.why_gone or not (trains or helper.may_train or helper.is_of_use):
                        self._let_go(run, helper)
            while (run := self._most_to_write()) is not None and await self._get_help(run):
                pass
            while (run := self._most_to_train()) is not None and await self._get_help(run, True):
                pass

    def _most_to_write(self) -> Run | None:
        def for_each(run: Run) -> float:
            """How long all of them would write, with one more."""
            coming = [
                h
                for h in run.helpers.values()
                if h.layers is None and h.writer not in run.answers.writers
            ]
            there = len(run.answers.writers)
            return run.answers.left_s() * there / (there + len(coming) + 1)

        runs = [r for r in self.going.values() if r.answers is not None and r.ended is None]
        most = max(runs, key=for_each, default=None)
        return most if most is not None and for_each(most) >= HELP_FROM_S else None

    def _most_to_train(self) -> Run | None:
        """The one with the longest steps, if another Mac would make them faster."""
        if any(r.waits_for for r in self.going.values()):
            return None
        runs = [r for r in self.going.values() if r.team is not None and r.ended is None]
        for run in sorted(runs, key=lambda r: -r.team.last.computing):
            if run.sharing.wants_another(run.team, self._coming(run), run.steps_left):
                return run
        return None

    @staticmethod
    def _coming(run: Run) -> list[Hand]:
        """Macs that will probably take part soon."""
        some = [h for h in run.helpers.values() if h.may_train and not h.why_gone]
        hands = [h.hand or Hand(h.place, h.layers) for h in some]
        return [hand for hand in hands if hand not in run.team.hands]

    async def _get_help(self, run: Run, to_train: bool = False) -> bool:
        now = time.monotonic()
        no = {mac for mac, until in run.no_help.items() if until > now} | run.sharing.no_use()
        for other in self.going.values():
            no |= {*other.macs, *other.helpers}
        place = await self.find_helper(run, sorted(no), to_train)
        if place is None:
            return False
        if run.ended or place.id in no:
            await place.close()
            return False
        layers = None
        if to_train and run.team is not None:
            coming, count = self._coming(run), run.team.count
            layers = run.sharing.layers_for(run.team, coming, run.steps_left, place)
            if layers is None:
                run.sharing.not_soon(place.id, TOO_SOON_S)
                await place.close()
                return True  # another one may be faster, or have more room
            layers = None if layers == (0, count) else layers
        run.helpers[place.id] = helper = Helper(run, place, layers)
        self._soon(self._join(run, helper))
        return True

    async def _join(self, run: Run, helper: Helper) -> None:
        try:
            await helper.begin()
        except (APIError, RuntimeError) as e:  # the second: it was let go meanwhile
            helper.why_gone = getattr(e, "code", "closed")
            return
        if run.ended or run.helpers.get(helper.place.id) is not helper:
            await helper.end()
            return
        helper.writer.wrote_at = time.monotonic()
        if run.answers is not None and helper.layers is None:
            run.answers.join(helper.writer)

    def _let_go(self, run: Run, helper: Helper) -> None:
        run.helpers.pop(helper.place.id, None)
        if run.team is not None and helper.hand is not None:
            run.team.not_coming(helper.hand)
        if run.answers is not None:
            run.answers.leave(helper.writer)
        self._soon(helper.end()).set_name("finish")

    def _with(self, sampler: Sampler) -> Run | None:
        """A run whose Mac can answer: it has the same model."""
        saved = sampler.saved
        found = [
            r
            for r in self.going.values()
            if r.base_model == sampler.base_model
            and (saved is None or shape(r) == shape(saved.run))
            and (saved is None or saved.here or r is saved.run or saved.on.keys() & {*r.macs})
        ]
        # Best one that has a Mac, then the run it's from, then one of the same script.
        found.sort(
            key=lambda r: (
                r.team is not None,
                saved is not None and r is saved.run,
                r.script is sampler.script,
            )
        )
        return found[-1] if found else None

    async def not_too_long(self, base_model: str, tokens: int, what: str) -> None:
        """A text is refused, and never cut short. It must have room on every Mac that could have
        the run, now or later. They're only asked about when it's longer than any so far."""
        if tokens <= max(self._longest.get(base_model, 0), models.ANYWHERE):
            return
        limit = models.longest_everywhere(base_model, await self.rooms_gb())
        self._longest[base_model] = limit
        if tokens > limit:
            raise Refused(
                f"{what} is {tokens:,} tokens long. On the Macs online now, {base_model} takes "
                f"up to {limit:,}, and PostLab never cuts one short."
            )

    async def sample(self, sampler: Sampler, ask: types.Ask) -> types.SampleResponse:
        await self.not_too_long(sampler.base_model, len(ask.prompt), "This prompt")
        async with self._one_asks:  # so that questions that come together get one Mac, not each one
            sampler.at = self._with(sampler) or await self._only_to_ask(sampler)
        if sampler.at.script.only_asks:
            sampler.at.script.is_there()
        return await sampler.at.sample(sampler, ask)

    async def _only_to_ask(self, sampler: Sampler) -> Run:
        """No run with this model is going, so one of your connections' idle Macs gets it, until
        nobody asks any more."""
        if sampler.gone:
            raise Refused(sampler.gone)
        like = sampler.saved.run if sampler.saved is not None else None
        if like is None:  # it'll probably be compared with what was trained from it
            of_it = [r for r in self.runs.values() if r.base_model == sampler.base_model]
            like = of_it[-1] if of_it else None
        lora = {**(like.lora if like is not None else {"rank": 32}), "seed": 0}
        what = sampler.saved.name if sampler.saved is not None else sampler.base_model
        script = Script("ask-" + secrets.token_hex(6), f"Asking {what}", {}, sampler.script.pid)
        script.only_asks = True
        run = Run(script, 0, sampler.base_model, lora)
        run.move = self.move
        starting = self._soon(self.start(run))
        starting.add_done_callback(lambda t: t.cancelled() or t.exception())  # ``finish`` said why
        await asyncio.sleep(0)  # from now on the run has its ``order``, and a question waits for it
        return run

    def asked(self, of: Run | Sampler, number: int | str) -> bool:
        return f"{of.id}:{number}" in self._answers

    def later(
        self, of: Run | Sampler, number: int | str, work: Callable[[], Coroutine[Any, Any, Any]]
    ) -> str:
        """Does ``work``, for a run after its earlier calls. The request id finds the answer."""
        request_id = f"{of.id}:{number}"
        if request_id not in self._answers:
            before = of.last if isinstance(of, Run) else None

            async def in_turn():
                if before is not None:
                    await asyncio.wait([before])
                return await work()

            task = asyncio.create_task(in_turn())
            self._answers[request_id] = (of, task)
            run = of if isinstance(of, Run) else self._with(of)
            if run is not None and run.numbers is not None:
                for_answers, clock = run is not of, run.numbers.clock
                clock.asked(for_answers)
                task.add_done_callback(lambda _: clock.answered(for_answers))
            if isinstance(of, Run):
                of.asked, of.last = now(), task
                task.add_done_callback(of.is_quiet_now)
            while (
                len(self._answers) > KEEP_ANSWERS and next(iter(self._answers.values()))[1].done()
            ):
                self._answers.popitem(last=False)
        return request_id

    def answer(self, request_id: str) -> asyncio.Task:
        if request_id not in self._answers:
            raise Refused("PostLab doesn't have this answer any more.")
        of, task = self._answers[request_id]
        of.script.is_there()
        return task

    def waits_for(self, request_id: str) -> str | None:
        """Why this answer takes long: its run has no Mac."""
        of, _ = self._answers[request_id]
        run = of if isinstance(of, Run) else of.at
        return run.waits_for if run is not None else None

    def why_cancelled(self, request_id: str) -> str:
        of, _ = self._answers[request_id]
        run = of if isinstance(of, Run) else of.at
        return (run.ended if run is not None else None) or "The run it sampled from has ended."


async def _no_macs() -> list[float]:
    return []


def _anew(hand: Hand) -> Hand:
    """For another team."""
    return Hand(hand.place, hand.loaded, hand.session_id, hand.room, hand.speed)


def _quiet_for(run: Run) -> float:
    return time.monotonic() - run.quiet_since
