"""A Mac that's free again goes to whoever used it least (SPEC-movable-runs)."""

import asyncio
from types import SimpleNamespace

import pytest

from postlab.engine import turns
from postlab.engine.errors import APIError
from postlab.engine.turns import WEEK_S, Turns


class Clock:
    now = 1_000_000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock(monkeypatch):
    monkeypatch.setattr(turns, "LISTENS_S", 0.05)
    # Nobody asks too late, however slow this computer is.
    monkeypatch.setattr(turns, "time", SimpleNamespace(monotonic=lambda: 0.0))
    return Clock()


def used(t, clock, person, seconds):
    t.began(person)
    clock.now += seconds
    t.ended()


def who_gets_it(t, *people):
    async def ask(person):
        try:
            await t.wait(person)
        except APIError as e:
            assert (e.status, e.code) == (409, "busy")
            return None
        return person

    async def go():
        return await asyncio.gather(*map(ask, people))

    return [p for p in asyncio.run(go()) if p]


def test_whoever_used_it_least_gets_it(tmp_path, clock):
    t = Turns(tmp_path / "used.json", clock)
    used(t, clock, "asha", 3600)
    used(t, clock, "ben", 600)
    assert who_gets_it(t, "asha", "ben") == ["ben"]
    used(t, clock, "ben", 9000)
    assert who_gets_it(t, "ben", "asha") == ["asha"]
    used(t, clock, "asha", 10)
    assert who_gets_it(t, "ben", "asha", "new") == ["new"]


def test_one_alone_gets_it_however_much_they_used_it(tmp_path, clock):
    t = Turns(tmp_path / "used.json", clock)
    used(t, clock, "ben", 9000)
    assert who_gets_it(t, "ben") == ["ben"]


def test_nobody_waits_long_after_it_got_free(tmp_path, clock, monkeypatch):
    t = Turns(tmp_path / "used.json", clock)
    assert who_gets_it(t, "ben", "asha") == ["ben", "asha"]  # nothing ran yet: first come
    used(t, clock, "ben", 9000)
    monkeypatch.setattr(turns, "LISTENS_S", 0.0)
    assert who_gets_it(t, "ben") == ["ben"]


def test_only_the_last_seven_days_count_and_they_outlive_a_restart(tmp_path, clock):
    t = Turns(tmp_path / "used.json", clock)
    used(t, clock, "asha", 1000)
    clock.now += WEEK_S - 400  # 600 of the 1,000 seconds are too long ago
    assert Turns(tmp_path / "used.json", clock).used("asha") == 400
    clock.now += 500
    assert t.used("asha") == 0
    (tmp_path / "used.json").write_text('[["asha"')  # cut short
    assert Turns(tmp_path / "used.json", clock).used("asha") == 0
