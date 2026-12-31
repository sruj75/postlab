"""Which Mac gets the next group (SPEC-planner: a plan is tried out group by group)."""

import random
import time
from types import SimpleNamespace

import pytest

from postlab.gateway.place import Place
from postlab.gateway.team import Hand, Team
from postlab.gateway.ways import Tried, step_takes

from ..conftest import KEY

TOKENS = 1000


def takes(speeds: list[float], groups: int) -> float:
    """Seconds, without a connection between them."""
    held = [(Tried(speed, 1e9), (0, 1)) for speed in speeds]
    return step_takes(held, 1, TOKENS, groups, 0.0, 0.0)


@pytest.mark.parametrize("seed", range(8))
def test_nobody_waits_while_there_are_groups_for_it(seed):
    rng = random.Random(seed)
    speeds = [rng.choice([80.0, 100.0, 200.0, 300.0]) for _ in range(rng.randrange(2, 13))]
    groups = 3 * len(speeds)
    ideal = TOKENS / sum(speeds)
    # At the end one of them still has a group, and others don't.
    assert takes(speeds, groups) <= ideal + TOKENS / groups / min(speeds)
    assert takes(speeds, groups) <= 1.35 * ideal


def test_a_slow_mac_gets_groups_as_long_as_the_fast_one_has_enough_to_do():
    # Alone the fast one takes 12 s, and a group takes the slow one 3 s.
    assert takes([1000 / 12, 1000 / 36], 12) == pytest.approx(9)


def test_a_far_too_slow_mac_does_not_hold_up_the_others():
    assert takes([100.0, 100.0, 1.0], 10) == pytest.approx(5)


def hands(*speeds: float | None) -> Team:
    team = Team([Hand(Place("http://127.0.0.1", KEY, id=str(i))) for i in range(len(speeds))])
    for hand, speed in zip(team.hands, speeds, strict=True):
        hand.speed = speed
    return team


def test_nobody_waits_for_a_mac_that_is_late():
    team = hands(100.0, 60.0)
    fast, slow = team.hands
    fast.under_way, fast.free_at = 1, time.monotonic() - 5  # should have been done 5 s ago
    todo = [SimpleNamespace(work=100)]
    (group,) = team._that_start(todo)
    assert group.way == ((slow, (0, 1)),) and not todo


def test_the_last_group_waits_for_a_mac_that_is_nearly_done():
    team = hands(100.0, 10.0)
    fast, _ = team.hands
    fast.under_way, fast.free_at = 1, time.monotonic() + 1
    todo = [SimpleNamespace(work=100)]
    assert team._that_start(todo) == [] and len(todo) == 1
    # With enough other groups the slow one gets one of them: the largest it's quicker for.
    todo = [SimpleNamespace(work=100) for _ in range(20)]
    (group,) = team._that_start(todo)
    assert group.way[0][0] is team.hands[1] and len(todo) == 19
