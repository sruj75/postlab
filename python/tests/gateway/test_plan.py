"""Who gets which layers: one function, without a network."""

import itertools
import math
import random
import time
from dataclasses import replace

import pytest

from postlab import models
from postlab.gateway.plan import Mac, Work, _at_best_s, _covers, _ring_s, plan, step_s
from postlab.gateway.sharing import Trust

from ..conftest import SLOW

MB = 1e6


def work(tokens=128 * 512, groups=64) -> Work:
    """Qwen 3 4B at rank 32, as in SPEC-shared-batches' table."""
    return Work(36, 0.05, 0.725, True, 250 * MB, 5120, tokens, groups)


def big(tokens=16 * 512, groups=16) -> Work:
    """Qwen 3 14B: 40 layers of 0.16 GB, and 1.45 GB of words at each end."""
    return Work(40, 0.16, 1.45, False, 330 * MB, 10240, tokens, groups)


def mac(id, room=12.0, speed=300.0, link=10 * MB) -> Mac:
    return Mac(id, room, speed, link)


def covers(p, layers):
    return all(any(a <= i < b for a, b in p.holds.values()) for i in range(layers))


def test_a_big_batch_is_shared_and_faster_with_each_mac(monkeypatch):
    # Each further Mac has to make it end 10% sooner, and the fifth of these doesn't.
    gains = {n: plan([mac(str(i)) for i in range(n)], work()).gain for n in (1, 2, 4, 6, 10)}
    assert gains[1] == 1 < gains[2] < gains[4] < gains[6] and gains[6] > 3
    monkeypatch.setattr("postlab.gateway.plan.SOONER", 0.98)
    for count in (2, 5, 8):
        p = plan([mac(str(i)) for i in range(count)], work(), first="0")
        assert len(p.holds) == count and covers(p, 36)
    two, five = (plan([mac(str(i)) for i in range(n)], work()).seconds for n in (2, 5))
    assert five < two < plan([mac("0")], work()).seconds / 1.25


def test_the_ring_takes_what_the_spec_says():
    """25 s with 2 Macs, 45 s with 10, 48 s with 20: nearly the same."""
    for count, seconds in ((2, 25), (5, 40), (10, 45), (20, 48)):
        macs = [mac(str(i), speed=1e12) for i in range(count)]
        assert _ring_s(macs, 250 * MB) == pytest.approx(seconds, abs=2.5)


def test_a_small_batch_stays_on_one_mac_and_says_why():
    p = plan([mac(str(i)) for i in range(5)], work(tokens=4 * 256, groups=2), first="3")
    assert p.holds == {"3": (0, 36)}
    assert (
        p.why.startswith("A second Mac wouldn't help: a step takes") and "bigger batches" in p.why
    )


def test_one_example_cannot_be_shared():
    p = plan([mac("a"), mac("b")], work(tokens=2048, groups=1))
    assert len(p.holds) == 1 and "too small to be shared" in p.why


def test_a_slow_connection_is_left_out():
    macs = [mac("a"), mac("b"), mac("far", link=0.3 * MB)]
    assert set(plan(macs, work(), first="a").holds) == {"a", "b"}
    # One that's much faster does all of it by itself: hardly anything has to be sent for that.
    macs[2] = replace(macs[2], speed=900)
    assert plan(macs, work(), first="a").holds["far"] == (0, 36)


def test_a_slow_mac_takes_part_only_if_it_helps():
    fast, slow = mac("fast", speed=1000), mac("slow", speed=20)
    assert set(plan([fast, slow], work(), first="fast").holds) == {"fast"}
    # The other way round it's worth it, whoever has the run.
    assert set(plan([fast, slow], work(), first="slow").holds) == {"fast", "slow"}


def test_small_macs_hold_a_part_beside_one_that_holds_all():
    """Qwen 3 8B on a 16 GB Mac, and two with 8 GB that could never hold all of it."""
    job = Work(36, 0.125, 0.73, False, 300 * MB, 8192, 128 * 400, 64)
    large, small = mac("large", 12.0, 100), [mac(str(i), 6.0, 60) for i in range(2)]
    p = plan([large, *small], job, first="large")
    assert covers(p, 36) and len(p.holds) == 3 and p.gain > 1.8
    assert all(job.fits(m, p.holds[m.id]) for m in small)
    # When the run writes answers too, one Mac keeps all layers.
    p = plan([large, *small], replace(job, writes=True), first="large")
    assert p.holds["large"] == (0, 36) and len(p.holds) == 3 and p.gain > 1.4
    # With a small batch it isn't worth it.
    few = replace(job, tokens=2 * 200, groups=2)
    assert plan([large, *small], few, first="large").holds == {"large": (0, 36)}


def test_nobody_joins_for_a_run_that_is_nearly_over():
    macs = [mac("a"), replace(mac("b"), join_s=600.0)]
    long, short = (plan(macs, replace(work(), steps=n), first="a") for n in (1000, 3))
    assert set(long.holds) == {"a", "b"} and set(short.holds) == {"a"}
    assert short.why == "The run is over before another Mac would be of use."


def test_one_that_takes_part_stays_more_easily_than_it_joins():
    """Else it would come and go with every small change of speed."""
    macs = [mac(str(i)) for i in range(5)]
    assert len(plan(macs, work(), first="0").holds) == 3
    there = [replace(m, loaded=(0, 36), has=(0, 36)) for m in macs]
    assert len(plan(there, work(), first="0").holds) == 5


def test_a_team_has_to_beat_what_one_mac_did_alone():
    """In a team its groups are smaller, and it's slower than it was alone."""
    macs = [replace(mac(str(i)), loaded=(0, 36), has=(0, 36)) for i in range(2)]
    assert len(plan(macs, work(), first="0").holds) == 2
    macs[0] = replace(macs[0], alone=600.0)
    p = plan(macs, work(), first="0")
    assert set(p.holds) == {"0"} and p.seconds == pytest.approx(128 * 512 / 600)


def test_a_mac_that_took_part_least_lately_is_taken():
    macs = [mac("0"), *(replace(mac(str(i)), helped=10.0 - i) for i in range(1, 9))]
    assert set(plan(macs, work(), first="0").holds) == {"0", "4", "5", "6", "7", "8"}


def test_a_mac_only_gets_layers_that_it_has_loaded():
    macs = [
        replace(mac("a", 6.0), loaded=(0, 14), has=(0, 14)),
        replace(mac("b", 12.0), loaded=(14, 40), has=(14, 40)),
        mac("c", 12.0),
    ]
    p = plan([replace(m, link=40 * MB) for m in macs], big(64 * 512, 64))
    assert p.holds["a"][1] <= 14 <= p.holds["b"][0] and "c" in p.holds and covers(p, 40)


@pytest.mark.parametrize("seed", range(12))
def test_nearly_as_good_as_the_best_of_all_ways(seed):
    """Against every way that up to 3 of these Macs could hold 8 blocks of layers."""
    r = random.Random(seed)
    job = Work(8, 1.0, 0.7, False, 300 * MB, 8192, r.choice([16, 64, 128]) * 400, 64)
    macs = [
        mac(str(i), r.choice([6.0, 9.0, 16.0]), r.randint(40, 200), r.randint(3, 20) * MB)
        for i in range(3)
    ]
    stretches = [None, *itertools.combinations(range(9), 2)]
    ways = []
    for each in itertools.product(stretches, repeat=3):
        held = tuple((m, s) for m, s in zip(macs, each, strict=True) if s)
        fits = held and _covers(held, job) and all(job.fits(m, s) for m, s in held)
        if fits and (not ways or _at_best_s(held, job) < min(ways)):  # it's never faster than that
            ways.append(step_s(held, job))
    p = plan(macs, job)
    assert bool(p.holds) == bool(ways)
    if ways:  # a Mac that saves less than 10% is left out, or two of them
        assert p.seconds <= min(ways) / 0.9**2 * 1.03
        alone = [step_s(((m, (0, 8)),), job) for m in macs if job.fits(m, (0, 8))]
        assert p.seconds <= min(alone, default=math.inf)


def test_a_big_model_goes_on_as_few_macs_as_hold_it():
    """8 + 16 GB, of which training may take 6 and 12."""
    p = plan([mac("air", 6.0, 200), mac("pro", 12.0, 600)], big())
    assert covers(p, 40) and len(p.holds) == 2
    sizes = {k: b - a for k, (a, b) in p.holds.items()}
    assert sizes["pro"] > sizes["air"] and sum(sizes.values()) == 40
    three = plan([mac(str(i), 6.0, 200) for i in range(3)], big())
    assert covers(three, 40) and len(three.holds) == 3
    for p, room in ((three, 6.0),):
        assert all(big().fits(mac("x", room), layers) for layers in p.holds.values())


def test_too_big_for_all_is_said_with_numbers():
    p = plan([mac("a", 4.0), mac("b", 4.0)], big())
    assert not p.holds and p.why == "It needs 9 GB, and all Macs together have room for 5 GB."


def test_macs_that_are_left_make_a_split_model_faster():
    macs = [mac("a", 6.0, 400, 40 * MB), mac("b", 12.0, 600, 40 * MB)]
    base = plan(macs, big(64 * 512, 64))
    p = plan([*macs, mac("c", 12.0, 600, 40 * MB)], big(64 * 512, 64))
    assert len(p.holds) == 3 and p.seconds < base.seconds


def test_it_is_quick_and_right_with_twenty_different_macs():
    macs = [
        mac(str(i), 4 + (i * 7) % 13, 100 + (i * 131) % 700, (3 + (i * 5) % 20) * MB)
        for i in range(20)
    ]
    for job in (work(), big(64 * 512, 64)):
        began = time.perf_counter()
        p = plan(macs, job)
        assert time.perf_counter() - began < 1.0 * SLOW
        assert covers(p, job.layers)
        by_id = {m.id: m for m in macs}
        assert all(job.fits(by_id[i], layers) for i, layers in p.holds.items())


@pytest.mark.parametrize("rooms", list(itertools.combinations_with_replacement([5.0, 6.0, 9.0], 3)))
def test_if_it_fits_it_is_found(rooms):
    """Against every way to divide the layers among three Macs in every order."""
    job = big()
    macs = [mac(str(i), room) for i, room in enumerate(rooms)]

    def possible(count):
        for order in itertools.permutations(macs, count):
            for cuts in itertools.combinations(range(1, 40), count - 1):
                ends = (0, *cuts, 40)
                if all(job.fits(m, (ends[i], ends[i + 1])) for i, m in enumerate(order)):
                    return True
        return False

    fewest = next((n for n in (1, 2, 3) if possible(n)), None)
    p = plan(macs, job)
    assert bool(p.holds) == (fewest is not None)
    assert not p.holds or covers(p, 40)
    assert math.isfinite(p.seconds) == bool(p.holds)


def test_the_rule_for_memory_is_the_engines():
    """14B: 14.4 GB, as models.py and the engine say."""
    need = big().gb((0, 40)) * 1.5 + 0.5
    assert need == pytest.approx(models.need_gb("Qwen/Qwen3-14B"), abs=0.3)


def test_estimates_learn_from_what_happened():
    trust = Trust()
    assert not trust.saw(3.0, 100)  # nothing was expected
    trust.expects(2.0, 100)
    assert trust.for_tokens(150) == 3.0  # answers aren't always as long
    for _ in range(12):  # always the same mistake: corrected, as `plan` counts it in
        trust.expects(2.0 * trust.slower, 100)
        trust.saw(2.4, 100)
    assert trust.slower == pytest.approx(1.2, rel=0.02) and not trust.careful


def test_after_three_bad_estimates_in_a_row_a_further_mac_has_to_bring_more():
    trust = Trust()

    def saw(seconds):
        trust.expects(2.0, 100)
        return trust.saw(seconds, 100)

    assert [saw(3.0), saw(3.0), saw(2.1), saw(3.0), saw(1.0)] == [False] * 5
    assert saw(3.0) and trust.careful  # and now all is planned again
    assert [saw(2.0), saw(2.0), saw(2.0)] == [False] * 3 and not trust.careful


def test_what_the_steps_said_counts_in_the_next_plan():
    macs = [mac(str(i)) for i in range(8)]

    def used(**about):
        return len(plan(macs, replace(work(), **about)).holds)

    assert used(slower=3.0) < used() and 1 < used(sooner=0.8) < used()
