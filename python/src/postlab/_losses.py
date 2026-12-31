"""Which losses there are, with Tinker's names, inputs, settings and defaults
(https://tinker-docs.thinkingmachines.ai/tinker/losses/). ``engine/losses.py`` computes them.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

Settings = dict[str, float | str]
TOP = 32  # how many of the most likely tokens are recorded at each position, for stable_reinforce

_RL = ("target_tokens", "logprobs", "advantages")


@dataclass(frozen=True)
class Kind:
    needs: tuple[str, ...]
    may_have: tuple[str, ...] = ()
    settings: Mapping[str, float | str | None] = field(default_factory=dict)  # None: no default


KINDS = {
    "cross_entropy": Kind(("target_tokens",), ("weights",)),
    "importance_sampling": Kind(_RL),
    "ppo": Kind(_RL, settings={"clip_low_threshold": 0.8, "clip_high_threshold": 1.2}),
    "cispo": Kind(_RL, settings={"clip_low_threshold": 0.0, "clip_high_threshold": 4.0}),
    "dro": Kind(_RL, settings={"beta": None}),  # Tinker's page gives no default
    "gspo": Kind(
        (*_RL, "sequence_ratio_mask"),
        settings={"clip_low_threshold": 1 - 3e-4, "clip_high_threshold": 1 + 4e-4},
    ),
    "stable_reinforce": Kind(_RL, settings={"kl_coeff": 0.01, "kl_estimator": "k1"}),
}


class BadLoss(ValueError):
    """The message is what the script is told."""


def settings_of(loss: str, given: Mapping[str, float | str] | None) -> Settings:
    """Every setting of this loss, the defaults included."""
    kind = KINDS[loss]
    found = {**kind.settings, **(given or {})}
    if unknown := sorted(set(found) - set(kind.settings)):
        has = " and ".join(kind.settings) or "none"
        raise BadLoss(f"{loss} has no setting {unknown[0]!r}. Its settings: {has}.")
    for name, value in found.items():
        if value is None:
            raise BadLoss(f'{loss} needs a {name}: loss_fn_config={{"{name}": 0.05}}, for example.')
        if name == "kl_estimator":
            if value not in ("k1", "k3"):
                raise BadLoss(f'{loss}: {name} is "k1" or "k3", not {value!r}.')
        elif isinstance(value, str) or not math.isfinite(value):
            raise BadLoss(f"{loss}: {name} has to be a number, not {value!r}.")
        elif name in ("kl_coeff", "beta") and value < 0:
            raise BadLoss(f"{loss}: {name} can't be below 0.")
    if found.get("clip_low_threshold", 0) > found.get("clip_high_threshold", 0):
        raise BadLoss(f"{loss}: clip_low_threshold is above clip_high_threshold.")
    return found


def check_inputs(loss: str, names: Iterable[str], where: str) -> None:
    kind, names = KINDS[loss], set(names)
    if missing := [name for name in kind.needs if name not in names]:
        raise BadLoss(f"{where} has no {missing[0]}, which {loss} needs.")
    if extra := sorted(names - {*kind.needs, *kind.may_have}):
        raise BadLoss(f"{where} has {extra[0]}, which {loss} doesn't use.")
