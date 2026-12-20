"""The toy "did it learn?" task: answer in pirate speak (SPEC-recipes: Toy dataset)."""

import json
import re
from pathlib import Path

DATA = Path(__file__).parent / "data"
TRAIN_PATH = DATA / "pirate_toy.jsonl"
EVAL_PROMPTS: list[str] = json.loads((DATA / "pirate_eval.json").read_text())

MARKERS = ["arr", "matey", "ahoy", "ye", "aye", "me hearties"]
_PATTERNS = [re.compile(rf"\b{re.escape(m)}\b", re.IGNORECASE) for m in MARKERS]


def is_pirate(text: str) -> bool:
    """At least 2 distinct markers, matched on word boundaries."""
    return sum(1 for p in _PATTERNS if p.search(text)) >= 2
