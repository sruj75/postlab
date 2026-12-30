"""What this user has saved (SPEC-parity): scripts, their runs and the states of those, in one
SQLite file on this Mac. A script can list, copy, delete, download and bring in states, and no
other Mac has to be there for it.

The files are elsewhere: in the folder of the job that made them, or, if none did, beside this file.
They never change once they're whole, so a copy is only another name for the same file.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import secrets
import shutil
import sqlite3
import sys
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from safetensors import SafetensorError, safe_open

from postlab import _types as types
from postlab import models
from postlab.gateway.state_files import ABOUT, ADAM, CONFIG, WEIGHTS, about_of
from postlab.gateway.wire import Refused

if TYPE_CHECKING:
    from postlab.gateway.runs import Run, Runs, Saved, Script

NAME = re.compile(r"[\w.-]{1,64}")
SHORTEST_S, LONGEST_S = 3600, 10 * 365 * 24 * 3600
MOST_RECIPIENTS = 10
UPLOAD_FOR = timedelta(hours=1)
ONLY_KEPT = "This run only holds saved states. Nothing is trained in it."
# What the SDK's command line and the cookbook call the run that they make for a download. It gets
# no Mac: the files are here.
DOWNLOADS = ("tinker checkpoint download", "tinker_cookbook.weights.download")

Kind = Literal["weights", "sampler_weights", "external_weights"]


def now() -> datetime:
    return datetime.now(UTC)


def check_name(name: str) -> None:
    if not NAME.fullmatch(name) or set(name) == {"."}:
        raise Refused("A name can have letters, digits, dots, - and _, and up to 64 of them.")


def until(seconds: int | None) -> datetime | None:
    """When a state that's kept this long is deleted."""
    if seconds is None:
        return None
    if not SHORTEST_S <= seconds <= LONGEST_S:
        raise Refused("ttl_seconds can be from 3600 (an hour) to 10 years, or None: kept.")
    return now() + timedelta(seconds=seconds)


def size_of(folder: Path) -> int:
    return sum(f.stat().st_size for f in folder.iterdir() if f.name != ABOUT)


def link(source: Path, to: Path, leave_out: Iterable[str] = ()) -> Path:
    """The same files under a second name."""
    coming = to.with_name(to.name + ".coming")
    shutil.rmtree(coming, ignore_errors=True)
    coming.mkdir(mode=0o700, parents=True)
    for file in source.iterdir():
        if file.name not in leave_out:
            try:
                os.link(file, coming / file.name)
            except OSError:  # a disk that can't do that
                shutil.copyfile(file, coming / file.name)
    shutil.rmtree(to, ignore_errors=True)
    coming.rename(to)
    return to


class Shelf:
    def __init__(self, folder: Path, runs: Runs):
        """``folder``: PostLab's own, that of the jobs is in it."""
        self.runs, self.files = runs, folder / "saved"
        self.scripts: dict[str, Script] = {}  # also those from before PostLab was restarted
        self._copied: dict[str, str] = {}  # what was asked twice is done once
        self._uploads: dict[str, dict[str, Any]] = {}
        self._brought: dict[str, str] = {}
        folder.mkdir(parents=True, exist_ok=True)
        file = folder / "shelf.sqlite"
        self._db = sqlite3.connect(file, isolation_level=None, check_same_thread=False)
        os.chmod(file, 0o600)
        for table in ("scripts", "runs"):
            self._db.execute(
                f"CREATE TABLE IF NOT EXISTS {table} (id TEXT PRIMARY KEY, about TEXT)"
            )
        shutil.rmtree(self.files / "coming", ignore_errors=True)

    # Kept

    def _write(self, table: str, id_: str, about: dict[str, Any]) -> None:
        try:
            self._db.execute(f"REPLACE INTO {table} VALUES (?, ?)", (id_, json.dumps(about)))
        except sqlite3.Error as e:  # a full disk: it's still in memory
            print(f"not kept: {e}", file=sys.stderr, flush=True)

    def read(self, table: str) -> list[tuple[str, dict[str, Any]]]:
        rows = self._db.execute(f"SELECT id, about FROM {table} ORDER BY rowid").fetchall()
        return [(id_, json.loads(about)) for id_, about in rows]

    def keep_script(self, script: Script) -> None:
        self.scripts[script.id] = script
        self._write("scripts", script.id, script.to_keep())

    def keep_run(self, run: Run) -> None:
        self._write("runs", run.id, run.to_keep())

    def tidy(self) -> None:
        """Deletes what has expired, and forgets runs that were deleted in the app."""
        runs = self.runs
        for run in list(runs.runs.values()):
            only = run.made_only_for_states
            gone = run.home is not None and not run.home.is_dir() and not only
            if gone and run.id not in runs.going:
                for saved in run.states:
                    runs.saved.pop(saved.path, None)
                runs.runs.pop(run.id)
                self._db.execute("DELETE FROM runs WHERE id = ?", (run.id,))
        for saved in list(runs.saved.values()):
            if saved.expires is not None and saved.expires <= now():
                self.delete(saved)

    # States

    def saved(self, run_id: str, name: str) -> Saved:
        """``name``: with its kind, as in the path."""
        return self.runs.state(f"tinker://{run_id}/{name}")

    def delete(self, saved: Saved) -> None:
        run = saved.run
        self.runs.saved.pop(saved.path, None)
        run.states = [s for s in run.states if s is not saved]
        if saved.here is not None:
            shutil.rmtree(saved.here, ignore_errors=True)
        if run.team is not None and run.ended is None:
            self.runs.soon(run.team.forget_state(dict(saved.on)))
        saved.here, saved.on = None, {}
        if run.made_only_for_states and not run.states:
            shutil.rmtree(run.home, ignore_errors=True)  # its script may still save another
            self._db.execute("DELETE FROM runs WHERE id = ?", (run.id,))
        else:
            self.keep_run(run)

    def set_expiry(self, saved: Saved, seconds: int | None) -> None:
        saved.expires = until(seconds)
        self.keep_run(saved.run)

    def _put(self, run: Run, saved: Saved) -> str:
        saved.size = size_of(saved.here)
        run.states = [s for s in run.states if s.path != saved.path] + [saved]
        self.runs.saved[saved.path] = saved
        self.keep_run(run)
        return saved.path

    def _run_for(
        self, base_model: str, lora: dict[str, Any], project: str | None, where: Any = None
    ) -> Run:
        """One that nothing is trained in: a state always belongs to a run."""
        script, number = where or (self.runs.script(None, None, project=project), 0)
        run = self.runs.create(script.id, number, base_model, lora, None)
        run.only_for_states(self.home_of(run), ONLY_KEPT)
        return run

    def home_of(self, run: Run) -> Path:
        """For one that no job belongs to."""
        return self.files / run.id.replace(":", "-")

    async def copy(self, b: dict[str, Any], key: str | None) -> str:
        if key in self._copied:
            return self._copied[key]
        saved, expires = self.runs.state(b["source_path"]), until(b.get("ttl_seconds"))
        here = await saved.run.state_here(saved)
        where = None
        if b.get("session_id"):
            where = self.runs.script_of(b["session_id"]), b["model_seq_id"]
        of = saved.run
        run = self._run_for(of.base_model, of.lora, b.get("destination_project_id"), where)
        run.line, run.metadata = of.line, of.metadata
        copy = saved.copy_for(run, expires)
        copy.here = link(here, run.folder_of(copy.kind, copy.name))
        path = self._put(run, copy)
        if key is not None:
            self._copied[key] = path
        return path

    # Files for other programs, and from them

    async def export(self, run: Run, source: Path, name: str, b: dict[str, Any]) -> str:
        """An adapter as others read it, from a state that is here."""
        from postlab.gateway.runs import Saved

        locked = b.get("age_encryption_recipients") or []
        saved = Saved(run, "external_weights", name, None, expires=until(b.get("ttl_seconds")))
        folder = run.folder_of(saved.kind, name)
        if locked:
            link(source, folder, leave_out=(ADAM, ABOUT, CONFIG, WEIGHTS))
            lock(source / WEIGHTS, folder / f"{WEIGHTS}.age", locked)
            plain = folder / CONFIG
            plain.write_bytes(self._config(source, run.base_model))
            lock(plain, folder / f"{CONFIG}.age", locked)
            plain.unlink()
        else:
            as_weights(link(source, folder, leave_out=(ADAM,)))
        saved.here = folder
        return self._put(run, saved)

    @staticmethod
    def _config(state: Path, base_model: str) -> bytes:
        """With the model's own name, not that of the smaller file that a Mac loads."""
        config = json.loads((state / CONFIG).read_text())
        return json.dumps({**config, "base_model_name_or_path": base_model}, indent=2).encode()

    def files_of(self, saved: Saved) -> list[str]:
        if saved.here is None:
            raise Refused(f"{saved.path} isn't on this Mac.")
        return sorted(f.name for f in saved.here.iterdir() if f.name not in (ABOUT, ADAM))

    def file(self, saved: Saved, name: str) -> bytes | Path:
        if name not in self.files_of(saved):
            raise Refused(f"{saved.path} has no {name}.")
        if name == CONFIG:
            return self._config(saved.here, saved.run.base_model)
        return saved.here / name

    def begin_upload(self, b: dict[str, Any]) -> str:
        lora = b.get("lora_config") or {}
        try:
            models.file_for(b["base_model"])
        except ValueError as e:
            raise Refused(str(e)) from None
        upload = secrets.token_hex(8)
        self._uploads[upload] = {
            "base_model": b["base_model"],
            "lora": {k: v for k, v in lora.items() if v is not None and k != "type"},
            "project": b.get("destination_project_id"),
            "expires": now() + UPLOAD_FOR,
        }
        return upload

    def coming(self, upload: str, name: str) -> Path:
        if upload not in self._uploads or name not in (CONFIG, WEIGHTS):
            raise Refused("PostLab doesn't wait for this file.")
        folder = self.files / "coming" / upload
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        return folder / name

    async def end_upload(self, upload: str) -> str:
        from postlab.gateway.runs import Saved

        if upload in self._brought:
            return self._brought[upload]
        if upload not in self._uploads:
            raise Refused("PostLab doesn't know this upload. Begin again.")
        about, folder = self._uploads[upload], self.files / "coming" / upload
        request = await asyncio.to_thread(_check, folder, about["base_model"], about["lora"])
        if upload in self._brought:  # asked twice at once
            return self._brought[upload]
        lora = request.model_dump(include={"rank", "train_mlp", "train_attn", "train_unembed"})
        run = self._run_for(about["base_model"], lora, about["project"])
        saved = Saved(run, "external_weights", "uploaded", None)
        saved.here = run.folder_of(saved.kind, saved.name)
        saved.here.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        folder.rename(saved.here)
        del self._uploads[upload]
        self._brought[upload] = self._put(run, saved)
        return self._brought[upload]


def _check(folder: Path, base_model: str, lora: dict[str, Any]) -> types.CreateSessionRequest:
    """Files that someone else made: only what a Mac can go on from gets in."""
    if missing := [name for name in (CONFIG, WEIGHTS) if not (folder / name).is_file()]:
        raise Refused(f"{missing[0]} hasn't been uploaded.")
    try:
        config = json.loads((folder / CONFIG).read_text())
        with safe_open(folder / WEIGHTS, "np") as f:
            shapes = {n: tuple(f.get_slice(n).get_shape()) for n in f.keys()}  # noqa: SIM118
    except (ValueError, SafetensorError):
        raise Refused("PostLab reads only adapters in JSON and safetensors.") from None
    if not isinstance(config, dict):
        raise Refused(f"{CONFIG} isn't an adapter's.")
    file, rank = models.file_for(base_model), lora.get("rank", 32)
    if config.get("base_model_name_or_path") not in (base_model, file):
        raise Refused(f"{CONFIG} is of {config.get('base_model_name_or_path')}, not {base_model}.")
    if config.get("r") != rank:
        raise Refused(f"{CONFIG} has rank {config.get('r')}, not {rank}.")
    halves = {"lora_A": 0, "lora_B": 1}
    for name, shape in shapes.items():
        half = next((axis for word, axis in halves.items() if f".{word}." in name), None)
        if half is None or len(shape) != 2 or shape[half] != rank:
            raise Refused(f"{WEIGHTS}: {name} isn't part of an adapter with rank {rank}.")
    if not shapes:
        raise Refused(f"{WEIGHTS} is empty.")
    (folder / CONFIG).write_text(json.dumps({**config, "base_model_name_or_path": file}, indent=2))
    parts = ("train_mlp", "train_attn", "train_unembed")
    request = types.CreateSessionRequest(
        base_model=file,
        rank=rank,
        lora_alpha=config.get("lora_alpha"),
        seed=lora.get("seed"),
        **{part: lora[part] for part in parts if part in lora},
    )
    files = {}
    for name in (CONFIG, WEIGHTS):
        with (folder / name).open("rb") as f:
            digest = hashlib.file_digest(f, "sha256").hexdigest()
        files[name] = types.StateFile(bytes=(folder / name).stat().st_size, sha256=digest)
    about = types.StateAbout(kind="sampler_weights", request=request, files=files)
    (folder / ABOUT).write_text(about.model_dump_json())
    return request


def as_weights(folder: Path) -> None:
    """An adapter without Adam's memory is what one samples from, to the Macs."""
    about = about_of(folder)
    files = {name: file for name, file in about.files.items() if name != ADAM}
    about = about.model_copy(update={"kind": "sampler_weights", "files": files})
    (folder / ABOUT).unlink()  # it may be another state's too
    (folder / ABOUT).write_text(about.model_dump_json())


def lock(source: Path, to: Path, recipients: list[str]) -> None:
    """So that only who has one of these keys can read it (age, filippo.io/age)."""
    import pyrage

    if len(recipients) > MOST_RECIPIENTS:
        raise Refused(f"Up to {MOST_RECIPIENTS} age_encryption_recipients.")
    keys = []
    for text in recipients:
        kind = pyrage.x25519 if text.startswith("age1") else pyrage.ssh
        try:
            keys.append(kind.Recipient.from_str(text))
        except pyrage.RecipientError:
            raise Refused(f"{text[:20]}… isn't a key that age knows.") from None
    pyrage.encrypt_file(str(source), str(to), keys)
