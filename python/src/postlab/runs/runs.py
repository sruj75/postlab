"""All runs: which scripts they belong to, how they end, and who helps them (SPEC-gateway,
SPEC-movable-runs)."""

from __future__ import annotations

import asyncio
import contextlib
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
from postlab.network import Network
from postlab.network import place as places
from postlab.network.helping import Helper
from postlab.network.keep import Keep
from postlab.network.place import NOT_THERE_AGAIN, TOO_SMALL
from postlab.network.sharing import MOVES, TOO_SOON_S
from postlab.network.team import CANT_WRITE, Hand
from postlab.runs.journal import Journal, Numbers, Say
from postlab.runs.run import KEPT, Run, shape
from postlab.runs.saved import Sampler, Saved, now
from postlab.runs.script import Script
from postlab.runs.shelf import Shelf, check_name, until

KEEP_ANSWERS = 1000  # the SDK asks again for one it didn't get
GONE_S = 35.0  # a script that's silent for so long is over, if another run waits for a Mac
HELP_EVERY_S = 1.0  # between two looks for a Mac that could help a run with its answers
HELP_FROM_S = 4.0  # when each Mac, with one more, would still write for so long
NO_HELP_FOR_S = 15.0  # one that was busy, or gave way
FULL = (
    "This Mac's disk was full, so PostLab couldn't keep what the run needs to go on at another Mac."
)
STOPPED = "You stopped this run in PostLab."
GAVE_WAY = "A run of yours needed the Mac."

SAVED = {"weights": "save_weights", "sampler_weights": "save_weights_for_sampler"}


class Runs:
    def __init__(self, network: Network, jobs: Path, say: Say = lambda **_: None):
        self.network, self.jobs, self.say = network, jobs, say
        self.getting_help = False
        self.script_over: Callable[[str], None] = lambda script_id: None
        self.scripts: dict[str, Script] = {}
        self.runs: dict[str, Run] = {}
        self.going: dict[str, Run] = {}  # each has a Mac, or waits for one
        self.saved: dict[str, Saved] = {}
        self.samplers: dict[str, Sampler] = {}
        self._answers: OrderedDict[str, tuple[Run | Sampler, asyncio.Task]] = OrderedDict()
        self._tasks: set[asyncio.Task] = set()  # runs that end, and helpers that come and go
        self._longest: dict[str, int] = {}  # by model
        self._one_asks = asyncio.Lock()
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
        run.move, run.keep_it, run.saw = self.move, self.shelf.keep_run, self.network.saw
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
        run.lost = lambda hand: self._lost(run, hand)
        run.gives_up = lambda quiet_s: self._gives_up(run, quiet_s)
        self.network.add(run.computer)
        if not self.getting_help:
            self.getting_help = True
            self._soon(self._help_out())
        async with run.computer.order:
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
        if run.script.only_asks and not run.computer.team.writers:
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
        run.journal.add(progress.Session(session_id=run.computer.session_id))

    async def move(self, run: Run, e: APIError | None) -> None:
        """Its Mac is gone, or lent (None). The caller has its ``order``."""
        await self._whole(run, self._move(run, e))

    async def _move(self, run: Run, e: APIError | None) -> None:
        run.computer.lent = False
        if e is not None:
            self.network.gone(run.computer, e)
        host, again = await self._or_finish(run, self._settle(run, moves=True))
        run.journal.add(progress.Moved(step=run.numbers.step, again=again, host=host))
        run.journal.add(progress.Session(session_id=run.computer.session_id))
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
        if not run.calls.whole:
            raise Refused(FULL)
        found = await self.network.settle(run.computer, moves)
        run.numbers.clock.start(run.computer.team.worked)
        return found

    async def _gives_up(self, run: Run, quiet_s: float) -> bool:
        if (why := run.script.why_over()) or run.script.silent_for() > GONE_S:
            await self.finish(run, progress.Done(why=why or "The script went silent."))
            return True
        if run.script.only_asks and run.quiet_s is not None and run.quiet_s > quiet_s:
            await self.finish(run, progress.Done(why=GAVE_WAY))
            return True
        return False

    def _lost(self, run: Run, hand: Hand) -> None:
        """The others train the run without it."""
        c = run.computer
        if helper := c.helpers.get(hand.id):
            helper.why_gone = helper.why_gone or hand.lost.code
            return
        self.network.free(hand)
        own = [h for h in c.team.hands if h.id not in c.helpers]
        for other in c.team.hands:
            if c.team.cover(own):
                break
            if other in own or c.team.cover_more(own, other) == 0:
                continue
            # From now on the run is there, and nobody else's takes its place.
            helper = c.helpers.pop(other.id)
            run.answers and run.answers.leave(helper.writer)
            self._soon(helper.stays())
            own.append(other)
        first, macs = c.team.hands[0], [h.id for h in own]
        if set(macs) - {*c.macs}:
            self._soon(self._said(run, own[-1], hand.lost.message))
        c.macs, c.session_id = macs, first.session_id
        run.is_at(first.place.name, first.id)

    async def _said(self, run: Run, first: Hand, why: str) -> None:
        """The run never stopped, but its page tells where it is now."""
        step = run.numbers.step
        with contextlib.suppress(APIError):
            info = await first.place.info()
            if run.ended is None and first.id in run.computer.macs:
                run.journal.add(progress.Waiting(reason="moving", why=why))
                host = progress.HostSummary(chip=info.chip, memory_gb=info.memory_gb)
                run.journal.add(progress.Moved(step=step, again=0, host=host))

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
        run.computer.stop(run.ended)
        for of, task in self._answers.values():
            if of is run or (isinstance(of, Sampler) and of.at is run):
                task.cancel()
        if run.answers is not None:
            run.answers.close()
        for helper in list(run.computer.helpers.values()):
            self._let_go(run, helper)
        me = asyncio.current_task()
        if run.starting is not None and run.starting is not me:
            await asyncio.gather(run.starting, return_exceptions=True)
        try:
            if run.computer.team is not None:
                run.computer.team.be_patient(RETRY_BUDGET_S)
                await run.computer.team.end()  # one that's gone already frees itself soon
        finally:
            self.going.pop(run.id, None)
            self.network.remove(run.computer)
            run.over.set()
        how = await self._bring(run, how)
        if isinstance(how, progress.Done):
            how.first_loss, how.final_loss = run.numbers.first, run.numbers.last
            how.session_id = run.computer.session_id or None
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
            if run.computer.team is not None:
                await run.computer.team.close()

    async def _bring(self, run: Run, how: Any) -> Any:
        """The newest named weights to sample from, onto this Mac."""
        newest = next((s for s in reversed(run.states) if s.kind == "sampler_weights"), None)
        if newest is None:
            return how
        folder, team = run.journal.folder, run.computer.team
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
        await self.network.close()

    # Other Macs that help with a run

    async def _help_out(self) -> None:
        """Idle Macs go to the run that has the most left to write, one after another."""
        while True:
            await asyncio.sleep(HELP_EVERY_S)
            for run in self.going.values():
                for mac, helper in list(run.computer.helpers.items()):
                    if helper.why_gone and helper.why_gone != MOVES:
                        ever = helper.why_gone in NOT_THERE_AGAIN | TOO_SMALL
                        after = float("inf") if ever else time.monotonic() + NO_HELP_FOR_S
                        run.no_help[mac] = after
                    trains = (
                        run.computer.team is not None and helper.hand in run.computer.team.hands
                    )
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
                for h in run.computer.helpers.values()
                if h.layers is None and h.writer not in run.answers.writers
            ]
            there = len(run.answers.writers)
            return run.answers.left_s() * there / (there + len(coming) + 1)

        runs = [r for r in self.going.values() if r.answers is not None and r.ended is None]
        most = max(runs, key=for_each, default=None)
        return most if most is not None and for_each(most) >= HELP_FROM_S else None

    def _most_to_train(self) -> Run | None:
        """The one with the longest steps, if another Mac would make them faster."""
        if any(r.computer.waits_for for r in self.going.values()):
            return None
        runs = [r for r in self.going.values() if r.computer.team is not None and r.ended is None]
        for run in sorted(runs, key=lambda r: -r.computer.team.last.computing):
            if run.sharing.wants_another(run.computer.team, self._coming(run), run.steps_left):
                return run
        return None

    @staticmethod
    def _coming(run: Run) -> list[Hand]:
        """Macs that will probably take part soon."""
        some = [h for h in run.computer.helpers.values() if h.may_train and not h.why_gone]
        hands = [h.hand or Hand(h.place, h.layers) for h in some]
        return [hand for hand in hands if hand not in run.computer.team.hands]

    async def _get_help(self, run: Run, to_train: bool = False) -> bool:
        now = time.monotonic()
        no = {mac for mac, until in run.no_help.items() if until > now} | run.sharing.no_use()
        for other in self.going.values():
            no |= {*other.computer.macs, *other.computer.helpers}
        need = run.need()
        need.not_on = list(no)
        place = self.network.helper(need, to_train)
        if place is None:
            return False
        layers = None
        if to_train and run.computer.team is not None:
            coming, count = self._coming(run), run.computer.team.count
            layers = run.sharing.layers_for(run.computer.team, coming, run.steps_left, place)
            if layers is None:
                run.sharing.not_soon(place.id, TOO_SOON_S)
                await place.close()
                return True  # another one may be faster, or have more room
            layers = None if layers == (0, count) else layers
        run.computer.helpers[place.id] = helper = Helper(run, place, layers)
        self._soon(self._join(run, helper))
        return True

    async def _join(self, run: Run, helper: Helper) -> None:
        try:
            await helper.begin()
        except (APIError, RuntimeError) as e:  # the second: it was let go meanwhile
            helper.why_gone = getattr(e, "code", "closed")
            return
        if run.ended or run.computer.helpers.get(helper.place.id) is not helper:
            await helper.end()
            return
        helper.writer.wrote_at = time.monotonic()
        if run.answers is not None and helper.layers is None:
            run.answers.join(helper.writer)

    def _let_go(self, run: Run, helper: Helper) -> None:
        run.computer.helpers.pop(helper.place.id, None)
        if run.computer.team is not None and helper.hand is not None:
            run.computer.team.not_coming(helper.hand)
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
            and (
                saved is None
                or saved.here
                or r is saved.run
                or saved.on.keys() & {*r.computer.macs}
            )
        ]
        # Best one that has a Mac, then the run it's from, then one of the same script.
        found.sort(
            key=lambda r: (
                r.computer.team is not None,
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
        limit = models.longest_everywhere(base_model, await self.network.rooms_gb())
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
        return run.computer.waits_for if run is not None else None

    def why_cancelled(self, request_id: str) -> str:
        of, _ = self._answers[request_id]
        run = of if isinstance(of, Run) else of.at
        return (run.ended if run is not None else None) or "The run it sampled from has ended."
