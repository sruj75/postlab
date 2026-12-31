"""scripts/check-model.py is run by hand, with real files. Here it only has to fit the engine."""

import importlib.util
from pathlib import Path

from postlab import _types as types
from postlab.engine.session import Session

from .conftest import tiny_factory

SCRIPT = Path(__file__).parents[3] / "scripts/check-model.py"


def test_it_reads_the_examples_and_gets_an_answer():
    spec = importlib.util.spec_from_file_location("check_model", SCRIPT)
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    assert len(script.load_examples(script.SAMPLE)) > script.HELD_OUT
    request = types.CreateSessionRequest(base_model="unsloth/tiny-bnb-4bit", rank=4)
    session = Session.create("s_c4ec4e", request, tiny_factory())
    assert len(script.our_words(session, None, [1, 5, 9])) == 40
