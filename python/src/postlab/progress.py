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
    steps: int
    examples: int
    host: HostSummary | None = None  # filled once the engine has /v1/info (T12)


class Session(_Event):
    """Opened on the host, which is busy with it until it's closed. The latest one counts."""

    event: Literal["session"] = "session"
    session_id: str


class Step(_Event):
    event: Literal["step"] = "step"
    step: int
    loss: float
    tokens: int
    lr: float
    elapsed_s: float


class Checkpoint(_Event):
    event: Literal["checkpoint"] = "checkpoint"
    step: int
    path: str


class Resumed(_Event):
    event: Literal["resumed"] = "resumed"
    from_step: int


class Waiting(_Event):
    """The host paused the job, and ``resumed`` follows once it takes jobs again; or this Mac's disk
    is too full for the result, and ``adapter`` follows once there's room."""

    event: Literal["waiting"] = "waiting"
    reason: Literal["on_battery", "low_battery", "disk_full"]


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
    first_loss: float
    final_loss: float
    session_id: str | None = None  # None when run with --close-at-end
    sampler_path: str | None = None


class Cancelled(_Event):
    """The job was stopped on the renter's side (the app's Cancel, SIGTERM, or Ctrl-C)."""

    event: Literal["cancelled"] = "cancelled"
    step: int  # the last step reported before stopping


class Error(_Event):
    event: Literal["error"] = "error"
    code: str
    message: str


AnyEvent = Annotated[
    Validated
    | Started
    | Session
    | Step
    | Checkpoint
    | Resumed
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
