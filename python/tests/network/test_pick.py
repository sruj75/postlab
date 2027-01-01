"""Which Mac gets the run (SPEC-connections)."""

import json
from pathlib import Path

import pytest

from postlab import models
from postlab.network.pick import PASSES, REFUSALS, Cant, Listed, Need, Says, best, to_help, why_not
from postlab.network.pick import cant as why
from postlab.network.speeds import Speeds

# What a Mac says, as the app reads it.
IDLE = Path(__file__).parents[3] / "desktop/crates/core/tests/fixtures/info_idle.json"
SMALL, BIG = "Qwen/Qwen3-0.6B", "Qwen/Qwen3-1.7B"


def mac(letter, online=True, **says):
    says = Says(**({"stays": 0.8} | json.loads(IDLE.read_text()) | says)) if online else None
    return Listed(id=letter, name=f"Mac {letter}", url="http://a", key="k", says=says)


def need(base_model=models.MODELS[0].name, **about):
    return Need(base_model, "0.5.0", **about)


@pytest.fixture
def speeds(tmp_path):
    return Speeds(tmp_path / "speeds.json")


def of(found):
    return found and found.id


@pytest.mark.parametrize(
    ("says", "reason"),
    [
        ({}, None),
        ({"version": "0.5.1"}, Cant.OTHER_VERSION),
        ({"busy": True}, Cant.BUSY),
        ({"on_battery": True}, Cant.ON_BATTERY),
        ({"on_battery": True, "only_on_power": False}, None),
        ({"battery_low": True}, Cant.LOW_BATTERY),
        ({"max_model_gb": 0.5}, Cant.TOO_SMALL),
        ({"online": False}, Cant.OFFLINE),
    ],
)
def test_each_reason_a_mac_cant(says, reason, speeds):
    one = mac("a", **says)
    assert why(one, need()) is reason
    assert (best([one], need(), speeds) is None) == (reason is not None)


def test_a_mac_that_still_has_our_last_run_and_a_model_we_know_nothing_of():
    ours = mac("a", busy=True).model_copy(update={"holds_ours": True})
    assert why(ours, need()) is Cant.HOLDS_YOUR_JOB
    # A model that isn't on offer has no size we know: the Mac itself will say.
    assert why(mac("a", max_model_gb=0.5), need("unsloth/other-bnb-4bit")) is None


def test_the_most_memory_for_runs_wins_and_never_this_mac(speeds):
    macs = [
        mac("a", max_model_gb=6.0),
        mac("b", max_model_gb=12.0),
        mac("c", max_model_gb=12.0),
        mac("d", max_model_gb=48.0, busy=True),
    ]
    assert of(best(macs, need(), speeds)) == "b"
    macs[1].this_mac = True
    assert why(macs[1], need()) is Cant.THIS_MAC
    assert of(best(macs, need(), speeds)) == "c"
    assert best([], need(), speeds) is None


def test_a_mac_that_helps_with_a_run_is_free_for_any_other_but_an_idle_one_is_better(speeds):
    macs = [mac("a", helping=True, max_model_gb=48.0), mac("b", max_model_gb=6.0)]
    assert why(macs[0], need()) is None
    assert of(best(macs, need(), speeds)) == "b"
    assert of(best(macs[:1], need(), speeds)) == "a"
    # It helps one run at a time.
    assert of(to_help(macs, need(), speeds)) == "b"
    assert to_help(macs[:1], need(), speeds) is None


def test_only_a_macs_own_refusal_sends_a_run_on():
    assert REFUSALS["busy"] is Cant.BUSY
    others = {"invalid_dataset", "invalid_request", "http_error", "crashed", "stopped_by_host"}
    assert not others & REFUSALS.keys()
    assert why_not(mac("a"), Cant.BUSY) == "Mac a: busy with a job"


def test_the_fastest_by_its_own_measured_speed_and_the_others_by_their_memory(speeds):
    macs = [mac("a", max_model_gb=6.0), mac("b", max_model_gb=12.0), mac("c", max_model_gb=9.0)]
    model = models.MODELS[0].name

    def picked(speeds=speeds):
        return of(best(macs, need(), speeds))

    assert picked() == "b"
    speeds.saw("a", model, 600.0, 1.0)
    assert picked() == "b"  # 100 for each GB, so it's likely faster
    speeds.saw("b", model, 100.0, 1.0)
    assert picked() == "a"  # it wasn't
    speeds.saw("c", "unsloth/another-bnb-4bit", 9000.0, 1.0)
    assert picked() == "a"
    speeds.keep()
    assert picked(Speeds(speeds.file)) == "a"
    # One odd step doesn't decide it.
    speeds.saw("a", model, 1.0, 1.0)
    assert picked() == "a"


def test_where_the_run_is_over_first(speeds):
    file, small, big = models.file_for(BIG), models.weights_gb(SMALL), models.weights_gb(BIG)
    macs = [mac("a"), mac("b", has_gb={file: big})]
    # Known from another model: the first is 1.5 times as fast.
    speeds.saw("a", SMALL, 300.0, 1.0)
    speeds.saw("b", SMALL, 200.0, 1.0)
    assert speeds.of("a", BIG) == pytest.approx(300.0 * small / big)

    def picked(macs, tokens):
        return of(best(macs, need(BIG, tokens=tokens), speeds))

    assert picked(macs, 5_000.0) == "b"  # before the other one has the model, it's over
    assert picked(macs, 500_000.0) == "a"
    # It's likely to leave, and then some of it is done again.
    leaves = [mac("a", stays=0.1), mac("b", stays=1.0)]
    assert picked(leaves, 500_000.0) == "a"  # still faster
    speeds.saw("b", SMALL, 600.0, 1.0)
    assert picked(leaves, 500_000.0) == "b"
    # Nearly even: the one that did less for others lately.
    even = [mac("a", helped_h=9.0), mac("b", helped_h=2.0)]
    speeds.saw("a", BIG, 101.0, 1.0)
    speeds.saw("b", BIG, 100.0, 1.0)
    assert picked(even, 500_000.0) == "b"


def test_macs_with_other_runs_and_macs_that_said_no_are_left_out():
    macs = [mac("a"), mac("b", busy=True), mac("c", max_model_gb=0.5)]
    reasons = [why(one, need(taken=["a"], not_on=["b"])) for one in macs]
    assert reasons == [Cant.HAS_YOUR_RUN, Cant.SAID_NO, Cant.TOO_SMALL]
    assert [reason in PASSES for reason in reasons] == [True, False, False]  # what a run waits for


def test_a_mac_with_little_room_can_help_with_a_part(speeds):
    macs = [mac("a", max_model_gb=0.4), mac("b", max_model_gb=48.0, busy=True)]
    assert to_help(macs, need(), speeds) is None
    assert of(to_help(macs, need(), speeds, part=True)) == "a"


def test_a_mac_in_use_or_full_may_be_free_later():
    macs = [mac("a", available=False), mac("b", room_gb=1.0), mac("c")]
    reasons = [why(one, need()) for one in macs]
    assert reasons == [Cant.NOT_NOW, Cant.TOO_FULL, None]
    assert all(reason in PASSES for reason in reasons[:2])
    assert why(macs[1], need(), part=True) is None  # what's free is enough for some layers


def test_a_speed_counts_whatever_the_script_calls_the_model(speeds):
    speeds.saw("a", SMALL, 300.0, 1.0)
    assert speeds.of("a", models.file_for(SMALL)) == speeds.of("a", SMALL) == 300.0


def test_speeds_that_cant_be_read_are_measured_again(tmp_path):
    (tmp_path / "speeds.json").write_text('{"speeds": 3')
    speeds = Speeds(tmp_path / "speeds.json")
    assert speeds.of("a", SMALL) is None and speeds.link("a") is None
    speeds.saw_link("a", 5e6)
    speeds.saw_link("a", 0.0)
    speeds.keep()
    assert Speeds(speeds.file).link("a") == 5e6
