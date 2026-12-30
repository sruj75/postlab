"""Checkpoints on disk (SPEC-engine: Checkpoints, Names).

Layout, under the sessions root (``~/Library/Application Support/PostLab/host/sessions``)::

    <sid>/last_used                       mtime = when the session was last used
    <sid>/owner                           whose it is: a person's ID, or empty for this Mac's own
    <sid>/weights/<name>/                 save_state: adapter + optimizer
    <sid>/sampler_weights/<name>/         save_weights_for_sampler: adapter only

Every adapter folder holds ``adapter_model.safetensors`` and ``adapter_config.json`` in PEFT's
format, and ``postlab.json``, the create request, which isn't part of the download. Renters refer
to checkpoints by ``postlab://<sid>/<kind>/<name>``. Every path is checked against strict
patterns and then resolved, and must stay inside its session folder. Files are only safetensors
and JSON, so loading a checkpoint never runs code.
"""

from __future__ import annotations

import gzip
import io
import json
import os
import re
import secrets
import shutil
import tarfile
import time
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path

import torch
from safetensors.torch import load_file, save_file

from postlab.engine.errors import APIError
from postlab.engine.session import Session

ADAPTER_WEIGHTS = "adapter_model.safetensors"
ADAPTER_CONFIG = "adapter_config.json"
ADAPTER_FILES = (ADAPTER_CONFIG, ADAPTER_WEIGHTS)
OPTIMIZER = "optimizer.safetensors"
CREATE_REQUEST = "postlab.json"
LAST_USED = "last_used"
OWNER = "owner"
HERE = ""  # a program on this Mac, which may see everything
KINDS = ("weights", "sampler_weights")
TTL_SECONDS = 24 * 3600
REMEMBERED = 64

_NAME = re.compile(r"[\w.-]{1,64}", re.ASCII)
_SESSION_ID = re.compile(r"s_[0-9a-f]{6,32}")
_PATH = re.compile(r"postlab://([^/]+)/([^/]+)/([^/]+)")


def default_root() -> Path:
    return Path.home() / "Library" / "Application Support" / "PostLab" / "host" / "sessions"


def check_name(name: str) -> str:
    if not _NAME.fullmatch(name) or name in (".", ".."):
        raise APIError(422, "invalid_request", "name must match [A-Za-z0-9_.-]{1,64}")
    return name


def is_session_id(value: str) -> bool:
    return _SESSION_ID.fullmatch(value) is not None


@dataclass(frozen=True)
class CheckpointRef:
    session_id: str
    kind: str
    name: str
    dir: Path

    @property
    def path(self) -> str:
        return f"postlab://{self.session_id}/{self.kind}/{self.name}"


class Store:
    def __init__(self, root: Path):
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(root, 0o700)
        self.root = root.resolve()
        self._were: OrderedDict[str, str] = OrderedDict()  # whose the deleted ones were

    # --- paths ---

    def session_dir(self, session_id: str) -> Path:
        if not is_session_id(session_id):
            raise APIError(404, "session_not_found", f"No session {session_id} on this host.")
        return self.root / session_id

    def resolve(self, path: str) -> CheckpointRef:
        m = _PATH.fullmatch(path)
        if m is None or not is_session_id(m[1]) or m[2] not in KINDS:
            raise APIError(
                422, "invalid_request", "path must look like postlab://<sid>/<kind>/<name>"
            )
        sid, kind, name = m[1], m[2], check_name(m[3])
        base = self.root / sid
        target = (base / kind / name).resolve()
        if not target.is_relative_to(base.resolve()) or target.parent.name != kind:
            raise APIError(422, "invalid_request", "path leaves the session folder")
        return CheckpointRef(sid, kind, name, target)

    def existing(self, path: str) -> CheckpointRef:
        ref = self.resolve(path)
        if not all((ref.dir / f).is_file() for f in ADAPTER_FILES):
            raise APIError(404, "checkpoint_not_found", f"No checkpoint at {path}.")
        return ref

    # --- session folders ---

    def open_session(self, session_id: str, owner: str = HERE) -> None:
        d = self.session_dir(session_id)
        d.mkdir(mode=0o700, exist_ok=True)
        (d / OWNER).write_text(owner)
        self.touch(session_id)

    def owner(self, session_id: str) -> str | None:
        """None: there's no such session, or it's from before they had owners."""
        try:
            return (self.session_dir(session_id) / OWNER).read_text()
        except OSError:
            return self._were.get(session_id)

    def owned(self) -> dict[str, str]:
        """The sessions of other people, with whose they are."""
        ids = [d.name for d in self.root.iterdir() if is_session_id(d.name)]
        return {sid: owner for sid in ids if (owner := self.owner(sid))}

    def touch(self, session_id: str) -> None:
        marker = self.session_dir(session_id) / LAST_USED
        marker.touch()
        os.utime(marker)

    def delete(self, session_id: str) -> bool:
        d = self.session_dir(session_id)
        if not d.is_dir():
            return False
        if owner := self.owner(session_id):  # so they can still be told that it was stopped
            self._were[session_id] = owner
            while len(self._were) > REMEMBERED:
                self._were.popitem(last=False)
        shutil.rmtree(d)
        return True

    def delete_state(self, path: str) -> None:
        shutil.rmtree(self.existing(path).dir)

    def cleanup(self, keep: set[str], now: float | None = None) -> list[str]:
        """Delete session folders unused for 24 hours, except those in ``keep``."""
        now = time.time() if now is None else now
        removed = []
        for d in sorted(self.root.iterdir()):
            if not d.is_dir() or d.is_symlink() or not is_session_id(d.name) or d.name in keep:
                continue
            marker = d / LAST_USED
            last = marker.stat().st_mtime if marker.exists() else d.stat().st_mtime
            if now - last > TTL_SECONDS:
                shutil.rmtree(d)
                removed.append(d.name)
        return removed

    # --- save and load ---

    def save(self, session: Session, kind: str, name: str) -> str:
        """Write the checkpoint to a temp folder, then swap it into place."""
        ref = self.resolve(f"postlab://{session.session_id}/{kind}/{check_name(name)}")
        parent = ref.dir.parent
        parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        tmp = parent / f".tmp-{name}-{secrets.token_hex(4)}"
        tmp.mkdir(mode=0o700)
        try:
            save_file(session.adapter_weights(), tmp / ADAPTER_WEIGHTS)
            (tmp / ADAPTER_CONFIG).write_text(json.dumps(session.adapter_config(), indent=2))
            (tmp / CREATE_REQUEST).write_text(session.request.model_dump_json())
            state = session.optimizer_state() if kind == "weights" else None
            if state is not None:
                save_file(state, tmp / OPTIMIZER)
            old = None
            if ref.dir.exists():
                old = parent / f".old-{name}-{secrets.token_hex(4)}"
                ref.dir.rename(old)
            tmp.rename(ref.dir)
        except BaseException:
            shutil.rmtree(tmp, ignore_errors=True)
            raise
        if old is not None:
            shutil.rmtree(old)
        self.touch(session.session_id)
        return ref.path

    def read_request(self, path: str) -> tuple[CheckpointRef, dict]:
        """The checkpoint and the create request saved with it (for ``from_state``)."""
        ref = self.existing(path)
        try:
            return ref, json.loads((ref.dir / CREATE_REQUEST).read_text())
        except (OSError, ValueError):
            raise APIError(422, "invalid_request", "checkpoint has no PostLab metadata") from None

    def read_adapter(self, path: str) -> tuple[dict, dict[str, torch.Tensor]]:
        """Any checkpoint's adapter config and weights (for sampling with ``model_path``)."""
        ref = self.existing(path)
        config = json.loads((ref.dir / ADAPTER_CONFIG).read_text())
        weights = load_file(ref.dir / ADAPTER_WEIGHTS)
        self.touch(ref.session_id)
        return config, weights

    def restore(self, session: Session, ref: CheckpointRef, with_optimizer: bool) -> None:
        """A session with some of the layers takes its own from a state of the whole model."""
        whole = session.held.is_whole
        weights = load_file(ref.dir / ADAPTER_WEIGHTS)
        session.load_adapter_weights(
            {k: v for k, v in weights.items() if whole or k in session.params}
        )
        if with_optimizer and (ref.dir / OPTIMIZER).is_file():
            state = load_file(ref.dir / OPTIMIZER)
            session.load_optimizer_state(
                {k: v for k, v in state.items() if whole or k.rpartition("/")[0] in session.params}
            )
        self.touch(ref.session_id)

    def archive(self, path: str) -> tuple[str, bytes]:
        """A ``.tar.gz`` with exactly the two adapter files, flat, with neutral metadata. The same
        checkpoint always gives the same bytes, so a download can continue where it stopped."""
        ref = self.existing(path)
        buf = io.BytesIO()
        with (
            gzip.GzipFile(filename="", fileobj=buf, mode="wb", mtime=0) as gz,
            tarfile.open(fileobj=gz, mode="w") as tar,
        ):
            for fname in ADAPTER_FILES:
                data = (ref.dir / fname).read_bytes()
                info = tarfile.TarInfo(fname)
                info.size, info.mode, info.mtime = len(data), 0o644, 0
                tar.addfile(info, io.BytesIO(data))
        self.touch(ref.session_id)
        return f"{ref.name}.tar.gz", buf.getvalue()
