"""Makes many Macs look like one: picks them, shares work, splits it, gets help (SPEC-planner)."""

from postlab.network.computer import Computer
from postlab.network.moving import KEPT
from postlab.network.network import Network
from postlab.network.pick import Macs, Need
from postlab.network.state_files import ABOUT, ADAM, CONFIG, WEIGHTS, about_of
from postlab.network.team import CANT_WRITE, is_team

__all__ = [
    "ABOUT",
    "ADAM",
    "CANT_WRITE",
    "CONFIG",
    "KEPT",
    "WEIGHTS",
    "Computer",
    "Macs",
    "Need",
    "Network",
    "about_of",
    "is_team",
]
