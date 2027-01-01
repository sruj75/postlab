import dataclasses
import json
import re
from pathlib import Path

import pytest

from postlab import models


def test_every_name_leads_to_one_file():
    files = [models.file_for(m.name) for m in models.MODELS]
    assert len(set(files)) == len(files)
    assert models.file_for("Qwen/Qwen3-4B-Instruct-2507") == (
        "unsloth/Qwen3-4B-Instruct-2507-bnb-4bit"
    )
    assert all(models.file_for(f) == f for f in files)
    assert models.file_for("unsloth/Phi-3-mini-bnb-4bit") == "unsloth/Phi-3-mini-bnb-4bit"


@pytest.mark.parametrize(
    "name, why",
    [
        ("openai/gpt-oss-20b", "mixture of experts"),
        ("Qwen/Qwen3-30B-A3B", "mixture of experts"),
        ("meta-llama/Llama-3.3-70B-Instruct", "too big for one Mac"),
        ("Qwen/Qwen3.5-4B", "PostLab will make its own"),
        ("me/mine", "doesn't know the model 'me/mine'"),
        ("unsloth/../x-bnb-4bit", "doesn't know"),
    ],
)
def test_a_no_says_why_and_what_works(name, why):
    with pytest.raises(ValueError, match=re.escape(why)) as e:
        models.file_for(name)
    assert "Qwen/Qwen3-0.6B" in str(e.value)


def test_how_many_fit():
    # A 16 GB Mac at 75%, one with 8 GB, exactly what the estimate says, and too little.
    limits = {12.0: 11, 6.0: 8, 2.1: 4, 1.0: 0}
    assert {gb: len(models.that_fit(gb)) for gb in limits} == limits


def test_the_biggest_that_fits():
    assert models.instead_of("Qwen/Qwen3-8B", 6.0).endswith("is Qwen/Qwen3-4B-Instruct-2507.")
    assert models.instead_of("unsloth/Qwen3-8B-bnb-4bit", 1.2).endswith("Qwen2.5-0.5B-Instruct.")
    for name, room in [
        ("Qwen/Qwen3-8B", 12.0),
        ("Qwen/Qwen3-8B", 0.0),
        ("unsloth/x-bnb-4bit", 1.0),
    ]:
        assert models.instead_of(name, room) == ""


def test_the_app_has_the_same_list():
    fixture = Path(__file__).parents[2] / "spec/fixtures/models.json"
    assert [dataclasses.asdict(m) for m in models.MODELS] == json.loads(fixture.read_text())
    assert [m.need_gb for m in models.MODELS] == sorted(m.need_gb for m in models.MODELS)
