"""Pairing codes: every case in the fixture the Swift tests read too."""

import json
from pathlib import Path

import pytest

from postlab.net.code import PairingCode, PairingError, is_pairing_code

FIXTURE = json.loads(
    (Path(__file__).resolve().parents[3] / "spec/fixtures/pairing_codes.json").read_text()
)


def test_text_is_exactly_what_a_host_makes():
    want = FIXTURE["text"]
    code = PairingCode(want["id"], want["key"])
    assert code.text == want["code"]
    assert PairingCode.parse(code.text) == code


@pytest.mark.parametrize("case", FIXTURE["good"], ids=lambda c: repr(c["code"][:24]))
def test_good_codes(case):
    assert PairingCode.parse(case["code"]) == PairingCode(case["id"], case["key"])


@pytest.mark.parametrize("case", FIXTURE["bad"], ids=lambda c: f"{c['problem']}-{c['code'][:30]!r}")
def test_bad_codes_say_whats_wrong(case):
    with pytest.raises(PairingError) as e:
        PairingCode.parse(case["code"])
    assert e.value.problem == case["problem"]
    assert str(e.value)


def test_errors_and_repr_never_show_the_key():
    key = FIXTURE["text"]["key"]
    assert key not in repr(PairingCode(FIXTURE["text"]["id"], key))
    for case in FIXTURE["bad"]:
        with pytest.raises(PairingError) as e:
            PairingCode.parse(case["code"])
        assert key not in str(e.value)


def test_a_checkpoint_path_or_url_is_not_a_pairing_code():
    assert is_pairing_code(FIXTURE["text"]["code"])
    assert is_pairing_code("postlab://pair?h=192.168.1.20:8790&k=x")  # old, but meant as one
    assert not is_pairing_code("http://127.0.0.1:8790")
    assert not is_pairing_code("postlab://s_abc/weights/step-1")
