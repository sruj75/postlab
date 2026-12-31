"""Unpack a LoRA adapter that was downloaded to this Mac.

The archive comes from another person's Mac, so it's treated as untrusted: it must hold
exactly ``adapter_model.safetensors`` and ``adapter_config.json`` as plain files, and nothing is
written unless the whole archive passes.
"""

from __future__ import annotations

import io
import os
import shutil
import tarfile
import tempfile
from pathlib import Path

ADAPTER_FILES = frozenset({"adapter_model.safetensors", "adapter_config.json"})
MAX_ADAPTER_BYTES = 4 * 2**30


def unpack_adapter(archive: bytes, output_dir: Path) -> None:
    files: dict[str, bytes] = {}
    try:
        with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
            for member in tar:
                if member.name not in ADAPTER_FILES or member.name in files:
                    raise ValueError(f"unexpected entry in adapter archive: {member.name!r}")
                if not member.isreg() or member.size > MAX_ADAPTER_BYTES:
                    raise ValueError(f"{member.name} is not a plain file of sane size")
                data = tar.extractfile(member)
                files[member.name] = data.read() if data else b""
    except (tarfile.TarError, EOFError, OSError) as e:
        raise ValueError(f"not a valid adapter archive: {e}") from None
    if set(files) != ADAPTER_FILES:
        raise ValueError(f"adapter archive is missing {sorted(ADAPTER_FILES - set(files))}")
    output_dir = Path(output_dir)
    output_dir.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix=".adapter-", dir=output_dir.parent))
    try:
        for name, data in files.items():
            (tmp / name).write_bytes(data)
        if output_dir.exists():
            shutil.rmtree(output_dir)
        os.replace(tmp, output_dir)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
