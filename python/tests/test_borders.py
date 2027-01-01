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


# What a part may use of the others. All may use what lies in postlab/ itself. The gateway hands
# Network the Macs that the app says are there.
MAY = {"gateway": {"runs", "network"}, "runs": {"network"}, "network": set()}
# What still crosses a border, and goes as tasks/four-parts is done. Never add to it.
STILL = {
    ("gateway/__main__.py", "network.place"),
    ("gateway/__main__.py", "network.plan"),
    ("gateway/__main__.py", "network.sharing"),
    ("gateway/__main__.py", "network.team"),
    ("runs/run.py", "network.answers"),
    ("runs/run.py", "network.helping"),
    ("runs/run.py", "network.keep"),
    ("runs/run.py", "network.place"),
    ("runs/run.py", "network.sharing"),
    ("runs/run.py", "network.team"),
    ("runs/runs.py", "network.helping"),
    ("runs/runs.py", "network.keep"),
    ("runs/runs.py", "network.place"),
    ("runs/runs.py", "network.sharing"),
    ("runs/runs.py", "network.team"),
    ("runs/shelf.py", "network.state_files"),
    ("network/helping.py", "runs.run"),
}


def test_each_part_uses_only_the_next():
    crossed, inside = set(), {file.stem for file in (SRC / "network").glob("*.py")}
    for part, may in MAY.items():
        for file in (SRC / part).rglob("*.py"):
            for name in imports(file):
                package, other, *rest = [*name.split("."), "", ""]
                if package != "postlab" or other == part or not (SRC / other).is_dir():
                    continue
                # Of Network, only what its __init__.py offers.
                if other not in may or (other == "network" and rest[0] in inside):
                    crossed.add((str(file.relative_to(SRC)), f"{other}.{rest[0]}"))
    assert crossed == STILL


def test_only_the_tunnel_knows_iroh():
    files = [f for f in SRC.rglob("*.py") if any(n.split(".")[0] == "iroh" for n in imports(f))]
    assert {f.relative_to(SRC).parts[0] for f in files} == {"tunnel"}
