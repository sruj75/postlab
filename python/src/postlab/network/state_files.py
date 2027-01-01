"""A saved state in parts: some layers of it for one Mac, and one ordinary adapter from what all
Macs have (SPEC-split-model). Only files: nothing is computed."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from pathlib import Path

from safetensors import safe_open
from safetensors.numpy import save_file

from postlab import _types as types

ABOUT = "about.json"
CONFIG, WEIGHTS, ADAM = "adapter_config.json", "adapter_model.safetensors", "optimizer.safetensors"
_LAYER = re.compile(r"\.layers\.(\d+)\.")


def _of(layers: types.Layers, count: int) -> Callable[[str], bool]:
    """What comes after the last layer belongs to it."""

    def is_mine(name: str) -> bool:
        found = _LAYER.search(name)
        return layers[0] <= (int(found[1]) if found else count - 1) < layers[1]

    return is_mine


def _read(file: Path, names: Callable[[str], bool]) -> dict:
    with safe_open(file, "np") as f:
        return {n: f.get_tensor(n) for n in f.keys() if names(n)}  # noqa: SIM118


def _finish(to: Path, about: types.StateAbout, request: types.CreateSessionRequest) -> None:
    files = {}
    for name in (CONFIG, WEIGHTS, ADAM):
        if (file := to / name).is_file():
            with file.open("rb") as f:
                digest = hashlib.file_digest(f, "sha256").hexdigest()
            files[name] = types.StateFile(bytes=file.stat().st_size, sha256=digest)
    about = types.StateAbout(kind=about.kind, request=request, files=files)
    (to / ABOUT).write_text(about.model_dump_json())


def about_of(state: Path) -> types.StateAbout:
    return types.StateAbout.model_validate_json((state / ABOUT).read_text())


def layers_in(state: Path) -> int:
    """How many the model has."""
    with safe_open(state / WEIGHTS, "np") as f:
        return 1 + max(int(found[1]) for name in f.keys() if (found := _LAYER.search(name)))  # noqa: SIM118


def take(state: Path, layers: types.Layers, count: int, to: Path) -> Path:
    """Only these layers of a whole state."""
    about, mine = about_of(state), _of(layers, count)
    to.mkdir(mode=0o700, parents=True)
    (to / CONFIG).write_bytes((state / CONFIG).read_bytes())
    for name in (WEIGHTS, ADAM):
        if (state / name).is_file():
            save_file(_read(state / name, mine), to / name)
    _finish(to, about, about.request.model_copy(update={"layers": layers}))
    return to


def put_together(parts: list[tuple[Path, types.Layers]], count: int, to: Path) -> Path:
    """The whole state from the parts of several Macs, each with the layers to take from it."""
    to.mkdir(mode=0o700, parents=True)
    configs = [json.loads((folder / CONFIG).read_text()) for folder, _ in parts]
    names = sorted({name for c in configs for name in c["target_modules"]})
    (to / CONFIG).write_text(json.dumps({**configs[0], "target_modules": names}, indent=2))
    for name in (WEIGHTS, ADAM):
        found = {}
        for folder, layers in parts:
            if (folder / name).is_file():
                found |= _read(folder / name, _of(layers, count))
        if found:
            save_file(found, to / name)
    about = about_of(parts[0][0])
    _finish(to, about, about.request.model_copy(update={"layers": None}))
    return to
