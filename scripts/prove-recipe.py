"""Is a recipe proven? (SPEC-ready-runs: What "proven" means)

    postlab start scripts/prove-recipe.py chat                      # three seeds, smallest model
    postlab start scripts/prove-recipe.py chat --model Qwen/Qwen3-1.7B --seeds 1

Trains on public data and measures on data held back from it, before and after. The result goes to
``proven.json``, which ``postlab recipes list`` and docs/recipes.md show. With ``--try`` it's only
printed: for finding good settings.
"""

import argparse
import json
import re
import time
from datetime import date
from pathlib import Path

from postlab import HuggingFaceDataset, TrainConfig, recipes

ROOT = Path(__file__).parents[1]
PROVEN = ROOT / "python/src/postlab/training/recipes/proven.json"
SMALLEST = "Qwen/Qwen3-0.6B"
SHORT = "Answer in one short sentence, in plain words. No lists and no headings."


SHORT_ENOUGH = 800  # letters in a conversation: a small Mac trains on it in about a second


def length(chat):
    return sum(len(m["content"]) for m in chat)


class NoRobots(HuggingFaceDataset):
    """Conversations written by people. Only the short ones."""

    def __init__(self, count, only_questions=False):
        super().__init__(
            "HuggingFaceH4/no_robots", input_column="messages", input_format="messages"
        )
        self.count, self.only_questions = count, only_questions

    def rows(self):
        found = 0
        for row in super().rows():
            chat = row["messages"]
            if self.only_questions:
                chat = [m for m in chat if m["role"] == "user"][:1]
            if length(chat) < (300 if self.only_questions else SHORT_ENOUGH):
                yield {"messages": chat}
                found += 1
            if found == self.count:
                return


class UltraFeedback(HuggingFaceDataset):
    """Pairs of answers, scored by a stronger model."""

    def __init__(self, count):
        super().__init__(
            "trl-lib/ultrafeedback_binarized", input_column="chosen", input_format="raw"
        )
        self.count = count

    def rows(self):
        found = 0
        for row in super().rows():
            if all(length(row[k]) < SHORT_ENOUGH for k in ("chosen", "rejected")):
                yield row
                found += 1
            if found == self.count:
                return


# The recipe, its data, what's measured, and whether more of it is better.
HOW = {
    "chat": (recipes.Chat, NoRobots, {}, "eval/loss", False),
    "preferences": (recipes.Preferences, UltraFeedback, {}, "eval/better", True),
    "teacher": (
        recipes.Teacher,
        lambda count: NoRobots(count, only_questions=True),
        {"prompt": SHORT},
        "eval/loss",
        False,
    ),
}


def one(name, model, seed, count, **settings):
    recipe, data, needs, measure, _ = HOW[name]
    began = time.monotonic()
    # More held back than usual: with ten of them the answer would be luck.
    settings = {"hold_back": count // 4, **settings}
    recipe = recipe(**needs, **settings, extra_config={"seed": seed, "rollout_seed": seed})
    run = TrainConfig(model=model, dataset=data(count), recipe=recipe).train()
    said = re.findall(rf"^step (\d+)/.*{measure}=(\S+)", (run.folder / "run.log").read_text(), re.M)
    found = {
        "seed": seed,
        "before": float(said[0][1]),
        "after": float(said[-1][1]),
        "minutes": round((time.monotonic() - began) / 60, 1),
    }
    print("RESULT", model, settings, [float(x) for _, x in said], found, flush=True)
    return found, run


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("recipe", choices=HOW)
    ap.add_argument("--model", default=SMALLEST)
    ap.add_argument("--seeds", type=int, nargs="+", default=[1, 2, 3])
    ap.add_argument("--examples", type=int, default=160)
    ap.add_argument("--set", type=json.loads, default={}, help='with --try: {"lr": 3e-4}')
    ap.add_argument("--try", dest="only_try", action="store_true")
    a = ap.parse_args()
    if a.set and not a.only_try:
        ap.error("a proof is with the recipe's own settings: --set needs --try")
    recipe, _, _, measure, more = HOW[a.recipe]
    runs = []
    for seed in a.seeds:
        found, run = one(a.recipe, a.model, seed, a.examples, **a.set)
        runs.append(found)
    better = [r["after"] > r["before"] if more else r["after"] < r["before"] for r in runs]
    print(f"{sum(better)} of {len(runs)} are better than the untrained model.")
    if a.only_try:
        return
    if not all(better):
        raise SystemExit("Not proven. Nothing was written.")
    config = run.config
    known = json.loads(PROVEN.read_text()) if PROVEN.exists() else []
    known = [k for k in known if (k["recipe"], k["model"]) != (recipe.__name__, a.model)]
    known.append(
        {
            "recipe": recipe.__name__,
            "model": a.model,
            "data": config["dataset"]["hf_repo"],
            "examples": a.examples,
            "held_back": a.examples // 4,
            "steps": run.steps,
            "settings": {k: config["recipe"][k] for k in ("lr", "global_batch_size", "num_epoch")},
            "measure": measure,
            "runs": runs,
            "date": str(date.today()),
        }
    )
    known.sort(key=lambda k: (k["recipe"], k["model"] != SMALLEST, k["model"]))
    PROVEN.write_text(json.dumps(known, indent=2) + "\n")


if __name__ == "__main__":
    main()
