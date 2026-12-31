"""A small file with some layers of a big model, of which only their part is downloaded."""

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
import torch
from safetensors.torch import load_file, save_file

from postlab.engine import part_file
from postlab.engine.errors import APIError

COUNT, WIDTH, WORDS = 6, 8, 40


def big_model(folder, tied):
    """In two files, with a gap in each layer's bytes."""
    tensors = {
        "model.embed_tokens.weight": torch.rand(WORDS, WIDTH, dtype=torch.bfloat16),
        "model.norm.weight": torch.rand(WIDTH, dtype=torch.bfloat16),
    }
    if not tied:
        tensors["lm_head.weight"] = torch.rand(WORDS, WIDTH, dtype=torch.bfloat16)
    for i in range(COUNT):
        for name, kind in (("self_attn.q_proj.weight", torch.uint8), ("mlp.x.absmax", torch.float)):
            data = torch.arange(200_000) % 250 + i
            tensors[f"model.layers.{i}.{name}"] = data.to(kind)
    names = sorted(tensors)
    halves = {"model-1.safetensors": names[::2], "model-2.safetensors": names[1::2]}
    folder.mkdir(parents=True)
    for file, mine in halves.items():
        save_file({n: tensors[n] for n in mine}, folder / file)
    index = {"weight_map": {n: file for file, mine in halves.items() for n in mine}}
    (folder / part_file.INDEX).write_text(json.dumps(index))
    config = {
        "model_type": "qwen3",
        "num_hidden_layers": COUNT,
        "vocab_size": WORDS,
        "hidden_size": WIDTH,
        "tie_word_embeddings": tied,
        "layer_types": [f"kind {i}" for i in range(COUNT)],
        "pad_token_id": 39,
    }
    (folder / "config.json").write_text(json.dumps(config))
    (folder / "tokenizer.json").write_text("{}")
    return tensors


class Hub:
    """Serves parts of files, and hangs up in the middle of the first few big ones."""

    def __init__(self, folder):
        hub, self.sent, self.cuts = self, 0, 3

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                data = (folder / self.path.lstrip("/")).read_bytes()
                a, b = map(int, re.fullmatch(r"bytes=(\d+)-(\d+)", self.headers["Range"]).groups())
                part = data[a : b + 1]
                self.send_response(206)
                self.send_header("Content-Length", str(len(part)))
                self.end_headers()
                if len(part) > 100_000 and hub.cuts:
                    hub.cuts -= 1
                    part = part[: len(part) // 3]
                self.wfile.write(part)
                hub.sent += len(part)

            def log_message(self, *_):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def url(self, _model, _folder, name):
        return f"http://127.0.0.1:{self.server.server_port}/{name}"


@pytest.fixture(params=[True, False], ids=["tied", "untied"])
def hub(request, tmp_path, monkeypatch):
    """Only the config and the index are on this Mac."""
    hub_folder, here = tmp_path / "hub", tmp_path / "here" / "v1"
    tensors = big_model(hub_folder, request.param)
    here.mkdir(parents=True)
    for name in ("config.json", part_file.INDEX, "tokenizer.json"):
        (here / name).write_bytes((hub_folder / name).read_bytes())
    server = Hub(hub_folder)
    monkeypatch.setattr(part_file, "_url", server.url)
    monkeypatch.setattr(part_file, "_kept", lambda *_: tmp_path / "kept")
    monkeypatch.setattr(part_file.time, "sleep", lambda _: None)
    config = json.loads((here / "config.json").read_text())
    monkeypatch.setattr(part_file, "load_config", lambda _: (here, dict(config)))
    server.tensors, server.tied, server.here, server.folder = (
        tensors,
        request.param,
        here,
        hub_folder,
    )
    yield server
    server.server.shutdown()


@pytest.mark.parametrize("layers", [(0, 2), (2, 5), (4, 6)], ids=["first", "middle", "last"])
def test_only_these_layers_come_and_they_are_whole(hub, tmp_path, layers):
    to = tmp_path / "small"
    to.mkdir()
    held = part_file.write("unsloth/big-bnb-4bit", layers, to)
    assert (held.layers, held.count, held.tied, held.words) == (layers, COUNT, hub.tied, WORDS)
    small, big = load_file(to / "model.safetensors"), hub.tensors
    for i in range(*layers):
        for name in ("self_attn.q_proj.weight", "mlp.x.absmax"):
            assert torch.equal(
                small[f"model.layers.{i - layers[0]}.{name}"], big[f"model.layers.{i}.{name}"]
            )
    assert len(small) == 2 * (layers[1] - layers[0]) + 2
    config = json.loads((to / "config.json").read_text())
    assert config["layer_types"] == [f"kind {i}" for i in range(*layers)]
    assert (config["num_hidden_layers"], config["tie_word_embeddings"]) == (
        len(range(*layers)),
        True,
    )
    words = small["model.embed_tokens.weight"]
    if layers == (2, 5):  # it sees no words
        assert words.shape == (1, WIDTH) and config["vocab_size"] == 1
        assert config["pad_token_id"] is None
    else:
        scores = layers[1] == COUNT and not hub.tied
        assert torch.equal(words, big["lm_head.weight" if scores else "model.embed_tokens.weight"])
    assert (to / "tokenizer.json").is_file()
    # Not much more than its layers: what was cut off is only asked for from there.
    assert hub.sent < 1.5 * 1_000_000 * len(range(*layers)) and hub.cuts == 0


def test_what_came_once_is_not_downloaded_again(hub, tmp_path):
    for i, layers in enumerate([(1, 4), (2, 5), (1, 4)]):
        before = hub.sent
        (tmp_path / str(i)).mkdir()
        part_file.write("unsloth/big-bnb-4bit", layers, tmp_path / str(i))
        got = hub.sent - before
        assert [got > 3_000_000, 1_000_000 < got < 1_100_000, got < 20_000][i], got


def test_a_whole_model_that_is_here_is_not_downloaded(hub, tmp_path):
    for file in hub.folder.glob("*.safetensors"):
        (hub.here / file.name).write_bytes(file.read_bytes())
    to = tmp_path / "small"
    to.mkdir()
    part_file.write("unsloth/big-bnb-4bit", (1, 3), to)
    small = load_file(to / "model.safetensors")
    assert hub.sent == 0
    assert torch.equal(
        small["model.layers.0.mlp.x.absmax"], hub.tensors["model.layers.1.mlp.x.absmax"]
    )


def test_a_model_with_something_between_its_layers_is_refused(hub):
    held = part_file.Held((0, 2), COUNT, True, WORDS)
    with pytest.raises(APIError, match="can't split a model with model.mystery"):
        part_file.wanted(["model.mystery"], held)


def test_a_server_that_never_answers_is_said(hub, tmp_path, monkeypatch):
    hub.cuts = 10**6
    monkeypatch.setattr(part_file, "TRIES", 2)
    (tmp_path / "small").mkdir()
    with pytest.raises(APIError, match="couldn't be downloaded"):
        part_file.write("unsloth/big-bnb-4bit", (0, 2), tmp_path / "small")
    assert not list((tmp_path / "kept").glob("*.coming"))
