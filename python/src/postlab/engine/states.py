"""A saved state on its way to or from this Mac (SPEC-engine: Checkpoints).

It leaves file by file. It comes in pieces, into a session folder of its own, and is only there
once all of it is: whole, only numbers, and belonging together. Whether it fits the model shows when
that is loaded. Nothing that comes in is ever run.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import shutil
from pathlib import Path

from safetensors import SafetensorError, safe_open

from postlab import _types as types
from postlab.engine.checkpoints import (
    ADAPTER_CONFIG,
    ADAPTER_WEIGHTS,
    CREATE_REQUEST,
    OPTIMIZER,
    CheckpointRef,
    Store,
)
from postlab.engine.errors import APIError

NAME = "moved"
COMING = ".coming"
FILES = {
    "weights": (ADAPTER_CONFIG, ADAPTER_WEIGHTS, OPTIMIZER),
    "sampler_weights": (ADAPTER_CONFIG, ADAPTER_WEIGHTS),
}
MOST_BYTES = {ADAPTER_CONFIG: 64 * 2**10}  # the others: as much as there's room for
KEEP_FREE = 2 * 2**30


def bad(message: str) -> APIError:
    return APIError(422, "invalid_request", message)


def digest(file: Path) -> str:
    with file.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def about(store: Store, path: str) -> types.StateAbout:
    """What there is to fetch."""
    ref, request = store.read_request(path)
    files = {
        name: types.StateFile(bytes=(ref.dir / name).stat().st_size, sha256=digest(ref.dir / name))
        for name in FILES[ref.kind]
        if (ref.dir / name).is_file()
    }
    return types.StateAbout(kind=ref.kind, request=request, files=files)


def file_of(store: Store, path: str, name: str) -> Path:
    ref = store.existing(path)
    if name not in FILES[ref.kind] or not (ref.dir / name).is_file():
        raise bad(f"{path} has no {name}.")
    store.touch(ref.session_id)
    return ref.dir / name


def _coming(store: Store, path: str) -> tuple[CheckpointRef, Path]:
    ref = store.resolve(path)
    folder = ref.dir.parent / COMING
    if ref.name != NAME or not folder.is_dir():
        raise bad("Nothing is on its way here under this name.")
    return ref, folder


def expect(store: Store, what: types.StateAbout, owner: str) -> str:
    """Room for a state that's about to come. Another one of theirs that never arrived is gone."""
    if not set(what.files) <= set(FILES[what.kind]):
        raise bad("A state has only its known files.")
    for name, file in what.files.items():
        if file.bytes > MOST_BYTES.get(name, file.bytes):
            raise bad(f"{name} is too big.")
    if sum(f.bytes for f in what.files.values()) + KEEP_FREE > shutil.disk_usage(store.root).free:
        raise APIError(507, "disk_full", "This Mac's disk has no room for it.")
    for folder in store.root.glob(f"*/*/{COMING}"):
        if store.owner(folder.parent.parent.name) == owner:
            store.delete(folder.parent.parent.name)
    sid = "s_" + secrets.token_hex(6)
    store.open_session(sid, owner)
    folder = store.session_dir(sid) / what.kind / COMING
    folder.mkdir(mode=0o700, parents=True)
    (folder / "about.json").write_text(what.model_dump_json())
    for name, file in what.files.items():
        with (folder / name).open("wb") as f:
            f.truncate(file.bytes)
    return f"postlab://{sid}/{what.kind}/{NAME}"


def piece(store: Store, path: str, name: str, offset: int, data: bytes) -> None:
    ref, folder = _coming(store, path)
    file = folder / name
    if name not in FILES[ref.kind] or not file.is_file():
        raise bad(f"No {name} is on its way here.")
    if not 0 <= offset <= offset + len(data) <= file.stat().st_size:
        raise bad(f"This piece doesn't belong to {name}.")
    with file.open("r+b") as f:
        f.seek(offset)
        f.write(data)
    store.touch(ref.session_id)


def _shapes(file: Path) -> dict[str, tuple[int, ...]]:
    """Only its table of contents is read."""
    with safe_open(file, "pt") as f:
        return {name: tuple(f.get_slice(name).get_shape()) for name in f.keys()}  # noqa: SIM118


def _check(folder: Path, what: types.StateAbout) -> None:
    for name, file in what.files.items():
        if digest(folder / name) != file.sha256:
            raise bad(f"{name} isn't whole.")
    if missing := {ADAPTER_CONFIG, ADAPTER_WEIGHTS} - set(what.files):
        raise bad(f"{min(missing)} is missing.")
    try:
        config = json.loads((folder / ADAPTER_CONFIG).read_text())
        weights = _shapes(folder / ADAPTER_WEIGHTS)
        optimizer = _shapes(folder / OPTIMIZER) if OPTIMIZER in what.files else {}
    except (ValueError, SafetensorError):
        raise bad("Only safetensors and JSON.") from None
    if not isinstance(config, dict) or (
        config.get("base_model_name_or_path") != what.request.base_model
    ):
        raise bad(f"{ADAPTER_CONFIG} is of another model.")
    for full, shape in optimizer.items():
        name, _, key = full.rpartition("/")
        if shape != {"step": ()}.get(key, weights.get(name)):
            raise bad(f"{OPTIMIZER} doesn't belong to these weights.")


def arrived(store: Store, path: str) -> str:
    """All of it is here: from now on it's a saved state like any other."""
    ref = store.resolve(path)
    if ref.dir.is_dir():
        return path  # asked twice
    ref, folder = _coming(store, path)
    what = types.StateAbout.model_validate_json((folder / "about.json").read_text())
    _check(folder, what)
    (folder / CREATE_REQUEST).write_text(what.request.model_dump_json())
    (folder / "about.json").unlink()
    os.replace(folder, ref.dir)
    store.touch(ref.session_id)
    return path
