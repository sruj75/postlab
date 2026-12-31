"""The licences of everything inside the app, as one text. Fails if one doesn't go with ours.

    python3 scripts/licences.py >build/licences.txt

Not in it: PyTorch and the other Python packages. Setup downloads them from where they're
published, each with its licence.
"""

import json
import re
import subprocess
import sys
from pathlib import Path
from typing import NamedTuple

REPO = Path(__file__).resolve().parent.parent
DESKTOP = REPO / "desktop"
APACHE = (REPO / "LICENSE").read_text()

# What may be inside a program under Apache 2.0. MPL-2.0 wants its source to be easy to find: that's
# what the addresses are for.
FINE = {
    *("0BSD", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "CC0-1.0", "ISC", "MIT", "MIT-0"),
    *("MPL-2.0", "OFL-1.1", "Unicode-3.0", "Unlicense", "Zlib"),
}
# Some packages only name their licence. Its words are then those of another package, from here on.
BEGINS = {
    "MIT": "Permission is hereby granted, free of charge",
    "BSD-3-Clause": "Redistribution and use in source",
    "MPL-2.0": "Mozilla Public License",
}


class Package(NamedTuple):
    name: str
    version: str
    licence: str
    where: str
    texts: list[str]
    by: str = ""

    def fits(self):
        """Of "A OR B" one is enough, of "A AND B" both count."""
        plain = re.sub(r"[()]| WITH LLVM-exception", "", self.licence).replace("/", " OR ")
        return any(
            all(part.strip() in FINE for part in choice.split(" AND "))
            for choice in plain.split(" OR ")
        )

    def __str__(self):
        return f"{self.name} {self.version}".strip() + f" ({self.licence}), {self.where}"


def said_by(*command):
    return subprocess.run(command, cwd=DESKTOP, check=True, capture_output=True, text=True).stdout


def texts(folder):
    named = re.compile(
        r"(licen[sc]e|copying|unlicense|notice|copyright)(?!.*\.(rs|js|toml)$)", re.I
    )
    files = sorted(f for f in folder.iterdir() if f.is_file() and named.match(f.name))
    return [f.read_text("utf-8", "replace") for f in files]


def rust():
    """Every crate that's compiled into the app. Those that only help to build it aren't in it."""
    args = ["--format-version", "1", "--locked", "--filter-platform", "aarch64-apple-darwin"]
    found = json.loads(said_by("cargo", "metadata", *args))
    needs = {
        node["id"]: [d["pkg"] for d in node["deps"] if any(not k["kind"] for k in d["dep_kinds"])]
        for node in found["resolve"]["nodes"]
    }
    inside, left = set(), [p["id"] for p in found["packages"] if p["name"] == "postlab"]
    while left:
        if (one := left.pop()) not in inside:
            inside.add(one)
            left += needs[one]
    for p in found["packages"]:
        if p["id"] in inside and p["source"]:  # the others are ours
            where = p["repository"] or f"https://crates.io/crates/{p['name']}"
            by = ", ".join(re.sub(r"\s*<.*?>", "", name) for name in p["authors"])
            folder = Path(p["manifest_path"]).parent
            yield Package(p["name"], p["version"], p["license"] or "", where, texts(folder), by)


def npm():
    seen, left = set(), list(json.loads((DESKTOP / "package.json").read_text())["dependencies"])
    while left:
        if (name := left.pop()) not in seen:
            seen.add(name)
            folder = DESKTOP / "node_modules" / name
            p = json.loads((folder / "package.json").read_text())
            left += p.get("dependencies", {})
            where = f"https://www.npmjs.com/package/{name}"
            yield Package(name, p["version"], p.get("license", ""), where, texts(folder))


def others():
    build = (REPO / "scripts/build-app.sh").read_text()
    uv = re.search(r"^UV_VERSION=(.*)$", build, re.M)[1]
    yield Package("uv", uv, "Apache-2.0", "https://github.com/astral-sh/uv", [APACHE])
    version = said_by("rustc", "--version").split()[1]
    where = "https://github.com/rust-lang/rust"
    yield Package("Rust's standard library", version, "Apache-2.0", where, [APACHE])
    font = (DESKTOP / "ui/src/fonts/OFL.txt").read_text()
    where = "https://github.com/Omnibus-Type/Archivo"
    yield Package("Archivo", "", "OFL-1.1", where, [font])
    proto = texts(REPO / "python/src/postlab/gateway/proto")
    where = "https://pypi.org/project/tinker"
    yield Package("tinker's message formats", "", "Apache-2.0", where, proto)


def usual(package, packages):
    """The words of licences that a package only names."""
    if "Apache-2.0" in package.licence:
        return [APACHE]
    said = [f"Copyright (c) {package.by or f'the {package.name} authors'}"]
    for licence in package.licence.split(" AND "):
        begins = BEGINS[licence]
        known = (t for p in packages if p.licence == licence for t in p.texts if begins in t)
        text = next(known)
        said.append(text[text.index(begins) :])
    return ["\n\n".join(said)]


def main():
    packages = sorted([*rust(), *npm(), *others()], key=lambda p: (p.name.lower(), p.version))
    if bad := [f"\n  {p}" for p in packages if not p.fits()]:
        sys.exit("licences: these don't go with Apache 2.0, or say nothing" + "".join(bad))
    same = {" ".join(APACHE.split()): (APACHE, ["PostLab, https://github.com/sruj75/postlab"])}
    for package in packages:
        for text in package.texts or usual(package, packages):
            same.setdefault(" ".join(text.split()), (text, []))[1].append(str(package))
    print("PostLab is licensed under the Apache License, Version 2.0: the first text below.\n")
    print(
        "The work of others is inside the app too, each under its own licence. The Python packages"
    )
    print("that PostLab downloads when it's set up have theirs beside them.")
    for text, whose in same.values():
        print("\n" + "=" * 80, *whose, "-" * 80, "", text.strip("\n"), sep="\n")


if __name__ == "__main__":
    main()
