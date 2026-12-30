"""Progress protocol: one JSON object per stdout line, read by the macOS app (SPEC-recipes)."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter


class _Event(BaseModel):
    model_config = ConfigDict(extra="forbid")

    def to_line(self) -> str:
        return self.model_dump_json(exclude_none=True)


class HostSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")
    chip: str
    memory_gb: float


class Validated(_Event):
    event: Literal["validated"] = "validated"
    examples: int
    tokens: int
    truncated: int


class Started(_Event):
    event: Literal["started"] = "started"
    job_id: str
    steps: int | None = None  # a run from code: only the script knows
    examples: int | None = None
    host: HostSummary | None = None  # filled once the engine has /v1/info (T12)


class Session(_Event):
    """Opened on the host, which is busy with it until it's closed. The latest one counts."""

    event: Literal["session"] = "session"
    session_id: str


class Step(_Event):
    event: Literal["step"] = "step"
    step: int
    loss: float | None = None  # None: a custom loss, which only the script knows
    tokens: int
    examples: int | None = None
    lr: float
    elapsed_s: float
    # A run from code: where the time since the last step went. They add up to it.
    writing_s: float | None = None  # answers were being written, and nothing else was going on
    mac_s: float | None = None  # computing on the Mac
    sending_s: float | None = None  # on the way there and back
    script_s: float | None = None  # no call was open: PostLab waited for the script


class MacWrote(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    answers: int = 0  # that were used: the last ones are sometimes written twice
    tokens: int = 0  # all that it wrote, and in how long
    seconds: float = 0.0
    weights_s: float | None = None  # how long the last new weights took to get there


class Wrote(_Event):
    """The answers that were written for this step, by all Macs. It comes again and again meanwhile,
    but only the last one is in the file."""

    event: Literal["wrote"] = "wrote"
    step: int
    answers: int
    tokens: int
    ended: int  # by themselves, not because they got too long
    macs: list[MacWrote]


class MacTrained(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    id: str | None = None
    share: float  # of this step's work: all of them together are 1
    seconds: float | None = None  # that it computed
    layers: tuple[int, int] | None = None  # from the first, up to but not with the second
    gb: float | None = None  # what these layers take, about
    bytes_per_s: float | None = None  # to the next Mac


class Trained(_Event):
    """Which Macs did this step, if they were several. Or, whenever that changes, why it's one."""

    event: Literal["trained"] = "trained"
    step: int
    macs: list[MacTrained] = []
    tokens: int | None = None  # in this step
    of_layers: int | None = None  # the model is split: no Mac has all of them
    seconds: float | None = None  # how long they took together
    expected_s: float | None = None  # and what the plan had said
    alone_s: float | None = None  # and the first one by itself, at the speed it had
    few: int | None = None  # that could hold a split model by themselves
    few_s: float | None = None  # and how long the plan says they'd take for a step
    planned_s: float | None = None  # and all of them
    why: str | None = None  # no other Mac would help


class HeldOut(_Event):
    """The loss on examples that weren't trained on, after this many steps."""

    event: Literal["held_out"] = "held_out"
    step: int
    loss: float
    tokens: int


class Numbers(_Event):
    """Others that the script works out by itself, by the names it gives them."""

    event: Literal["numbers"] = "numbers"
    step: int
    numbers: dict[str, float]


class Checkpoint(_Event):
    event: Literal["checkpoint"] = "checkpoint"
    step: int
    path: str
    kind: Literal["weights", "sampler_weights"] | None = None  # a run from code has both
    time: str | None = None  # a run from code: the Mac keeps it for a day from then


class Resumed(_Event):
    event: Literal["resumed"] = "resumed"
    from_step: int


class Moved(_Event):
    """A run from code goes on at another Mac, because the one it was on is gone."""

    event: Literal["moved"] = "moved"
    step: int
    again: int  # how many of the steps before it were done a second time
    host: HostSummary


class CantMove(_Event):
    """The connection to its Mac is too slow for a copy. If that Mac leaves, the run does all steps
    since the last copy again elsewhere, or all of them."""

    event: Literal["cant_move"] = "cant_move"
    step: int


class Waiting(_Event):
    """The host paused the job, and ``resumed`` follows once it takes jobs again; or this Mac's disk
    is too full for the result, and ``adapter`` follows once there's room."""

    event: Literal["waiting"] = "waiting"
    # The others are from code: there's no Mac for the run, or only with the user's own, which they
    # have to allow, it's on its way to another one, or its script uses its Mac for another run.
    reason: Literal[
        "on_battery",
        "low_battery",
        "not_available",
        "disk_full",
        "no_mac",
        "own_mac",
        "moving",
        "lent",
    ]
    why: str | None = None


class Download(_Event):
    """The adapter is on its way here: at most one a second, and always one at the end."""

    event: Literal["download"] = "download"
    done_bytes: int
    total_bytes: int


class Adapter(_Event):
    event: Literal["adapter"] = "adapter"
    dir: str
    bytes: int | None = None  # what was downloaded, and how long it took
    seconds: float | None = None


class Compare(_Event):
    event: Literal["compare"] = "compare"
    prompt: str
    base: str
    finetuned: str


class Done(_Event):
    event: Literal["done"] = "done"
    first_loss: float | None = None  # None: no step had a loss we know
    final_loss: float | None = None
    session_id: str | None = None  # None when run with --close-at-end
    sampler_path: str | None = None
    why: str | None = None  # a run from code: how we know that it's over


class Cancelled(_Event):
    """The job was stopped on the renter's side (the app's Cancel, SIGTERM, or Ctrl-C)."""

    event: Literal["cancelled"] = "cancelled"
    step: int  # the last step reported before stopping
    why: str | None = None


class Error(_Event):
    event: Literal["error"] = "error"
    code: str
    message: str


AnyEvent = Annotated[
    Validated
    | Started
    | Session
    | Step
    | Wrote
    | Trained
    | HeldOut
    | Numbers
    | Checkpoint
    | Resumed
    | Moved
    | CantMove
    | Waiting
    | Download
    | Adapter
    | Compare
    | Done
    | Error
    | Cancelled,
    Field(discriminator="event"),
]
ProgressEvent: TypeAdapter[AnyEvent] = TypeAdapter(AnyEvent)


def parse_line(line: str) -> AnyEvent:
    return ProgressEvent.validate_json(line)
