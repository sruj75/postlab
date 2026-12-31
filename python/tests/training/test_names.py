"""No outside brand in what people see (SPEC-ready-runs, What we assume)."""

import ast
import re
from pathlib import Path

import pytest

import postlab
from postlab.training import cli

SRC = Path(postlab.__file__).parent
BRANDS = re.compile(
    r"tinker|thinking ?machines|dojo|\bmodal\b|cookbook|spindle|slime|\bmiles\b", re.I
)
# Not words to anybody: names in the SDK's format and environment, and what old scripts may say.
FORMAT = {
    "tinker",
    "tinker://",
    "tinker_path",
    "TINKER_BASE_URL",
    "TINKER_API_KEY",
    "DojoError",
    "DojoConfigError",
    "slime",
    "slime_git_repository",
    "slime_git_revision",
    "pip install -U tinker",
    "tinker checkpoint download",  # what their tools call a download
    "tinker_cookbook.weights.download",
}
SEEN = ["_connect.py", "_own_code.py", "models.py", *(f"{d}/*.py" for d in ("training", "gateway"))]


def test_public_names():
    assert not [n for n in postlab.__all__ if BRANDS.search(n)]
    assert not [n for n in dir(postlab) if BRANDS.search(n)]


@pytest.mark.parametrize(
    "file", [f for p in SEEN for f in sorted(SRC.glob(p))], ids=lambda f: f.stem
)
def test_messages(file):
    if file.name == "compatible.py":
        return  # all of it is what such scripts say
    tree = ast.parse(file.read_text())
    docs = {
        id(n.body[0].value)
        for n in ast.walk(tree)
        if isinstance(n, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef)
        and n.body
        and isinstance(n.body[0], ast.Expr)
    }
    said = [
        n.value
        for n in ast.walk(tree)
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docs
    ]
    assert not [s for s in said if BRANDS.search(s) and s not in FORMAT]


def test_the_command(capsys):
    def every(parser):
        yield parser.format_help()
        for action in parser._actions:
            for sub in (action.choices or {}).values() if isinstance(action.choices, dict) else ():
                yield from every(sub)

    said = "\n".join(every(cli.parser()))
    assert "postlab run list" in said.replace("usage: ", "") and not BRANDS.search(said)


def test_the_skill():
    assert not [w for w in BRANDS.findall(cli.SKILL.read_text())]
