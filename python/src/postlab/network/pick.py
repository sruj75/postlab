"""Which Mac gets a run, and why the others can't have it (SPEC-connections, SPEC-planner)."""

from __future__ import annotations

import math
from collections.abc import Callable, Collection
from dataclasses import dataclass
from enum import Enum

from pydantic import BaseModel

from postlab import models
from postlab.network.speeds import Speeds

TOKENS = 100_000.0  # before anything is known about the run
DOWNLOAD_GB_S = 0.01  # what a home connection brings
# What it costs when the run's Mac leaves, in seconds: until it's given up, and what's done again
# (``NEW_TEAM_S`` in plan.py).
LEAVING = 420.0
SAME = 1.05  # times as long: then it's about who helped least lately
# Tokens a second for each GB of a Mac's room, with a model of 1 GB: an M2 with 8 GB does about 100.
# Only until some are measured.
PER_GB = 15.0


class Says(BaseModel):
    """What a Mac says about itself, as far as it matters here (``HostInfo`` in the app)."""

    busy: bool
    on_battery: bool
    only_on_power: bool  # it refuses new runs while on battery
    battery_low: bool
    max_model_gb: float  # what its owner lends at most
    room_gb: float  # what's free of that now
    available: bool  # its owner is away
    version: str  # PostLab's, there
    yours: bool  # it's busy with a run of ours
    helping: bool = False  # with a run on another Mac. Any run takes its place at once
    stays: float  # the chance that it's still available in an hour
    helped_h: float = 0.0  # hours that it worked for others in the last 7 days
    has_gb: dict[str, float] = {}  # of each model, on it already

    @property
    def room(self) -> float:
        return min(self.room_gb, self.max_model_gb)


class Listed(BaseModel):
    """A Mac of somebody the user is connected with."""

    id: str
    name: str
    url: str | None  # where it's reached. None: not now
    key: str
    says: Says | None  # None: it's offline
    this_mac: bool = False
    holds_ours: bool = False  # a run of ours that's over


class Cant(Enum):
    """Why not, as it's said after "Apple M1 Pro, 16 GB: "."""

    THIS_MAC = "it's this Mac"
    OFFLINE = "offline"
    NOT_LET_IN = "didn't let this Mac in"
    HOLDS_YOUR_JOB = "still has your last job. Finish it in Jobs to free this Mac"
    HAS_YOUR_RUN = "has another run of yours"
    SAID_NO = "didn't keep this run"
    BUSY = "busy with a job"
    ON_BATTERY = "on battery"
    LOW_BATTERY = "battery low"
    NOT_NOW = "not available right now"
    TOO_FULL = "too little free memory right now"
    OTHER_VERSION = "has another version of PostLab"
    TOO_SMALL = "not enough memory for this model"


# It may be able to in a while, without anybody doing more than using their Mac.
PASSES = {
    Cant.HOLDS_YOUR_JOB,
    Cant.HAS_YOUR_RUN,
    Cant.BUSY,
    Cant.ON_BATTERY,
    Cant.LOW_BATTERY,
    Cant.NOT_NOW,
    Cant.TOO_FULL,
}
# A Mac's own refusal of a run, in the engine's codes: another may say yes. Any other failure would
# happen on every Mac.
REFUSALS = {
    "busy": Cant.BUSY,
    "on_battery": Cant.ON_BATTERY,
    "low_battery": Cant.LOW_BATTERY,
    "not_available": Cant.NOT_NOW,
    "insufficient_memory": Cant.TOO_SMALL,
    "unavailable": Cant.OFFLINE,
    "unauthorized": Cant.NOT_LET_IN,
}
SAID_NO = {*REFUSALS, "no_way"}


@dataclass
class Need:
    """What the run needs of a Mac."""

    base_model: str
    version: str = ""  # our own PostLab's
    run: str = ""  # its ID in the app
    rank: int = 32
    taken: Collection[str] = ()  # Macs that have another run of ours
    not_on: Collection[str] = ()  # that said no to this run for good
    tokens: float | None = None  # about how many it has to train on

    def __post_init__(self) -> None:
        self.base_model = models.file_for(self.base_model)


def cant(mac: Listed, need: Need, part: bool = False) -> Cant | None:
    """None if it can take the run, as far as we know. ``part``: some layers of the model, however
    big all of it is."""
    if mac.this_mac:
        return Cant.THIS_MAC
    if (says := mac.says) is None:
        return Cant.OFFLINE
    needs_gb = 0.0 if part else models.need_gb(need.base_model)
    if mac.id in need.not_on:
        return Cant.SAID_NO
    if needs_gb > says.max_model_gb:
        return Cant.TOO_SMALL  # first: it never will, however long a run waits
    if mac.id in need.taken:
        return Cant.HAS_YOUR_RUN
    if says.busy:
        return Cant.HOLDS_YOUR_JOB if mac.holds_ours else Cant.BUSY
    if says.on_battery and says.only_on_power:
        return Cant.ON_BATTERY
    if says.battery_low:
        return Cant.LOW_BATTERY
    if not says.available:
        return Cant.NOT_NOW
    if needs_gb > says.room:
        return Cant.TOO_FULL
    return Cant.OTHER_VERSION if says.version != need.version else None


def why_not(mac: Listed, why: Cant) -> str:
    return f"{mac.name}: {why.value}"


def join_s(mac: Listed, base_model: str) -> float:
    """Seconds until the model is on that Mac's disk."""
    has = mac.says.has_gb.get(base_model, 0.0) if mac.says else 0.0
    missing = max((models.weights_gb(base_model) or 0.0) - has, 0.0)
    return 0.0 if missing < 0.1 else missing / DOWNLOAD_GB_S  # what's said of the size is rounded


def best(macs: list[Listed], need: Need, speeds: Speeds) -> Listed | None:
    """The one where the run is over first, of those that can (SPEC-planner: Choosing): by their
    speed on this user's own runs, and what they have to download. One that was never measured is
    judged by its memory, next to those that were. If it's nearly even, the one that helped least
    lately, and then the first. One that helps with a run is taken only if no other can: it makes
    way, but that run gets slower."""
    idle = to_help(macs, need, speeds)
    return idle or _soonest(macs, need, speeds, lambda mac: cant(mac, need) is None)


def to_help(macs: list[Listed], need: Need, speeds: Speeds, part: bool = False) -> Listed | None:
    """The same, to help with a run on another Mac. It's nobody's turn to make way for that.
    ``part``: also one that has no room for all of the model, because it can train some layers."""

    def may(mac: Listed) -> bool:
        return cant(mac, need, part) is None and not mac.says.helping

    return _soonest(macs, need, speeds, may)


def _soonest(
    macs: list[Listed], need: Need, speeds: Speeds, may: Callable[[Listed], bool]
) -> Listed | None:
    def room(mac: Listed) -> float:
        return mac.says.room if mac.says else 0.0

    measured = {mac.id: speeds.of(mac.id, need.base_model) for mac in macs}
    known = [measured[mac.id] / max(room(mac), 1.0) for mac in macs if measured[mac.id]]
    usual = PER_GB / (models.weights_gb(need.base_model) or 1.0)
    per_gb = sum(known) / len(known) if known else usual

    def over_in(mac: Listed) -> float:
        speed = measured[mac.id] or room(mac) * per_gb
        trains = (TOKENS if need.tokens is None else need.tokens) / max(speed, 0.001)
        leaves = -math.log(max(mac.says.stays, 0.05)) * trains / 3600
        return join_s(mac, need.base_model) + trains + leaves * LEAVING

    able = [(mac, over_in(mac)) for mac in macs if may(mac)]
    first = min((over for _, over in able), default=math.inf)
    even = [(mac.says.helped_h, over, mac) for mac, over in able if over <= first * SAME]
    return min(even, key=lambda one: one[:2])[2] if even else None


class OwnMac(BaseModel):
    """The user's own, while they lend it: else its engine isn't running."""

    id: str
    url: str
    key: str
    free: bool
    room_gb: float


class Macs(BaseModel):
    """All that the app knows of. It says so again whenever something changes."""

    version: str = ""  # our own PostLab's
    new: bool = True  # more may be heard from in a moment
    macs: list[Listed] = []
    own: OwnMac | None = None
    own_for: list[str] = []  # runs that may use it: the user said so
