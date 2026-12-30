#!/bin/bash
# Your Mac and two of GitHub's: yours asks, theirs lend (docs/cloud-macs.md). Push first: that starts theirs.
#
#   scripts/cloud/ask.sh [RUN]   the newest run of macs.yml, or this one
#
# It's a PostLab without a window and with a name and key of its own, so the installed one and your screen are left
# alone. Quit the installed one first, though: scripts find only one PostLab on a Mac.
set -euo pipefail
cd "$(dirname "$0")/../.."

run="${1:-$(gh run list --workflow macs.yml --branch sruj75/cloud-macs --limit 1 --json databaseId --jq '.[0].databaseId')}"
folder="$(mktemp -d)"
say() { printf '%s  %s\n' "$(date +%H:%M:%S)" "$*"; }
about() { gh run view "$run" --json status,attempt,jobs --jq "$1"; }
nc -z 127.0.0.1 8791 2>/dev/null && { say "PostLab is open. Quit it first."; exit 1; }

# The same PostLab as theirs, whatever you change here meanwhile. Built before there are Macs that wait for it.
mkdir "$folder/tree"
git archive "$(gh run view "$run" --json headSha --jq .headSha)" desktop python docs | tar -x -C "$folder/tree"
UV_PROJECT_ENVIRONMENT="$folder/tree/python/.venv" uv sync -q --frozen --all-extras --project "$folder/tree/python"
unset POSTLAB_TEST_PYTHON
cd "$folder/tree/desktop"
cargo test -q -p postlab-core --test scripts_real --no-run
cd "$OLDPWD"

# GitHub drops a job that got no Mac within 15 minutes. Then both are asked for again.
for _ in 1 2 3 4 5 6 7 8; do
  try="$(about .attempt)"
  until gh run download "$run" --pattern "link-*-$try" --dir "$folder/$try" 2>/dev/null && [[ $(ls "$folder/$try" | wc -l) -eq 2 ]]; do
    [[ "$(about '[.jobs[] | select(.status == "completed")] | length')" == 0 ]] || break
    rm -rf "${folder:?}/$try"
    sleep 15
  done
  [[ -d "$folder/$try" && $(ls "$folder/$try" | wc -l) -eq 2 ]] && break
  say "try $try: $(about '[.jobs[] | "\(.name) \(.conclusion // .status), \(.steps | length) steps"] | join("; ")')"
  [[ "$(about '[.jobs[] | select(.conclusion == "failure" and (.steps | length) > 0)] | length')" == 0 ]] || exit 1
  gh run cancel "$run" 2>/dev/null || true
  until [[ "$(about .status)" == completed ]]; do sleep 10; done
  gh run rerun "$run"
  sleep 20
done
mkdir "$folder/links"
cp "$folder/$try"/*/* "$folder/links"
say "both Macs are there"

ended=0
(cd "$folder/tree/desktop" && POSTLAB_LINKS="$folder/links" cargo test -q -p postlab-core --test scripts_real with_two_cloud_macs -- --ignored --nocapture) || ended=$?
gh run cancel "$run"
until [[ "$(about .status)" == completed ]]; do sleep 5; done
gh run download "$run" --pattern "seen-*-$try" --dir "$folder/seen"
cat "$folder"/seen/*/story.txt
say "what they saw: $folder/seen"
exit $ended
