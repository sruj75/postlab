"""No outside brand in what people see (capability map, decision 10). Not meant: licence notices,
and names that people need to find their things, such as models and Hugging Face."""

import ast
import re
from pathlib import Path

import pytest

import postlab
from postlab import cli

SRC = Path(postlab.__file__).parent
BRANDS = re.compile(r"tinker|thinking ?machines|\bmodal\b|cookbook|spindle", re.I)
# Not words to anybody: names in the SDK's format and environment.
FORMAT = {
    "tinker",
    "tinker://",
    "tinker_path",
    "TINKER_BASE_URL",
    "TINKER_API_KEY",
    "pip install -U tinker",
    "tinker checkpoint download",  # what their tools call a download
    "tinker_cookbook.weights.download",
}
# The package that scripts import, only as code.
PACKAGE = re.compile(r"^ *import tinker$|\btinker\.(?=[A-Z])|\bTINKER_BASE_URL\b", re.M)
SEEN = ["__init__.py", "_connect.py", "_log.py", "_refused.py", "cli.py", "models.py"]
SEEN += ["app/*.py", "gateway/*.py", "runs/*.py", "network/*.py"]


def test_public_names():
    assert not [n for n in postlab.__all__ if BRANDS.search(n)]
    assert not [n for n in dir(postlab) if BRANDS.search(n)]


@pytest.mark.parametrize(
    "file", [f for p in SEEN for f in sorted(SRC.glob(p))], ids=lambda f: f.stem
)
def test_messages(file):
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
    assert "postlab start" in said.replace("usage: ", "") and not BRANDS.search(said)


def test_the_skill_and_the_scripts():
    said = "".join(f.read_text() for f in cli.SKILL.iterdir() if f.is_file())
    said = re.sub(PACKAGE, "", said).replace("tinker://", "")  # how a saved state's address begins
    assert not [w for w in BRANDS.findall(said)]
