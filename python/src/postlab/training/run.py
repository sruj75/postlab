"""A launched run.

Each has a folder on this Mac, and a process of its own that writes there how it's going. So any
script finds a run again by its ID, and none has to stay open for it.
"""

from __future__ import annotations

import asyncio
import contextlib
import copy
import dataclasses
import hashlib
import inspect
import json
import os
import re
import secrets
import shutil
import time
from collections.abc import Awaitable, Sequence
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx

from postlab import _connect
from postlab._connect import PostLabError
from postlab.training import process
from postlab.training.data import JsonlFile, hold_back
from postlab.training.errors import ConfigError
from postlab.training.metrics import WandbConfig
from postlab.training.models import ModelConfig
from postlab.training.settings import Recipe, filled, written_down

if TYPE_CHECKING:
    from postlab.training.config import TrainConfig

ENDING_S = 30.0  # to free the other Mac
CUT_OFF = "The run was cut off. Carry on with: postlab run resume {id}"


class TrainingRunStatus(Enum):
    RUNNING = "running"
    STOPPED = "stopped"
    CANCELLED = "cancelled"
    COMPLETED = "completed"
    FAILED = "failed"


class CheckpointType(Enum):
    hf = "hf"
    megatron = "megatron"
    lora = "lora"  # always this one here: an adapter in PEFT's format


@dataclass
class Checkpoint:
    """A saved state. It's on the Mac that trained it, for 24 hours."""

    checkpoint_type: CheckpointType
    name: str  # such as iter_0000050: after 50 steps
    path: str  # postlab://…, which your own code can use too
    timestamp: float
    training_run_id: str = ""
    app_name: str = ""
    checkpoints_volume_name: str = ""
    checkpoints_mount_path: str = ""


def runs_dir() -> Path:
    return process.rent_dir() / "runs"


@dataclass
class TrainingRun:
    training_run_id: str
    framework: str
    config: dict[str, Any]
    status: TrainingRunStatus = TrainingRunStatus.RUNNING
    framework_status: str | None = None  # what it's doing now
    created_at: int = 0
    started_at: int = 0
    ended_at: int | None = None
    completed_at: int | None = None
    updated_at: int = 0
    duration_seconds: int | None = None
    error_message: str | None = None
    metadata: dict[str, Any] | None = None
    app_name: str = ""
    source_model: Any = None
    metrics: dict[str, Any] = field(default_factory=dict)
    # Not in Dojo's: what carrying on needs.
    step: int = 0
    steps: int | None = None
    state: dict[str, Any] | None = None  # the newest full state: its path, step and time
    saved: list[dict[str, Any]] = field(default_factory=list)

    def __post_init__(self) -> None:
        self._show = 0 if self.status is TrainingRunStatus.RUNNING else None

    # In its folder

    @property
    def folder(self) -> Path:
        return runs_dir() / self.training_run_id

    @classmethod
    def from_id(
        cls, run_id: str, *, is_async: bool = False
    ) -> TrainingRun | Awaitable[TrainingRun]:
        if is_async:
            return asyncio.to_thread(cls._read, run_id)
        return cls._read(run_id)

    @classmethod
    def _read(cls, run_id: str) -> TrainingRun:
        try:
            stored = json.loads((runs_dir() / Path(run_id).name / "run.json").read_text())
        except OSError:
            raise KeyError(f"There's no training run {run_id!r} on this Mac.") from None
        run = cls(**{**stored, "status": TrainingRunStatus(stored["status"])})
        if run.status is TrainingRunStatus.RUNNING and not process.is_alive(run.folder):
            run.status = TrainingRunStatus.FAILED
            run.error_message = CUT_OFF.format(id=run_id)
        run._show = None
        return run

    def write(self) -> None:
        self.updated_at = int(time.time())
        stored = dataclasses.asdict(self)
        process.write_json(self.folder / "run.json", {**stored, "status": self.status.value})

    def _reload(self) -> None:
        show = self._show
        self.__dict__.update(vars(self._read(self.training_run_id)))
        self._show = show

    # Dojo's

    @property
    def group_id(self) -> str | None:
        return (self.metadata or {}).get("group_id")

    @property
    def error(self) -> str | None:
        return self.error_message

    @property
    def inferred_batch_size_result(self) -> int | None:
        return None  # PostLab finds out by itself how much a Mac takes, all the time

    def checkpoints(self) -> list[Checkpoint]:
        self._reload()
        about = {"training_run_id": self.training_run_id, "app_name": self.app_name}
        return [
            Checkpoint(CheckpointType.lora, s["name"], s["path"], s["time"], **about)
            for s in self.saved
        ]

    def latest_checkpoint(self) -> Checkpoint | None:
        checkpoints = self.checkpoints()
        return checkpoints[-1] if checkpoints else None

    @property
    def checkpoint_dir(self) -> str:
        latest = self.latest_checkpoint()
        return latest.path.rpartition("/")[0] if latest else ""

    @property
    def model(self) -> ModelConfig:
        """The model with what it learned: its ``model_path`` is the latest checkpoint."""
        latest = self.latest_checkpoint()
        if isinstance(self.source_model, ModelConfig):
            model = copy.copy(self.source_model)
        else:
            model = ModelConfig(**(self.source_model or {}))
        if latest is not None:
            model.model_path = latest.path
        return model

    def done(self) -> bool:
        self._reload()
        return self.status is not TrainingRunStatus.RUNNING

    def wait(self, *, timeout: float | None = None) -> TrainingRun:
        """Until it's done. Raises if it failed or was stopped."""
        until = None if timeout is None else time.monotonic() + timeout
        while not self.done():
            self._print_log()
            if until is not None and time.monotonic() >= until:
                raise TimeoutError(
                    f"Timed out after {timeout}s waiting for training_run_id={self.training_run_id}"
                )
            time.sleep(0.5)
        self._print_log()
        if self.status is not TrainingRunStatus.COMPLETED:
            why = self.error_message or f"The run was {self.status.value}."
            raise RuntimeError(f"{why} (training_run_id={self.training_run_id})")
        return self

    def _print_log(self) -> None:
        if self._show is None:
            return
        with contextlib.suppress(OSError), (self.folder / "run.log").open() as log:
            log.seek(self._show)
            print(log.read(), end="", flush=True)
            self._show = log.tell()

    def result(
        self, *, timeout: float | None = None, stop_app_on_success: bool = True
    ) -> TrainingRun:
        self.wait(timeout=timeout)
        print(f"Training complete: {self.training_run_id}")
        return self

    @classmethod
    def wait_all(
        cls, runs: Sequence[TrainingRun], *, poll_interval: float = 30
    ) -> list[TrainingRun]:
        while not all([run.done() for run in runs]):
            time.sleep(poll_interval)
        return list(runs)

    def close(self) -> None:
        """Stops it, if it's still going. What it saved stays."""
        if self.done():
            return
        process.stop(self.folder)
        until = time.monotonic() + ENDING_S
        while not self.done() and time.monotonic() < until:
            time.sleep(0.1)

    def __enter__(self) -> TrainingRun:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if exc_type is None:
            self.close()

    def __await__(self):
        return asyncio.to_thread(self.result).__await__()


# Starting one


def _new_id(model_name: str) -> str:
    """A name to remember and one to be sure of, as in Dojo."""
    how = "bright calm clever cosy crisp early gentle golden keen lucky merry quiet swift tidy warm"
    who = "badger comet falcon fern harbor heron lark maple meadow otter pebble raven river willow"
    name = "-".join(secrets.choice(words.split()) for words in (how, who))
    seed = f"{model_name}\x1f{time.time_ns()}\x1f{secrets.token_hex(8)}"
    return f"{name}-{hashlib.sha256(seed.encode()).hexdigest()[:12]}"


def postlab_is_there() -> None:
    url, key = _connect.find()
    try:
        r = httpx.get(f"{url.rstrip('/')}/api/v1/healthz", headers={"X-API-Key": key}, timeout=10)
    except httpx.HTTPError:
        raise PostLabError(f"PostLab isn't answering at {url}. Is it open?") from None
    if r.status_code != 200:
        why = f"{url} isn't PostLab."
        with contextlib.suppress(ValueError, KeyError, TypeError):
            why = r.json()["error"]
        raise PostLabError(why)


def title(settings: dict[str, Any], run_id: str) -> str:
    """For people: "Teacher · gentle-raven"."""
    return settings["name"] or f"{settings['recipe']['name']} · {run_id.rsplit('-', 1)[0]}"


def tell_postlab(run_id: str, **about: Any) -> None:
    """That a run is getting ready, or that it ended before it began: the app shows it."""
    url, key = _connect.find()
    with contextlib.suppress(httpx.HTTPError):  # then it shows up once it has a Mac
        httpx.post(
            f"{url.rstrip('/')}/api/v1/postlab/coming",
            json={"training_run_id": run_id, **about},
            headers={"X-API-Key": key},
        )


def _about(dataset: Any) -> dict[str, str] | None:
    if dataset is None:
        return None
    name = dataset.path.name if isinstance(dataset, JsonlFile) else type(dataset).__name__
    return {"hf_repo": getattr(dataset, "hf_repo", ""), "name": name}


class OnlyReading(BaseException):
    """A run's process is reading a script for its recipe, and the script starts a run."""


only_reading = False
FEW_STEPS = 30  # what our recipes were proven with


def launch(config: TrainConfig, show_output: bool) -> TrainingRun:
    from postlab.training.config import NEEDS_THIS_MAC

    if only_reading:
        raise OnlyReading

    plan, say = config.plan()
    wandb = config.recipe.metrics if isinstance(config.recipe.metrics, WandbConfig) else None
    if wandb is not None:
        _wandb_is_there(wandb)
    postlab_is_there()

    if plan.load and config.resume_from_checkpoint is None:
        plan.load, step = _to_load(plan.load)
        plan.start = step if plan.start is None else plan.start

    model, now = config.model, int(time.time())
    metadata = {k: v for k in ("group_id", "group_overrides") if (v := getattr(config, k))}
    settled = filled(config.recipe, model.model_name)
    recipe = {
        f.name: value
        for f in dataclasses.fields(settled)
        if isinstance(value := getattr(settled, f.name), str | int | float | bool | None)
        and f.name != "train_env_vars"  # may have keys in it
    }
    run = TrainingRun(
        training_run_id=_new_id(model.model_name),
        framework=config.framework.value,
        config={
            "model": {"model_name": model.model_name},
            "dataset": _about(config.dataset),
            "eval_dataset": _about(config.eval_dataset),
            "lr": plan.lr,
            "global_batch_size": plan.batch,
            "recipe": recipe,
        },
        created_at=now,
        started_at=now,
        metadata=metadata or None,
        source_model={"model_name": model.model_name},
    )
    rows = _rows(config.recipe, config.dataset)
    if config.eval_dataset is not None:
        held = _rows(config.recipe, config.eval_dataset)
    else:
        rows, held = hold_back(rows, config.recipe.hold_back)
        if held:
            say.append(f"{len(held):,} examples are held back to check on. {len(rows):,} train.")
            trained = {json.dumps(row) for row in rows}
            if twice := sum(json.dumps(row) in trained for row in held):
                say.append(
                    f"{twice:,} of them are in the training data too, so the held-out loss will "
                    "look better than it is. Take out what's there twice."
                )
        if plan.epochs and (steps := len(rows) // plan.batch * plan.epochs) < FEW_STEPS:
            say.append(
                f"That's {steps:,} steps, which is few. If it hasn't learned enough, set num_epoch "
                f"in the recipe higher than {plan.epochs}."
            )
    how = written_down(settled)
    functions = how.pop("functions", {})
    for name, function in functions.items():
        if "<" in function.__qualname__ or "." in function.__qualname__:
            raise ConfigError(f"{name}={function.__name__} has to be at the top of its file.")
    run.folder.mkdir(parents=True, mode=0o700)
    if not how["module"].startswith("postlab."):
        how["beside"] = _keep_code(type(config.recipe), run.folder, "recipe.py")
    how["functions"] = {
        name: {
            "module": function.__module__,
            "name": function.__name__,
            "beside": _keep_code(function, run.folder, f"{name}.py"),
        }
        for name, function in functions.items()
    }
    _write(rows, run.folder / "train.jsonl")
    if held:
        _write(held, run.folder / "eval.jsonl")
    checkpoint = config.resume_from_checkpoint
    settings = {
        "model": model.model_name,
        "revision": model.revision,
        "plan": dataclasses.asdict(plan),
        "recipe": how,
        "from_checkpoint": checkpoint.path if checkpoint else None,
        "name": config.recipe.name or None,
        "wandb": _without_key(wandb) if wandb else None,
    }
    process.write_json(run.folder / "settings.json", settings)
    print(f"TrainingRun recorded: {run.training_run_id}")
    for line in (*say, NEEDS_THIS_MAC):
        print(line)
    start(run, {"WANDB_API_KEY": wandb.api_key()} if wandb else {})
    if type(config.recipe).rows is Recipe.rows:  # else a run of its own may come first: Teacher's
        pid = run.folder / "pid"
        tell_postlab(
            run.training_run_id,
            name=title(settings, run.training_run_id),
            base_model=model.model_name,
            pid=int(pid.read_text()) if pid.exists() else None,
        )
    if not show_output:
        run._show = None
    return run


def _to_load(path: str) -> tuple[str, int]:
    """A checkpoint, or a run's folder of them for its newest. And after which step it was."""
    if not re.search(r"/iter_\d+$", path):
        runs = (TrainingRun.from_id(f.parent.name) for f in runs_dir().glob("*/run.json"))
        there = [s["path"] for run in runs for s in run.saved]
        there = [p for p in there if p.startswith(path.rstrip("/") + "/")]
        if not there:
            raise ConfigError(
                f"load={path!r} isn't a checkpoint. Use a run's latest_checkpoint().path."
            )
        path = there[-1]
    return path, int(path.rpartition("_")[2])


def _rows(recipe: Recipe, dataset: Any) -> list[Any]:
    rows = list(recipe.takes(dataset))
    if not rows:
        raise ConfigError(f"{type(dataset).__name__} has no rows")
    return rows


def _write(rows: list[Any], path: Path) -> None:
    with path.open("w") as f:
        f.writelines(json.dumps(row) + "\n" for row in rows)


def _keep_code(recipe: Any, folder: Path, name: str) -> str:
    """The run keeps the code it was started with: changing the file later doesn't change it.
    Returns the folder to import from, as the file does."""
    try:
        file = Path(inspect.getfile(recipe))
        shutil.copyfile(file, folder / name)
    except (OSError, TypeError):
        raise ConfigError(f"{recipe.__name__} has to be in a file, not only typed in.") from None
    return str(file.resolve().parents[recipe.__module__.count(".")])


def _wandb_is_there(wandb: WandbConfig) -> None:
    from importlib.util import find_spec

    if find_spec("wandb") is None:
        raise ConfigError("WandbConfig needs Weights & Biases: pip install wandb")
    if not wandb.api_key():
        raise ConfigError("WandbConfig needs WANDB_API_KEY, or a key")


def _without_key(wandb: WandbConfig) -> dict[str, str]:
    return {k: getattr(wandb, k) for k in ("project", "entity", "group", "exp_name")}


def start(run: TrainingRun, env: dict[str, str] | None = None) -> None:
    """The run's own process. It's in no terminal, so closing one doesn't end it."""
    held = process.lock(run.folder)
    if held is None:
        raise PostLabError(f"{run.training_run_id} is already running.")
    try:
        run.status, run.error_message = TrainingRunStatus.RUNNING, None
        run.ended_at = run.completed_at = None
        run.write()
        process.start("postlab.training.job", run.folder, held, env)
    finally:
        os.close(held)  # the process has its own
