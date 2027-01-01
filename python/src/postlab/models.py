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


@dataclass(frozen=True)
class Shape:
    """For sharing a model out (SPEC-split-model), as measured from its file."""

    layers: int
    layer_gb: float
    words_gb: float  # what turns words into numbers
    tied: bool  # and the same turns them back. Else there's another one as big at the end
    width: int  # numbers for each token, from one layer to the next
    inner: int  # and inside a layer
    context: int  # the longest text it was made for

    def kept(self, layers: int) -> tuple[float, float]:
        """Bytes that training keeps for each token: with all layers' work kept, and with only what
        goes into each layer. Measured on Qwen 3 0.6B, 1.7B and 4B; see docs/models.md."""
        layer = self.inner + 3 * self.width
        return 14.0 * layers * layer, 4.0 * layers * self.width + 28.0 * layer


SHAPES = {
    "Qwen/Qwen2.5-0.5B-Instruct": Shape(24, 0.0072, 0.254, True, 896, 4864, 32768),
    "Qwen/Qwen3-0.6B": Shape(28, 0.0076, 0.290, True, 1024, 3072, 40960),
    "meta-llama/Llama-3.2-1B-Instruct": Shape(16, 0.0292, 0.489, True, 2048, 8192, 131072),
    "Qwen/Qwen2.5-1.5B-Instruct": Shape(28, 0.0225, 0.435, True, 1536, 8960, 32768),
    "Qwen/Qwen3-1.7B": Shape(28, 0.0242, 0.580, True, 2048, 6144, 40960),
    "meta-llama/Llama-3.2-3B-Instruct": Shape(28, 0.0484, 0.734, True, 3072, 8192, 131072),
    "Qwen/Qwen3-4B": Shape(36, 0.0485, 0.724, True, 2560, 9728, 40960),
    "Qwen/Qwen3-4B-Instruct-2507": Shape(36, 0.0485, 0.724, True, 2560, 9728, 262144),
    "Qwen/Qwen2.5-7B-Instruct": Shape(28, 0.1120, 1.015, False, 3584, 18944, 32768),
    "meta-llama/Llama-3.1-8B-Instruct": Shape(32, 0.1048, 0.979, False, 4096, 14336, 131072),
    "Qwen/Qwen3-8B": Shape(36, 0.0927, 1.159, False, 4096, 12288, 40960),
    "Qwen/Qwen3-14B": Shape(40, 0.1587, 1.449, False, 5120, 17408, 40960),
    "Qwen/Qwen3-32B": Shape(64, 0.2343, 1.449, False, 5120, 25600, 40960),
}
ANYWHERE = 2048  # tokens in an example: every Mac that has room for the model can train them
BESIDE_GB = 1.0  # the adapter, its gradients and Adam's numbers, and the scores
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


def weights_gb(name: str) -> float | None:
    """The file's size, of which ``need_gb`` is worked out. None for one we don't know."""
    need = need_gb(name)
    return (need - 0.5) / 1.5 if need else None


def shape_of(name: str) -> Shape | None:
    return next((SHAPES[m.name] for m in MODELS if name in (m.name, m.file)), None)


def longest(name: str, room_gb: float, layers: int | None = None) -> int:
    """How many tokens an example can have on a Mac with so much room: what's left after the model
    and all that's needed whatever the length. ``layers``: how many it has, if not all."""
    shape = shape_of(name)
    if shape is None:
        return ANYWHERE
    layers = layers or shape.layers
    words_gb = shape.words_gb * (1 if shape.tied else 2)
    left_gb = room_gb - layers * shape.layer_gb - words_gb - BESIDE_GB
    fit = int(left_gb * 2**30 / shape.kept(layers)[1])
    return max(ANYWHERE, min(fit // 512 * 512, shape.context))


def longest_everywhere(name: str, rooms_gb: list[float]) -> int:
    """The same on whichever of these Macs the run is, now or later."""
    enough = [room for room in rooms_gb if room >= need_gb(name)]
    return min((longest(name, room) for room in enough), default=ANYWHERE)


def that_fit(room_gb: float) -> list[Model]:
    return [m for m in MODELS if m.need_gb <= room_gb]


def instead_of(name: str, room_gb: float) -> str:
    """After a refusal: the biggest that fits, if this one doesn't. Otherwise nothing."""
    need = need_gb(name)
    if need <= room_gb or not (fits := that_fit(room_gb)):
        return ""
    return f" The biggest model that fits a Mac online now is {fits[-1].name}."
