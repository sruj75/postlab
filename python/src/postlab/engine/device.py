"""The GPU this engine runs on: the only place that knows a Mac from an NVIDIA machine."""

from __future__ import annotations

import torch


def pick() -> torch.device:
    if torch.backends.mps.is_available():
        return torch.device("mps")
    return torch.device("cuda" if torch.cuda.is_available() else "cpu")


def memory_bytes() -> int:
    """Memory held by tensors on the GPU."""
    if torch.backends.mps.is_available():
        return torch.mps.current_allocated_memory()
    return torch.cuda.memory_allocated() if torch.cuda.is_available() else 0


def free_unused() -> None:
    """Give cached, unused GPU memory back to the system."""
    if torch.backends.mps.is_available():
        torch.mps.empty_cache()
    elif torch.cuda.is_available():
        torch.cuda.empty_cache()
