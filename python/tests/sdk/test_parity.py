"""Every name in SPEC-sdk's Public surface table exists in postlab and in real tinker 0.43.0."""

import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from postlab import _client
from postlab import _types as types
from postlab import _weights as weights

tinker = pytest.importorskip("tinker")  # dev extra only

# What the app's form uses, under Tinker's names (SPEC-sdk).
postlab = SimpleNamespace(**{**vars(_client), "types": types, "weights": weights})
SPEC = Path(__file__).resolve().parents[3] / "spec" / "SPEC-sdk.md"
POSTLAB_ONLY = {
    "close",
    "done",
    "model_path",
    "weights.download",
}  # documented as PostLab additions


def surface() -> list[tuple[str, str]]:
    """(owner, name) pairs from the table, e.g. ("TrainingClient", "forward_backward")."""
    text = SPEC.read_text()
    table = text[text.index("## Public surface") : text.index("## Behavior")]
    pairs = []
    for row in table.splitlines():
        cells = [c.strip() for c in row.strip().strip("|").split("|")]
        if len(cells) != 2 or not cells[0].startswith("`"):
            continue
        owner = re.match(r"`([\w.]+)", cells[0])[1]
        if owner == "postlab.weights.download":
            pairs.append(("postlab", "weights.download"))
            continue
        if owner == "postlab.types":
            for type_name, methods in re.findall(r"`(\w+)`(?: \(([^)]*)\))?", cells[1]):
                pairs.append(("types", type_name))
                pairs += [(f"types.{type_name}", m) for m in re.findall(r"`(\w+)`", methods)]
            continue
        names = re.findall(r"`\.?(\w+)[(`]", cells[1])
        pairs += [(owner, m) for m in names if m != "await"]  # "await-able": own test below
    return pairs


def resolve(root, owner: str):
    obj = root
    for part in owner.split("."):
        obj = getattr(obj, part)
    return obj


def has(root, owner: str, name: str) -> bool:
    try:
        target = resolve(root, owner)
    except AttributeError:
        return False
    if hasattr(target, name):
        return True
    fields = getattr(target, "model_fields", None) or getattr(target, "__dataclass_fields__", {})
    return name in fields


def test_the_table_was_read():
    pairs = surface()
    assert ("TrainingClient", "forward_backward") in pairs
    assert ("types.ModelInput", "from_ints") in pairs
    assert ("APIFuture", "result") in pairs
    assert len(pairs) >= 35


@pytest.mark.parametrize(("owner", "name"), surface())
def test_name_exists_in_postlab(owner, name):
    if owner == "postlab":
        assert callable(resolve(postlab, name))
        return
    if owner == "SamplingClient" and name == "model_path":  # an instance attribute
        path = "postlab://s_abc123/sampler_weights/x"
        assert _client.SamplingClient(None, model_path=path).model_path == path
        return
    assert has(postlab, owner.replace("APIFuture[T]", "APIFuture"), name), f"{owner}.{name}"


@pytest.mark.parametrize(("owner", "name"), surface())
def test_name_exists_in_tinker(owner, name):
    if name in POSTLAB_ONLY or f"{owner}.{name}".removeprefix("postlab.") in POSTLAB_ONLY:
        pytest.skip("PostLab-only name")
    assert has(tinker, owner, name), f"tinker has no {owner}.{name}"


def test_futures_are_awaitable_in_both():
    assert hasattr(_client.APIFuture, "__await__") and hasattr(tinker.APIFuture, "__await__")


def test_get_info_matches_tinker_fields(service):
    tc = service.create_lora_training_client(base_model="unsloth/tiny-bnb-4bit", rank=4)
    info = tc.get_info()
    assert isinstance(info, types.GetInfoResponse)
    assert info.model_id == tc.session_id and info.lora_rank == 4 and info.is_lora is True
    assert info.model_data.model_name == "unsloth/tiny-bnb-4bit"
    ours = set(types.GetInfoResponse.model_fields)
    theirs = set(tinker.types.GetInfoResponse.model_fields)
    assert ours <= theirs, ours - theirs


def spec_parameters() -> list[tuple[str, str, list[str]]]:
    """(owner, method, parameter names) for each `method(params)` in the table."""
    text = SPEC.read_text()
    table = text[text.index("## Public surface") : text.index("## Behavior")]
    out = []
    for row in table.splitlines():
        cells = [c.strip() for c in row.strip().strip("|").split("|")]
        if len(cells) != 2 or not cells[0].startswith("`"):
            continue
        owner = re.match(r"`([\w.]+)", cells[0])[1]
        if owner.startswith("postlab"):
            continue
        for method, params in re.findall(r"`\.?(\w+)\(([^)]*)\)`", cells[1]):
            names = [p.split("=")[0].strip() for p in params.split(",")]
            names = [n for n in names if n and n not in ("*", "...")]
            if names:
                out.append((owner, method, names))
    return out


@pytest.mark.parametrize(("owner", "method", "params"), spec_parameters())
def test_parameters_match_tinker(owner, method, params):
    import inspect

    ours = inspect.signature(getattr(resolve(postlab, owner), method)).parameters
    theirs = inspect.signature(getattr(resolve(tinker, owner), method)).parameters
    for name in params:
        assert name in ours, f"postlab {owner}.{method} has no parameter {name}"
        assert name in theirs, f"tinker {owner}.{method} has no parameter {name}"
        if ours[name].default is not inspect.Parameter.empty:
            assert ours[name].default == theirs[name].default, f"{owner}.{method}({name}=...)"


def test_parameters_were_read():
    found = {(o, m) for o, m, _ in spec_parameters()}
    assert ("ServiceClient", "create_lora_training_client") in found
    assert ("TrainingClient", "optim_step") in found
