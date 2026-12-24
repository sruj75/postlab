"""PostLab: Tinker-style LoRA post-training on Apple Silicon Macs.

import postlab as tinker
service = tinker.ServiceClient(base_url=..., api_key=...)
"""

from importlib.metadata import version as _version

from . import types, weights
from ._client import APIError, SamplingClient, ServiceClient, TrainingClient
from ._futures import APIFuture

__version__ = _version("postlab")
__all__ = [
    "APIError",
    "APIFuture",
    "SamplingClient",
    "ServiceClient",
    "TrainingClient",
    "types",
    "weights",
    "__version__",
]
