"""PostLab's recipes: proven ways to train. Bring your data, and start.

    from postlab import TrainConfig, recipes

    recipes.Chat()

What a recipe's own code needs is here too, for when you change one (``postlab recipes copy``).
The app's helpers are in this folder as well. They drive a host directly (SPEC-recipes).
"""

from importlib import import_module as _import_module
from typing import Any as _Any

RECIPES = {"Chat": "chat", "Preferences": "preferences", "Teacher": "teacher"}
_WHERE = {
    **{name: f"postlab.training.recipes.{module}" for name, module in RECIPES.items()},
    **dict.fromkeys(["Recipe", "settings"], "postlab.training.settings"),
    **dict.fromkeys(["chats", "pairs", "questions"], "postlab.training.data"),
    "ConfigError": "postlab.training.errors",
    "known_model": "postlab.training.models",
    **dict.fromkeys(["Example", "Job", "datum", "one_chat", "shuffled"], "postlab.training.job"),
}
__all__ = sorted(_WHERE)


def __getattr__(name: str) -> _Any:
    if name in _WHERE:
        return getattr(_import_module(_WHERE[name]), name)
    raise AttributeError(f"PostLab has no recipe {name!r}. It has {', '.join(RECIPES)}.")


def __dir__() -> list[str]:
    return __all__
