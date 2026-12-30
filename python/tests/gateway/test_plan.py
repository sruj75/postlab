"""Who gets which layers: one function, without a network."""

import itertools
import math

import pytest

from postlab import models
from postlab.gateway.plan import Mac, Work, _ring_s, plan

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


def test_a_big_batch_is_shared_and_faster_with_each_mac():
    for count in (2, 5, 10):
        p = plan([mac(str(i)) for i in range(count)], work(), has="0")
        assert len(p.holds) == count and set(p.holds.values()) == {(0, 36)}
    two, five = (plan([mac(str(i)) for i in range(n)], work()).seconds for n in (2, 5))
    assert five < two < plan([mac("0")], work()).seconds / 1.25


def test_the_ring_takes_what_the_spec_says():
    """25 s with 2 Macs, 45 s with 10, 48 s with 20: nearly the same."""
    for count, seconds in ((2, 25), (5, 40), (10, 45), (20, 48)):
        macs = [mac(str(i), speed=1e12) for i in range(count)]
        assert _ring_s(macs, 250 * MB) == pytest.approx(seconds, abs=2.5)


def test_a_small_batch_stays_on_one_mac_and_says_why():
    p = plan([mac(str(i)) for i in range(5)], work(tokens=4 * 256, groups=2), has="3")
    assert p.holds == {"3": (0, 36)}
    assert (
        p.why.startswith("A second Mac wouldn't help: a step takes") and "bigger batches" in p.why
    )


def test_one_example_cannot_be_shared():
    p = plan([mac("a"), mac("b")], work(tokens=2048, groups=1))
    assert len(p.holds) == 1 and "too small to be shared" in p.why


def test_a_slow_connection_is_left_out():
    macs = [mac("a"), mac("b"), mac("far", speed=900, link=0.3 * MB)]
    assert set(plan(macs, work(), has="a").holds) == {"a", "b"}


def test_a_slow_mac_takes_part_only_if_it_helps():
    fast, slow = mac("fast", speed=1000), mac("slow", speed=20)
    assert set(plan([fast, slow], work(), has="fast").holds) == {"fast"}
    # The other way round it's worth it, whoever has the run.
    assert set(plan([fast, slow], work(), has="slow").holds) == {"fast", "slow"}


def test_a_model_that_fits_one_mac_is_never_split():
    macs = [mac("small", 6.0), mac("large", 12.0), mac("other", 8.0)]
    assert len(plan(macs, big()).holds) > 1
    assert plan([*macs, mac("huge", 24.0)], big()).holds == {"huge": (0, 40)}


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


def test_macs_that_are_left_make_copies_of_the_slowest_layers():
    macs = [mac("a", 6.0, 200, 40 * MB), mac("b", 12.0, 600, 40 * MB)]
    base = plan(macs, big(64 * 512, 64))
    p = plan([*macs, mac("c", 12.0, 600, 40 * MB)], big(64 * 512, 64))
    assert len(p.holds) == 3 and p.seconds < base.seconds
    assert sum(b - a for a, b in p.holds.values()) > 40  # some layers are there twice


def test_it_is_quick_and_right_with_twenty_different_macs():
    macs = [
        mac(str(i), 4 + (i * 7) % 13, 100 + (i * 131) % 700, (3 + (i * 5) % 20) * MB)
        for i in range(20)
    ]
    for job in (work(), big(64 * 512, 64)):
        p = plan(macs, job)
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
