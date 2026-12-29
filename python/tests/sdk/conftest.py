"""Tests that talk to an engine run twice: straight to it, and through a real iroh tunnel."""

import pytest

from .. import conftest as shared
from ..net.conftest import dialer, make_dialer  # noqa: F401  (fixtures)

BOTH_WAYS = ("test_client", "test_download", "test_retries", "test_weights")


def pytest_generate_tests(metafunc):
    if metafunc.module.__name__.endswith(BOTH_WAYS):
        metafunc.parametrize("transport", ["direct", "iroh"], indirect=True)


@pytest.fixture(autouse=True)
def transport(request, monkeypatch):
    if getattr(request, "param", "direct") == "iroh":
        monkeypatch.setattr(shared.EngineServer, "through_iroh", True)
