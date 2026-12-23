"""The Metal kernels: only the pinned commit is ever loaded, and a failure isn't fatal."""

import kernels
import pytest
import torch
from bitsandbytes.backends.mps import ops

from postlab.engine import device

pytestmark = pytest.mark.skipif(not torch.backends.mps.is_available(), reason="needs a Mac GPU")


@pytest.fixture(autouse=True)
def nothing_loaded(monkeypatch):
    monkeypatch.setattr(ops, "_kernel", None)
    monkeypatch.setattr(ops, "_kernel_load_failed", False)
    monkeypatch.setattr(device.platform, "mac_ver", lambda: ("26.5.2", ("", "", ""), "arm64"))


def test_bitsandbytes_uses_the_pinned_commit_and_fetches_nothing_itself(monkeypatch):
    asked = []
    monkeypatch.setattr(kernels, "get_kernel", lambda repo, **kw: asked.append((repo, kw)) or "k")
    assert device.prepare_4bit() is None
    assert device.prepare_4bit() is None
    assert ops._get_kernel() == "k"  # what bitsandbytes calls before every 4-bit operation
    assert asked == [(device.METAL_KERNELS, {"revision": device.METAL_KERNELS_COMMIT})]
    assert len(device.METAL_KERNELS_COMMIT) == 40


def test_without_the_kernels_bitsandbytes_doesnt_try_its_own(monkeypatch):
    asked = []

    def offline(repo, **kw):
        asked.append(kw)
        raise OSError("offline")

    monkeypatch.setattr(kernels, "get_kernel", offline)
    assert device.prepare_4bit() == "OSError: offline"
    assert ops._get_kernel() is None and len(asked) == 1


def test_older_macos_does_without(monkeypatch):
    monkeypatch.setattr(kernels, "get_kernel", lambda *_, **__: pytest.fail("fetched"))
    monkeypatch.setattr(device.platform, "mac_ver", lambda: ("15.7", ("", "", ""), "arm64"))
    assert "macOS 26" in device.prepare_4bit()
