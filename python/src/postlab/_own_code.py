"""For people's own training code: the ``tinker`` SDK (Apache-2.0), connected to PostLab."""

from __future__ import annotations

from typing import Any

import tinker

from postlab import _connect


class ServiceClient(tinker.ServiceClient):
    """Where a script starts. It finds PostLab on this Mac by itself."""

    def __init__(self, *args: Any, **kw: Any):
        if kw.get("base_url") is None and kw.get("api_key") is None:
            kw["base_url"], kw["api_key"] = _connect.find()
        super().__init__(*args, **kw)
