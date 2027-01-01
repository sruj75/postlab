"""Each part of the code uses only what it may."""

import ast
from pathlib import Path

SRC = Path(__file__).parents[1] / "src" / "postlab"


def imports(file: Path) -> set[str]:
    found = set()
    for node in ast.walk(ast.parse(file.read_text())):
        if isinstance(node, ast.Import):
            found |= {name.name for name in node.names}
        elif isinstance(node, ast.ImportFrom):
            found |= {f"{node.module}.{name.name}" for name in node.names}
    return found


def test_only_the_tunnel_knows_iroh():
    files = [f for f in SRC.rglob("*.py") if any(n.split(".")[0] == "iroh" for n in imports(f))]
    assert {f.relative_to(SRC).parts[0] for f in files} == {"tunnel"}
