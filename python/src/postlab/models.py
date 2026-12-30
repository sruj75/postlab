"""Which models PostLab trains, by the names Tinker uses (SPEC-models).

Hosts train files that are already in 4 bits, from Unsloth. Any other ``unsloth/…-bnb-4bit``
works by its own name too.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_BY_ITSELF = re.compile(r"unsloth/[\w.-]+-bnb-4bit")


@dataclass(frozen=True)
class Model:
    name: str  # Tinker's
    file: str  # what a host downloads
    need_gb: float  # the engine's own estimate: the file's size x 1.5, + 0.5


def _model(name: str, need_gb: float) -> Model:
    return Model(name, f"unsloth/{name.split('/')[1]}-bnb-4bit", need_gb)


# Smallest first. The app has the same list (spec/fixtures/models.json).
MODELS = [
    _model("Qwen/Qwen2.5-0.5B-Instruct", 1.14),
    _model("Qwen/Qwen3-0.6B", 1.3),
    _model("meta-llama/Llama-3.2-1B-Instruct", 1.9),
    _model("Qwen/Qwen2.5-1.5B-Instruct", 2.1),
    _model("Qwen/Qwen3-1.7B", 2.4),
    _model("meta-llama/Llama-3.2-3B-Instruct", 3.6),
    _model("Qwen/Qwen3-4B", 4.2),
    _model("Qwen/Qwen3-4B-Instruct-2507", 4.2),
    _model("Qwen/Qwen2.5-7B-Instruct", 8.25),
    _model("meta-llama/Llama-3.1-8B-Instruct", 8.5),
    _model("Qwen/Qwen3-8B", 9.0),
    _model("Qwen/Qwen3-14B", 14.4),
    _model("Qwen/Qwen3-32B", 27.3),
]
EXPERTS = "is a mixture of experts. Those don't shrink to 4 bits, so they don't fit on a Mac"
TOO_BIG = "is too big for one Mac"
# The first that matches says why.
NOT_POSSIBLE = [
    (r"gpt-oss|Qwen3\.6|Qwen4|DeepSeek|Kimi|GLM|Nemotron|\d+B-A\d+B", EXPERTS),
    (r"Inkling", "is a new kind of model that nobody has tried on PostLab"),
    (r"Qwen3\.5-(4B|9B)$", "has no 4-bit version we trust yet. PostLab will make its own"),
    (r"Qwen3\.8|70B|405B", TOO_BIG),
]


def file_for(name: str) -> str:
    """What the host downloads for this name, or a ValueError that says why it can't."""
    for model in MODELS:
        if name in (model.name, model.file):
            return model.file
    if _BY_ITSELF.fullmatch(name):
        return name
    reason = next((why for pattern, why in NOT_POSSIBLE if re.search(pattern, name, re.I)), None)
    known = ", ".join(m.name for m in MODELS)
    if reason:
        raise ValueError(f"{name} {reason}. These work: {known}.")
    raise ValueError(f"PostLab doesn't know the model {name!r}. These work: {known}.")


def need_gb(name: str) -> float:
    """0 for one we don't know."""
    return next((m.need_gb for m in MODELS if name in (m.name, m.file)), 0.0)


def that_fit(room_gb: float) -> list[Model]:
    return [m for m in MODELS if m.need_gb <= room_gb]


def instead_of(name: str, room_gb: float) -> str:
    """After a refusal: the biggest that fits, if this one doesn't. Otherwise nothing."""
    need = need_gb(name)
    if need <= room_gb or not (fits := that_fit(room_gb)):
        return ""
    return f" The biggest model that fits a Mac online now is {fits[-1].name}."
