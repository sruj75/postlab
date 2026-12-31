"""PostLab: train models on your friends' Macs.

Scripts train with the ``tinker`` package, and are started with ``postlab start``. This one adds
what only PostLab has:

    postlab.log(reward=0.4)  # any number of your own, on the run's page
"""

from importlib.metadata import version as _version

from ._log import log

__version__ = _version("postlab")
__all__ = ["__version__", "log"]
