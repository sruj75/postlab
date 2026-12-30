#!/bin/bash
# A script gives the same with the oldest `tinker` that PostLab supports, the one we name, and the newest.
# The newest isn't ours to fix at once, so it may fail: it's shown, and doesn't stop a release.
#
#   PYTHON=path/to/python scripts/tinker-versions.sh [VERSION...]
set -euo pipefail
cd "$(dirname "$0")/../python"
PYTHON="${PYTHON:-python3}"
folder="${TINKERS:-$(mktemp -d)}"
oldest="$("$PYTHON" -c 'from postlab.gateway.api import OLDEST; print(OLDEST)').0"
named="$(sed -n 's/^ *"tinker==\([0-9.]*\)".*/\1/p' pyproject.toml | head -1)"
newest="$(curl -fsS https://pypi.org/pypi/tinker/json | "$PYTHON" -I -c 'import json, sys; print(json.load(sys.stdin)["info"]["version"])')"

try() { # a version
  [[ -d "$folder/$1/tinker" ]] || uv pip install -q --no-deps --python "$PYTHON" --target "$folder/$1" "tinker==$1"
  POSTLAB_TINKERS="$folder/$1" "$PYTHON" -m pytest -q --tb=short tests/gateway/test_versions.py -k "$1"
}

for version in "${@:-$oldest}" "$named"; do
  echo "tinker $version"
  try "$version"
done
if [[ "$newest" != "$named" ]]; then
  echo "tinker $newest, the newest"
  try "$newest" || echo "The newest one doesn't work yet."
fi
