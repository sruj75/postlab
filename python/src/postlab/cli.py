"""The ``postlab`` command."""

from __future__ import annotations

import argparse
import contextlib
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import httpx

from postlab import _connect
from postlab._connect import PostLabError

SKILL = Path(__file__).parent / "skill"  # SKILL.md, and the scripts in examples/
APP = "com.srujan.postlab"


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


def skills_install(args: argparse.Namespace) -> None:
    root = args.project_dir or next(
        (p for p in (Path.cwd(), *Path.cwd().parents) if (p / ".git").exists()), None
    )
    if root is None:
        raise PostLabError("This isn't in a Git repository. Say where with --project-dir.")
    ours = [f for f in sorted(SKILL.iterdir()) if f.suffix in (".md", ".py")]
    # Claude Code reads its own folder, other agents the first.
    folders = [root / kind / "skills/postlab" for kind in (".agents", ".claude")]
    for path, file in ((folder / f.name, f) for folder in folders for f in ours):
        if path.exists() and path.read_text() != file.read_text() and not args.force:
            raise PostLabError(f"{path} is another version. --force replaces it.")
    for folder in folders:
        folder.mkdir(parents=True, exist_ok=True)
        for file in ours:
            shutil.copyfile(file, folder / file.name)
        print(f"Installed {folder}")


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="postlab", description="Train on your friends' Macs.")
    top = ap.add_subparsers(required=True, metavar="command")

    def add(group: Any, name: str, does: Any, say: str) -> argparse.ArgumentParser:
        p = group.add_parser(name, help=say, description=say)
        p.set_defaults(do=does)
        return p

    p = add(top, "start", start_script, "Run your own script or a program, connected to PostLab.")
    p.add_argument("script", help="a Python file, or another program")
    p.add_argument("arguments", nargs=argparse.REMAINDER, help="for the script")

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
    except PostLabError as e:
        print(e, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
