"""Do the documents lead somewhere? Every relative link in a .md, also its #heading,
and every spec, script and document that a file names.

    python3 scripts/check-docs.py
"""

import os
import re
import subprocess
import sys
from pathlib import Path

os.chdir(Path(__file__).parent.parent)
NAMES_FILES = {".html", ".md", ".py", ".rs", ".sh", ".swift", ".toml", ".ts", ".tsx", ".yml"}
NAMED = re.compile(r"(?:docs|tasks|scripts|spec)/[\w./-]+\.(?:md|py|sh|jsonl|json|swift)")


def slug(heading):
    words = re.sub(r"[^\w\- ]", "", re.sub(r"[`*]", "", heading).lower())
    return words.strip().replace(" ", "-")


def headings(file):
    return [slug(line) for line in re.findall(r"^#+ (.*)$", file.read_text("utf-8"), re.M)]


def links(file, text):
    for link in re.findall(r"\]\(([^)\s]+)\)", re.sub(r"```.*?```", "", text, flags=re.S)):
        if re.match(r"[a-z]+:", link):
            continue
        path, _, heading = link.partition("#")
        to = file.parent / path if path else file
        if not to.exists() or (heading and to.suffix == ".md" and heading not in headings(to)):
            yield f"{file}: the link {link} leads nowhere"


def names(file, text):
    specs = {f"spec/{name}.md" for name in re.findall(r"SPEC-[a-z]+(?:-[a-z]+)*", text)}
    for name in sorted(specs | set(NAMED.findall(text))):
        if not any(Path(root, name).exists() for root in (".", "python", "desktop")):
            yield f"{file}: there's no {name}"


listed = ["git", "ls-files", "--cached", "--others", "--exclude-standard"]
files = map(Path, subprocess.check_output(listed, text=True).splitlines())
wrong = []
for file in files:
    if file.suffix in NAMES_FILES and file.exists():
        text = file.read_text("utf-8")
        wrong += [*names(file, text), *(links(file, text) if file.suffix == ".md" else [])]
print("\n".join(wrong) or "Every link and name leads somewhere")
sys.exit(bool(wrong))
