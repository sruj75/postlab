"""PostLab: train models on your friends' Macs.

With a recipe, which is a proven way to train:

    from postlab import TrainConfig, recipes

    run = TrainConfig(
        model="Qwen/Qwen3-0.6B",
        dataset="support-chats.jsonl",
        recipe=recipes.Chat(),
    ).launch()

Or with your own code:

    import postlab

    client = postlab.ServiceClient()
    trainer = client.create_lora_training_client("Qwen/Qwen3-0.6B")
    ...
    postlab.log(reward=0.4)  # any number of your own, on the run's page
"""

from importlib import import_module as _import_module
from importlib.metadata import version as _version
from typing import Any as _Any

from ._connect import PostLabError  # noqa: F401

__version__ = _version("postlab")

# Loaded when they're used: the app and the engine need none of it, and have no SDK.
_TRAINING = {
    "config": ["TrainConfig"],
    "data": ["DatasetConfig", "HuggingFaceDataset", "OnlineRollout"],
    "endpoint": ["Endpoint"],
    "errors": ["ConfigError"],
    "metrics": ["DashboardMetricConfig", "MetricConfig", "WandbConfig"],
    "models": ["HFModelConfiguration", "ModelConfig", "ParsedResponse", "ToolCall"],
    "run": ["Checkpoint", "CheckpointType", "TrainingRun"],
}
_OWN_CODE = [
    "APIError",
    "APIFuture",
    "RestClient",
    "SamplingClient",
    "ServiceClient",
    "TrainingClient",
    "types",
]
_WHERE = {n: f"postlab.training.{module}" for module, names in _TRAINING.items() for n in names}
__all__ = sorted(["PostLabError", "log", "recipes", *_WHERE, *_OWN_CODE, "__version__"])


def __getattr__(name: str) -> _Any:
    if name.startswith("_"):
        raise AttributeError(f"module 'postlab' has no attribute {name!r}")
    if name == "log":
        return _import_module("postlab._log").log
    if name == "recipes":
        return _import_module("postlab.recipes")
    if name in _WHERE:
        return getattr(_import_module(_WHERE[name]), name)
    try:
        if name in ("ServiceClient", "RestClient"):
            return getattr(_import_module("postlab._own_code"), name)
        sdk = _import_module("tinker")
    except ModuleNotFoundError as e:
        if name in _OWN_CODE and e.name == "tinker":
            raise ImportError(
                "PostLab's part for scripts isn't installed in this Python. "
                "Its start page has the command."
            ) from None
        sdk = None
    if name in getattr(sdk, "__all__", ()) or name in _OWN_CODE:
        return getattr(sdk, name)
    return _import_module("postlab.training.compatible").find(name)


def __dir__() -> list[str]:
    return __all__
