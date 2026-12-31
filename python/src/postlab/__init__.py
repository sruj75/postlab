"""PostLab: train models on your friends' Macs.

    import postlab

    client = postlab.ServiceClient()
    trainer = client.create_lora_training_client("Qwen/Qwen3-0.6B").result()
    ...
    postlab.log(reward=0.4)  # any number of your own, on the run's page

Two whole scripts are on PostLab's start page.
"""

from importlib import import_module as _import_module
from importlib.metadata import version as _version
from typing import Any as _Any

from ._connect import PostLabError  # noqa: F401

__version__ = _version("postlab")

# Loaded when they're used: the app and the engine need none of it, and have no SDK.
_OWN_CODE = [
    "APIError",
    "APIFuture",
    "RestClient",
    "SamplingClient",
    "ServiceClient",
    "TrainingClient",
    "types",
]
_GONE = {
    *("ConfigError", "DashboardMetricConfig", "DatasetConfig", "Endpoint", "HFModelConfiguration"),
    *("HuggingFaceDataset", "MetricConfig", "ModelConfig", "OnlineRollout", "ParsedResponse"),
    *("ToolCall", "TrainConfig", "WandbConfig", "recipes"),
}
__all__ = sorted(["PostLabError", "log", *_OWN_CODE, "__version__"])


def __getattr__(name: str) -> _Any:
    if name.startswith("_"):
        raise AttributeError(f"module 'postlab' has no attribute {name!r}")
    if name == "log":
        return _import_module("postlab._log").log
    if name in _GONE:
        raise ImportError(
            f"{name} isn't in PostLab any more. Begin with a script from its start page instead: "
            "it has the whole loop, and it's yours to change."
        )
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
    raise AttributeError(f"module 'postlab' has no attribute {name!r}")


def __dir__() -> list[str]:
    return __all__
