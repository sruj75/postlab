"""A small model file with only some of the layers, from a big one on Hugging Face. Only their part
of it is downloaded, layer by layer, and kept beside the Hugging Face cache for the next time.

In the small file the layers count from 0, and what turns words into numbers and back is only there
where it's used: with the first layers and the last. Loading a big file and dropping layers doesn't
work, since the whole wouldn't fit, and the 4-bit loader doesn't take layers with other names.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import struct
import tempfile
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from postlab.engine.errors import APIError
from postlab.engine.part import Held, Layers, check

READ, NORM, SCORE = "model.embed_tokens.weight", "model.norm.weight", "lm_head.weight"
SMALL = ["config.json", "tokenizer*", "*.jinja", "vocab.json", "merges.txt", "special_*"]
INDEX = "model.safetensors.index.json"
KNOWN = {"llama", "qwen2", "qwen3"}  # their layers have these names, and nothing between them
_LAYER = re.compile(r"model\.layers\.(\d+)\.")
GAP = 256 * 1024  # it's quicker to download these bytes too than to ask twice
AT_ONCE = 6
TRIES = 8

Table = dict[str, dict[str, Any]]  # name → dtype, shape, data_offsets


@dataclass(frozen=True)
class _File:
    """One of the big model's files: here, or only its table of contents."""

    name: str
    table: Table
    start: int  # of the data
    here: Path | None


def load_config(base_model: str) -> tuple[Path, dict[str, Any]]:
    from huggingface_hub import snapshot_download

    folder = Path(snapshot_download(base_model, allow_patterns=[*SMALL, INDEX]))
    return folder, json.loads((folder / "config.json").read_text())


def _table(read: Callable[[int, int], bytes]) -> tuple[Table, int]:
    size = struct.unpack("<Q", read(0, 8))[0]
    if size > 64 * 2**20:
        raise ValueError("not a safetensors file")
    table = json.loads(read(8, 8 + size))
    table.pop("__metadata__", None)
    return table, 8 + size


def _files(base_model: str, folder: Path) -> list[_File]:
    index = folder / INDEX
    names = ["model.safetensors"]
    if index.is_file():
        names = sorted(set(json.loads(index.read_text())["weight_map"].values()))
    found = []
    for name in names:
        here = folder / name if (folder / name).is_file() else None
        if here is not None:
            with here.open("rb") as f:

                def read(start: int, end: int, f=f) -> bytes:
                    f.seek(start)
                    return f.read(end - start)

                found.append(_File(name, *_table(read), here))
        else:
            url = _url(base_model, folder, name)
            found.append(_File(name, *_table(lambda a, b, url=url: _get(url, a, b)), None))
    return found


def _url(base_model: str, folder: Path, name: str) -> str:
    from huggingface_hub import hf_hub_url

    return hf_hub_url(base_model, name, revision=folder.name)  # the same version as the config


def _get(url: str, start: int, end: int, sink: Callable[[int, bytes], None] | None = None) -> bytes:
    """These bytes of a file. What has arrived isn't asked for again."""
    whole, at, wait = bytearray(), start, 0.5
    for attempt in range(TRIES):
        try:
            headers = {"Range": f"bytes={at}-{end - 1}"}
            with httpx.stream("GET", url, headers=headers, follow_redirects=True, timeout=30) as r:
                if r.status_code != 206:
                    r.raise_for_status()
                    raise httpx.TransportError("the whole file came instead of a part")
                for data in r.iter_bytes(2**20):
                    if sink is None:
                        whole += data
                    else:
                        sink(at - start, data)
                    at += len(data)
            if at == end:
                return bytes(whole)
        except httpx.HTTPStatusError as e:
            if e.response.status_code < 500 and e.response.status_code != 429:
                raise
        except httpx.TransportError:
            pass
        if attempt < TRIES - 1:
            time.sleep(wait := min(wait * 2, 20))
    raise APIError(503, "unavailable", "A part of the model couldn't be downloaded.")


def _runs(spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """The same bytes in fewer pieces."""
    runs: list[tuple[int, int]] = []
    for start, end in sorted(spans):
        if runs and start - runs[-1][1] <= GAP:
            runs[-1] = runs[-1][0], max(end, runs[-1][1])
        else:
            runs.append((start, end))
    return runs


def _bring(url: str, file: _File, names: list[str], to: Path) -> None:
    """Some of its tensors into a file of their own, which is only there once all of it is."""
    spans = [tuple(file.table[n]["data_offsets"]) for n in names]
    where, at = {}, 0
    for n, (start, end) in zip(names, spans, strict=True):
        where[n] = {**file.table[n], "data_offsets": [at, at + end - start]}
        at += end - start
    head = _head(where)
    to.parent.mkdir(parents=True, exist_ok=True)
    fd, coming = tempfile.mkstemp(dir=to.parent, suffix=".coming")
    try:
        os.truncate(fd, len(head) + at)
        os.pwrite(fd, head, 0)

        def fetch(run: tuple[int, int]) -> None:
            data = _get(url, file.start + run[0], file.start + run[1])
            for n, (start, end) in zip(names, spans, strict=True):
                if run[0] <= start and end <= run[1]:
                    piece = data[start - run[0] : end - run[0]]
                    os.pwrite(fd, piece, len(head) + where[n]["data_offsets"][0])

        with ThreadPoolExecutor(AT_ONCE) as pool:
            list(pool.map(fetch, _runs(spans)))
        os.replace(coming, to)
    finally:
        os.close(fd)
        Path(coming).unlink(missing_ok=True)


def _head(table: Table) -> bytes:
    text = json.dumps(table, separators=(",", ":")).encode()
    text += b" " * (-len(text) % 8)
    return struct.pack("<Q", len(text)) + text


def wanted(names: list[str], held: Held) -> dict[str, str]:
    """What the small file has: name in the big one → name in the small one."""
    (first, last), found = held.layers, {}
    for name in names:
        if (m := _LAYER.match(name)) is not None:
            if first <= int(m[1]) < last:
                found[name] = f"model.layers.{int(m[1]) - first}.{name[m.end() :]}"
        elif name == NORM:
            found[name] = name
        elif name == READ:
            if first == 0 or (held.tied and last == held.count):
                found[name] = READ
        elif name == SCORE:
            if last == held.count and first != 0 and not held.tied:
                found[name] = READ  # the small model reads and scores with the same numbers
        else:
            raise APIError(422, "invalid_request", f"PostLab can't split a model with {name}.")
    return found


def bytes_of(base_model: str, layers: Layers) -> int:
    """How big the small model's weights will be."""
    folder, config = load_config(base_model)
    held = Held(layers, config["num_hidden_layers"], config.get("tie_word_embeddings", False), 0)
    table = {n: about for f in _files(base_model, folder) for n, about in f.table.items()}
    spans = [table[n]["data_offsets"] for n in wanted(list(table), held)]
    return sum(end - start for start, end in spans)


def write(base_model: str, layers: Layers, to: Path) -> Held:
    """The small model into the folder ``to``: its config, its weights and the tokenizer."""
    folder, config = load_config(base_model)
    if config["model_type"] not in KNOWN:
        raise APIError(422, "invalid_request", f"PostLab can't split {base_model}.")
    count, vocab = config["num_hidden_layers"], config["vocab_size"]
    check(layers, (0, count))
    held = Held(layers, count, config.get("tie_word_embeddings", False), vocab)
    config |= {"num_hidden_layers": layers[1] - layers[0], "tie_word_embeddings": True}
    if config.get("layer_types"):
        config["layer_types"] = config["layer_types"][slice(*layers)]
    files = _files(base_model, folder)
    names = wanted([n for f in files for n in f.table], held)
    if READ not in names.values():  # layers in the middle see no words
        config |= {"vocab_size": 1, "pad_token_id": None, "bos_token_id": None}
        config["eos_token_id"] = None
    for file in folder.iterdir():
        if file.name not in ("config.json", INDEX) and file.suffix != ".safetensors":
            shutil.copyfile(file, to / file.name)
    (to / "config.json").write_text(json.dumps(config))
    _write_weights(base_model, folder, files, names, config, to / "model.safetensors")
    return held


def _write_weights(
    base_model: str,
    folder: Path,
    files: list[_File],
    names: dict[str, str],
    config: dict[str, Any],
    to: Path,
) -> None:
    sources: list[tuple[Path, int, Table]] = []  # files that are here, and what's taken from each
    for file in files:
        mine = [n for n in file.table if n in names]
        if file.here is not None:
            sources.append((file.here, file.start, {n: file.table[n] for n in mine}))
            continue
        together: dict[str, list[str]] = {}
        for n in mine:
            m = _LAYER.match(n)
            together.setdefault(f"layer-{int(m[1]):03}" if m else n, []).append(n)
        for part, tensors in together.items():
            kept = _kept(base_model, folder.name) / f"{part}-{file.name}"
            if not kept.is_file():
                _bring(_url(base_model, folder, file.name), file, tensors, kept)
            with kept.open("rb") as f:
                table, start = _table(lambda a, b, f=f: (f.seek(a), f.read(b - a))[1])
            sources.append((kept, start, table))
    table, at = {}, 0
    if READ not in names.values():
        at = 2 * config["hidden_size"]
        about = {"dtype": "F16", "shape": [1, config["hidden_size"]]}
        table[READ] = {**about, "data_offsets": [0, at]}
    order = []
    for path, start, tensors in sources:
        for n, about in sorted(tensors.items(), key=lambda t: t[1]["data_offsets"][0]):
            a, b = about["data_offsets"]
            table[names[n]] = {**about, "data_offsets": [at, at + b - a]}
            order.append((path, start + a, b - a))
            at += b - a
    with to.open("wb") as out:
        out.write(_head(table))
        if READ not in names.values():
            out.write(bytes(2 * config["hidden_size"]))
        opened = {path: path.open("rb") for path, _, _ in order}
        try:
            for path, start, size in order:
                opened[path].seek(start)
                out.write(opened[path].read(size))
        finally:
            for f in opened.values():
                f.close()


def _kept(base_model: str, version: str) -> Path:
    from huggingface_hub.constants import HF_HOME

    return Path(HF_HOME) / "postlab-parts" / base_model.replace("/", "--") / version
