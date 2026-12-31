"""The ``postlab`` command."""

from __future__ import annotations

import argparse
import importlib
import inspect
import json
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from postlab import _connect, recipes
from postlab._connect import PostLabError
from postlab.training.run import TrainingRun, TrainingRunStatus, postlab_is_there, runs_dir, start

SKILL = Path(__file__).parent / "skill/SKILL.md"
APP = "com.srujan.postlab"


def every_run() -> list[TrainingRun]:
    runs = [TrainingRun.from_id(f.parent.name) for f in runs_dir().glob("*/run.json")]
    return sorted(runs, key=lambda r: r.created_at, reverse=True)


def about(run: TrainingRun) -> dict[str, Any]:
    dataset = run.config["dataset"]
    return {
        "run_id": run.training_run_id,
        "status": run.status.value,
        "stage": run.framework_status,
        "current_step": run.step,
        "total_steps": run.steps,
        "metrics": run.metrics,
        "model": run.config["model"]["model_name"],
        "dataset": dataset["hf_repo"] or dataset["name"],
        "group": run.group_id,
        "checkpoints": [s["path"] for s in run.saved],
        "error": run.error,
        "created_at": _when(run.created_at),
        "last_updated_at": _when(run.updated_at),
    }


def _when(seconds: int) -> str:
    return datetime.fromtimestamp(seconds, tz=UTC).isoformat().replace("+00:00", "Z")


def show(rows: list[list[Any]]) -> None:
    rows = [["—" if x in (None, "") else str(x) for x in row] for row in rows]
    widths = [max(map(len, column)) for column in zip(*rows, strict=True)]
    for row in rows:
        print("  ".join(x.ljust(w) for x, w in zip(row, widths, strict=True)).rstrip())


def run_list(args: argparse.Namespace) -> None:
    runs = [r for r in every_run() if args.status in (None, r.status.value)][: args.limit]
    if args.json:
        return print(json.dumps([about(r) for r in runs], indent=2))
    if not runs:
        return print("No runs yet.")
    rows = [["RUN", "STATUS", "STEP", "LOSS", "HELD OUT", "MODEL", "DATASET"]]
    for a in map(about, runs):
        losses = (a["metrics"].get(name) for name in ("loss", "eval/loss"))
        rows.append(
            [
                a["run_id"],
                a["status"],
                f"{a['current_step']}/{a['total_steps'] or '?'}",
                *(None if loss is None else f"{loss:.3g}" for loss in losses),
                a["model"],
                a["dataset"],
            ]
        )
    show(rows)


def run_get(args: argparse.Namespace) -> None:
    found = about(TrainingRun.from_id(args.run_id))
    if args.json:
        return print(json.dumps(found, indent=2))
    numbers = found.pop("metrics")
    checkpoints = found.pop("checkpoints")
    show(
        [[k, v] for k, v in found.items() if v is not None]
        + [[k, f"{v:.4g}"] for k, v in numbers.items()]
        + [["checkpoint", path] for path in checkpoints]
    )


def run_recipe(args: argparse.Namespace) -> None:
    recipe = TrainingRun.from_id(args.run_id).config["recipe"]
    if args.json:
        return print(json.dumps(recipe, indent=2))
    show([[k, v] for k, v in recipe.items()])


def run_logs(args: argparse.Namespace) -> None:
    run = TrainingRun.from_id(args.run_id)

    def lines() -> Iterator[str]:
        with (run.folder / "run.log").open() as log:
            yield from log.read().splitlines()[-args.tail :]
            while args.follow:
                over = run.done()  # before reading, so the last lines aren't missed
                yield from log.read().splitlines()
                if over:
                    return
                time.sleep(0.5)

    for line in lines():
        if args.search is None or args.search.lower() in line.lower():
            print(line, flush=True)


def run_resume(args: argparse.Namespace) -> None:
    run = TrainingRun.from_id(args.run_id)
    if run.status is TrainingRunStatus.RUNNING:
        raise PostLabError(f"{args.run_id} is still running.")
    if run.status is TrainingRunStatus.COMPLETED:
        raise PostLabError(
            f"{args.run_id} is complete. For a new run from it, use resume_from_checkpoint."
        )
    postlab_is_there()
    after = run.state["step"] if run.state else 0
    start(run)
    print(f"Carrying on after step {after}. Follow it with: postlab run logs -f {args.run_id}")


def run_stop(args: argparse.Namespace) -> None:
    run = TrainingRun.from_id(args.run_id)
    run.close()
    print(f"{args.run_id}: {run.status.value}")


def cleanup(args: argparse.Namespace) -> None:
    before = time.time() - args.older_than_days * 86400
    over = (TrainingRunStatus.FAILED, TrainingRunStatus.CANCELLED)
    old = [r for r in every_run() if r.status in over and r.created_at < before]
    if not old:
        return print("Nothing to clean up.")
    for run in old:
        print(f"{run.training_run_id}  {run.status.value}")
        if not args.dry_run:
            shutil.rmtree(run.folder)
    print("Nothing was deleted." if args.dry_run else f"Deleted {len(old)}.")


def skills_install(args: argparse.Namespace) -> None:
    root = args.project_dir or next(
        (p for p in (Path.cwd(), *Path.cwd().parents) if (p / ".git").exists()), None
    )
    if root is None:
        raise PostLabError("This isn't in a Git repository. Say where with --project-dir.")
    for kind in (".agents", ".claude"):  # Claude Code reads its own, other agents the first
        path = root / kind / "skills/postlab/SKILL.md"
        if path.exists() and path.read_text() != SKILL.read_text() and not args.force:
            raise PostLabError(f"{path} is another version. --force replaces it.")
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(SKILL, path)
        print(f"Installed {path}")


def recipes_list(_: argparse.Namespace) -> None:
    rows = [["RECIPE", "WHAT IT DOES", "YOU BRING", "PROVEN ON"]]
    for name in recipes.RECIPES:
        recipe = getattr(recipes, name)
        proven = ", ".join(recipes.proven(name)) or "nothing yet"
        rows.append([f"{name}()", inspect.getdoc(recipe), recipe.brings, proven])
    show(rows)


def recipe_code(name: str, model: str, data: str) -> str:
    """The recipe's own file, and the lines that start it."""
    code = Path(importlib.import_module(f"postlab.training.recipes.{name.lower()}").__file__)
    first = "from postlab.recipes import"
    return code.read_text().replace(first, f"from postlab import TrainConfig\n{first}", 1) + (
        '\n\nif __name__ == "__main__":\n'
        f"    TrainConfig(model={json.dumps(model)}, dataset={json.dumps(data)}, "
        f"recipe={name}({getattr(recipes, name).needs})).train()\n"
    )


def recipes_copy(args: argparse.Namespace) -> None:
    known = {name.lower(): name for name in recipes.RECIPES}
    name = known.get(args.recipe.lower())
    if name is None:
        raise PostLabError(f"There's no recipe {args.recipe}. There's {', '.join(known)}.")
    file = args.file or Path(f"my_{name.lower()}.py")
    if file.exists():
        raise PostLabError(f"{file} is already there. Give another name.")
    file.write_text(recipe_code(name, args.model, args.data))
    print(f"{file} is yours to change. Start it with: postlab start {file}")


def start_script(args: argparse.Namespace) -> None:
    """The script takes this process over, so Ctrl-C and its exit code are its own. Another program
    can be started too: the SDK's own command, or a server that asks a model."""
    command = [sys.executable, args.script]
    if not Path(args.script).is_file():
        beside = f"{Path(sys.executable).parent}{os.pathsep}{os.environ.get('PATH', os.defpath)}"
        program = shutil.which(args.script, path=beside)
        if program is None or args.script.endswith(".py"):
            raise PostLabError(f"There's no file {args.script}.")
        command = [program]
    env = {**os.environ, **_connect.environment()}
    postlab_is_there()
    os.execve(command[0], [*command, *args.arguments], env)


def open_app(_: argparse.Namespace) -> None:
    if subprocess.run(["/usr/bin/open", "-b", APP]).returncode:
        raise PostLabError("PostLab isn't installed on this Mac.")


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="postlab", description="Train on your friends' Macs.")
    top = ap.add_subparsers(required=True, metavar="command")

    def add(group: Any, name: str, does: Any, say: str) -> argparse.ArgumentParser:
        p = group.add_parser(name, help=say, description=say)
        p.set_defaults(do=does)
        return p

    def with_id(p: argparse.ArgumentParser) -> argparse.ArgumentParser:
        p.add_argument("run_id")
        return p

    def with_json(p: argparse.ArgumentParser) -> argparse.ArgumentParser:
        p.add_argument("-j", "--json", action="store_true", help="for a program to read")
        return p

    runs = top.add_parser("run", help="look at runs, carry one on, or stop it")
    run = runs.add_subparsers(required=True, metavar="command")
    p = with_json(add(run, "list", run_list, "Every run on this Mac, newest first."))
    p.add_argument("--status", choices=[s.value for s in TrainingRunStatus])
    p.add_argument("--limit", type=int, default=50)
    with_json(with_id(add(run, "get", run_get, "How a run is going, and what it saved.")))
    with_json(with_id(add(run, "recipe", run_recipe, "The settings a run was started with.")))
    p = with_id(add(run, "logs", run_logs, "What a run has printed."))
    p.add_argument("-f", "--follow", action="store_true", help="until the run is over")
    p.add_argument("-n", "--tail", type=int, default=100, help="how many lines")
    p.add_argument("--search", help="only lines with this in them")
    with_id(add(run, "resume", run_resume, "Carry on with a run that was cut off."))
    with_id(add(run, "stop", run_stop, "Stop a run. What it saved stays for a day."))

    recipe = top.add_parser("recipes", help="proven ways to train, and their code")
    recipe = recipe.add_subparsers(required=True, metavar="command")
    add(recipe, "list", recipes_list, "Every recipe, and the data it takes.")
    p = add(recipe, "copy", recipes_copy, "Put a recipe's code in a file of yours, to change.")
    p.add_argument("recipe")
    p.add_argument("file", type=Path, nargs="?")
    p.add_argument("--model", default="Qwen/Qwen3-0.6B")
    p.add_argument("--data", default="data.jsonl", help="your file, or one to put there")

    p = add(top, "start", start_script, "Run your own script or a program, connected to PostLab.")
    p.add_argument("script", help="a Python file, or another program")
    p.add_argument("arguments", nargs=argparse.REMAINDER, help="for the script")

    p = add(top, "cleanup", cleanup, "Delete old runs that failed or were cancelled.")
    p.add_argument("--older-than-days", type=int, default=7)
    p.add_argument("--dry-run", action="store_true", help="only say which")
    skills = top.add_parser("skills", help="teach your coding agent PostLab")
    p = add(
        skills.add_subparsers(required=True, metavar="command"),
        "install",
        skills_install,
        "Put PostLab's skill into this project, for Claude Code and other agents.",
    )
    p.add_argument("--project-dir", type=Path)
    p.add_argument("--force", action="store_true")
    add(top, "open", open_app, "Open the app.")
    return ap


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        args.do(args)
    except (PostLabError, KeyError) as e:
        print(e.args[0], file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
