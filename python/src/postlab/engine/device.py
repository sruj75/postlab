"""The GPU this engine runs on: the only place that knows a Mac from an NVIDIA machine."""

from __future__ import annotations

import platform

import torch

# bitsandbytes' Metal versions of its 4-bit layers. They are native code from the Hugging Face Hub,
# and bitsandbytes asks for the branch "v1", which can change. This is the commit we tested.
METAL_KERNELS = "kernels-community/bitsandbytes-mps"
METAL_KERNELS_COMMIT = "df29c19e0a8d673e32006fbdb0528a85ebec35db"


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


def prepare_4bit() -> str | None:
    """Give bitsandbytes our pinned Metal kernels, so it never fetches others. Returns why it has
    to do without them, if so: then it uses its own PyTorch code, which is slower."""
    if not torch.backends.mps.is_available():
        return None
    from bitsandbytes.backends.mps import ops

    if ops._kernel is not None:
        return None
    if int(platform.mac_ver()[0].split(".")[0]) < 26:
        return "they need macOS 26"
    try:
        from kernels import get_kernel

        ops._kernel = get_kernel(METAL_KERNELS, revision=METAL_KERNELS_COMMIT)
    except Exception as e:  # offline, or no build for this torch: slower beats not at all
        ops._kernel_load_failed = True
        return f"{type(e).__name__}: {e}"
    return None
