"""PostLab: Tinker-style LoRA post-training on Apple Silicon Macs.

import postlab as tinker
service = tinker.ServiceClient(base_url=..., api_key=...)
"""

from . import types, weights
from ._client import APIError, SamplingClient, ServiceClient, TrainingClient
from ._futures import APIFuture

__version__ = "0.2.0"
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
