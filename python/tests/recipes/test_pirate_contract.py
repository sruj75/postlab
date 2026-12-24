"""The pirate rule, shared with the app's Self-test checklist: spec/fixtures/pirate_cases.json."""

import json
from pathlib import Path

import pytest

from postlab.recipes import pirate

CASES = json.loads(
    (Path(__file__).resolve().parents[3] / "spec" / "fixtures" / "pirate_cases.json").read_text()
)


@pytest.mark.parametrize("case", CASES, ids=lambda c: repr(c["text"])[:40])
def test_shared_pirate_cases(case):
    assert pirate.is_pirate(case["text"]) is case["pirate"]


def test_fixture_covers_both_outcomes():
    assert {c["pirate"] for c in CASES} == {True, False}
    assert len(CASES) >= 15
