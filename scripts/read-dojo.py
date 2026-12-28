"""Writes down modal-dojo's interface from its own files, for tests/training to hold ours against:

    python3 -I scripts/read-dojo.py <the unpacked wheel's modal_dojo folder> > spec/fixtures/dojo-0.1.3.json

Only names, arguments and defaults, read without running any of it. MIT, (c) 2025 Modal Labs.
"""

import ast
import json
import sys
from pathlib import Path

ROOT = Path(sys.argv[1])
CLASSES = {
    "common/train.py": ["TrainConfig"],
    "common/dataset.py": ["DatasetConfig", "HuggingFaceDataset", "OnlineRollout"],
    "common/run.py": ["TrainingRun"],
    "common/checkpoint.py": ["CheckpointType", "Checkpoint"],
    "common/endpoint.py": ["Endpoint"],
    "common/wandb.py": ["WandbConfig"],
    "common/models/base.py": ["ModelConfig", "HFModelConfiguration", "ParsedResponse", "ToolCall"],
    "common/models/qwen3_0_6b.py": ["Qwen3_0_6B"],
    "common/models/qwen3_1_7b.py": ["Qwen3_1_7B"],
    "common/models/qwen3_4b.py": ["Qwen3_4B"],
    "common/models/qwen3_8b.py": ["Qwen3_8B"],
    "train_recipes/slime_recipe/recipe.py": ["SlimeRecipe"],
    "train_recipes/slime_recipe/qwen3_0_6b.py": ["Qwen3_0_6B_Recipe"],
    "train_recipes/slime_recipe/qwen3_1_7b.py": ["Qwen3_1_7B_Recipe"],
    "train_recipes/slime_recipe/qwen3_4b.py": ["Qwen3_4B_Recipe"],
    "train_recipes/slime_recipe/qwen3_8b.py": ["Qwen3_8B_Recipe"],
}


def arguments(function: ast.FunctionDef) -> dict[str, str | None]:
    """Each argument's default, as it's written there. None: it has to be given."""
    a = function.args
    placed = a.posonlyargs + a.args
    defaults = [None] * (len(placed) - len(a.defaults)) + a.defaults
    every = [*zip(placed, defaults, strict=True), *zip(a.kwonlyargs, a.kw_defaults, strict=True)]
    return {x.arg: d and ast.unparse(d) for x, d in every if x.arg not in ("self", "cls")}


def about(node: ast.ClassDef) -> dict:
    fields, methods = {}, {}
    for x in node.body:
        if isinstance(x, ast.AnnAssign) and not ast.unparse(x.annotation).startswith("ClassVar"):
            fields[x.target.id] = x.value and ast.unparse(x.value)
        elif isinstance(x, ast.Assign) and isinstance(x.targets[0], ast.Name):
            fields[x.targets[0].id] = ast.unparse(x.value)
        elif isinstance(x, ast.FunctionDef):
            is_property = any(ast.unparse(d) == "property" for d in x.decorator_list)
            methods[x.name] = "property" if is_property else arguments(x)
    public = {n: m for n, m in methods.items() if n == "__init__" or not n.startswith("_")}
    fields = {n: v for n, v in fields.items() if not n.startswith("_")}
    return {"fields": fields, "methods": public}


def main() -> None:
    top = ast.parse((ROOT / "__init__.py").read_text())
    names = next(
        ast.literal_eval(x.value)
        for x in top.body
        if isinstance(x, ast.Assign) and x.targets[0].id == "__all__"
    )
    classes = {}
    for file, wanted in CLASSES.items():
        tree = ast.parse((ROOT / file).read_text())
        found = {x.name: x for x in tree.body if isinstance(x, ast.ClassDef)}
        classes |= {name: about(found[name]) for name in wanted}
    json.dump({"version": "0.1.3", "names": sorted(names), "classes": classes}, sys.stdout, indent=1)


if __name__ == "__main__":
    main()
