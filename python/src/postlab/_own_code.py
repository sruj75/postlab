"""For people's own training code: the ``tinker`` SDK (Apache-2.0), connected to PostLab."""

from __future__ import annotations

from typing import Any

import tinker

from postlab import _connect


def _found(kw: dict[str, Any]) -> dict[str, Any]:
    if kw.get("base_url") is None and kw.get("api_key") is None:
        kw["base_url"], kw["api_key"] = _connect.find()
    return kw


class ServiceClient(tinker.ServiceClient):
    """Where a script starts. It finds PostLab on this Mac by itself."""

    def __init__(self, *args: Any, **kw: Any):
        super().__init__(*args, **_found(kw))


class RestClient(tinker.RestClient):
    """What PostLab has: models, runs and saved states. It finds PostLab by itself too."""

    def __init__(self, *args: Any, **kw: Any):
        super().__init__(*args, **_found(kw))
