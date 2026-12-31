"""Progress protocol (recipes → app): the shared fixture parses, and bad lines are rejected."""

import json
from pathlib import Path

import pydantic
import pytest

from postlab.progress import ProgressEvent, parse_line

FIXTURE = Path(__file__).resolve().parents[2] / "spec" / "fixtures" / "progress.jsonl"
ALL_EVENTS = {
    "validated",
    "started",
    "session",
    "step",
    "held_out",
    "numbers",
    "wrote",
    "trained",
    "checkpoint",
    "waiting",
    "resumed",
    "download",
    "adapter",
    "compare",
    "done",
    "error",
    "cancelled",
}


def test_fixture_covers_every_event_type():
    seen = {json.loads(line)["event"] for line in FIXTURE.read_text().splitlines() if line}
    assert seen == ALL_EVENTS


@pytest.mark.parametrize("line", [ln for ln in FIXTURE.read_text().splitlines() if ln])
def test_fixture_line_round_trips(line):
    event = parse_line(line)
    assert event.model_dump(mode="json", exclude_none=True) == json.loads(line)
    assert parse_line(event.to_line()) == event


def test_unknown_event_rejected():
    with pytest.raises(pydantic.ValidationError):
        parse_line('{"event":"teleport","step":1}')


def test_missing_field_rejected():
    with pytest.raises(pydantic.ValidationError):
        parse_line('{"event":"step","step":1}')


def test_done_without_session_is_allowed_for_close_at_end():
    event = parse_line('{"event":"done","first_loss":2.0,"final_loss":1.0}')
    assert event.session_id is None


def test_to_line_is_single_line_json():
    event = ProgressEvent.validate_python(
        {"event": "compare", "prompt": "a\nb", "base": "x", "finetuned": "y"}
    )
    line = event.to_line()
    assert "\n" not in line
    assert json.loads(line)["prompt"] == "a\nb"
