"""Our interface against modal-dojo 0.1.3's (spec/fixtures, made by scripts/read-dojo.py): the same,
or listed here with the reason."""

import dataclasses
import inspect
import json
from pathlib import Path

import pytest

from postlab import dojo

THEIRS = json.loads((Path(__file__).parents[3] / "spec/fixtures/dojo-0.1.3.json").read_text())
CLASSES = THEIRS["classes"]

NOT_OURS = {
    "TrainingRun": {
        "modal_app_id": "nothing runs on Modal",
        "modal_app_url": "nothing runs on Modal",
        "function_call_id": "nothing runs on Modal",
        "function_call": "nothing runs on Modal",
        "dataset_id": "the data stays in the run's folder",
        "deployment_id": "an endpoint is found by its own ID",
        "step_times": "the app shows them",
        "substep_times": "the app shows them",
        "apply_framework_status": "only Dojo itself calls it",
        "record_latest_rollout": "only Dojo itself calls it",
        "save": "a run's own process writes it down",
        "from_stored_data": "only Dojo itself calls it",
        "add_dashboard_component": "the app has no custom parts",
    },
    "Checkpoint": {"path_relative_to_volume": "there's no volume"},
    "WandbConfig": {
        "runtime_env": "only Dojo itself calls it",
        "url": "only Dojo itself calls it",
    },
    "SlimeRecipe": dict.fromkeys(
        ["train_async", "validate_model_parallelism"], "about GPUs and Slime's command line"
    ),
}
# Ours is another one, and why.
OTHER_DEFAULTS = {
    "lr": "an adapter needs a higher rate than all of a model's weights",
    "save": "saving is on or off here, and a run saves",
    "metrics": "the same thing, written differently",
    "environment": "Dojo's are for its GPUs",
    # What a GPU takes at once and how: PostLab decides, whatever they say.
    "sglang_mem_fraction_static": "PostLab decides",
    "max_tokens_per_gpu": "PostLab decides",
    "optimizer_cpu_offload": "PostLab decides",
    "overlap_cpu_optimizer_d2h_h2d": "PostLab decides",
    "use_precision_aware_optimizer": "PostLab decides",
}


def test_every_name_is_here_or_has_a_reason():
    for name in THEIRS["names"]:
        if name in dojo.__all__:
            assert getattr(dojo, name) is not None
        else:
            with pytest.raises(ImportError, match=name):
                getattr(dojo, name)


def test_what_is_ours_alone_is_known():
    added = set(dojo.__all__) - set(THEIRS["names"])
    assert added == {
        f"{model}{kind}"
        for model in (
            "Llama3_1_8B_Instruct",
            "Llama3_2_1B_Instruct",
            "Llama3_2_3B_Instruct",
            "Qwen3_4B_Instruct_2507",
        )
        for kind in ("", "_Recipe")
    }


def value(field):
    if field.default is not dataclasses.MISSING:
        return field.default
    if field.default_factory is not dataclasses.MISSING:
        return field.default_factory()
    return None


def written(theirs):
    """A default as Dojo's source has it, as a value."""
    try:
        return eval(theirs, {"field": lambda default_factory: default_factory()}, {})  # noqa: S307
    except Exception:
        return theirs


@pytest.mark.parametrize("name", [c for c in CLASSES if c in dojo.__all__])
def test_fields_and_methods(name):
    ours, theirs = getattr(dojo, name), CLASSES[name]
    skip = NOT_OURS.get(name, {})
    fields = {f.name: f for f in dataclasses.fields(ours)} if dataclasses.is_dataclass(ours) else {}
    for field, default in theirs["fields"].items():
        if field in skip:
            assert not hasattr(ours, field), f"{field} is here, so it needs no reason"
            continue
        in_init = field in inspect.signature(ours).parameters
        assert field in fields or hasattr(ours, field) or in_init, field
        plain = default is not None and not default.startswith(("Field(", "TrainingRunStatus"))
        if field in fields and plain and field not in OTHER_DEFAULTS:
            assert value(fields[field]) == written(default), field
    for method, args in theirs["methods"].items():
        if method in skip:
            continue
        there = inspect.getattr_static(ours, method, None)
        assert there is not None, method
        if args == "property":
            assert isinstance(there, property), method
            continue
        parameters = inspect.signature(getattr(ours, method)).parameters
        for arg, default in args.items():
            assert arg in parameters, f"{method}({arg})"
            if default is not None:
                assert parameters[arg].default == written(default), f"{method}({arg})"


def test_a_recipe_has_nothing_that_dojo_has_not():
    ours = {f.name for f in dataclasses.fields(dojo.SlimeRecipe)}
    assert ours - set(CLASSES["SlimeRecipe"]["fields"]) == {"lora_rank"}
