#!/bin/bash
# Your Mac and two others: yours asks, theirs lend (docs/cloud-macs.md). First with all three on this Mac, then with two
# of GitHub's. Push for those: that starts them.
#
#   scripts/cloud/ask.sh here [PART...]    all three here, with tiny models. In a few minutes
#   scripts/cloud/ask.sh [RUN] [PART...]   two of GitHub's: the newest run of macs.yml, or this one
#
# PART: connect, short_run, answers, shares, split, moves. All of them, unless you name some. Each is on its own, so one
# that fails doesn't stop the others. If one fails, GitHub's Macs stay (2½ hours at most), to try it again: give the
# same RUN and that PART. MINE=1 asks with the PostLab in this folder then, and not with the one that was pushed.
#
# It's a PostLab without a window and with a name and key of its own, so the installed one and your screen are left
# alone. Quit the installed one first, though: scripts find only one PostLab on a Mac.
set -euo pipefail
cd "$(dirname "$0")/../.."

say() { printf '%s  %s\n' "$(date +%H:%M:%S)" "$*"; }
here=no run=
if [[ "${1:-}" == here ]]; then
  here=yes
  shift
elif [[ "${1:-}" =~ ^[0-9]+$ ]]; then
  run="$1"
  shift
fi
parts=("$@")
[[ $# -gt 0 ]] || parts=(connect short_run answers shares split moves)
nc -z 127.0.0.1 8791 2>/dev/null && { say "PostLab is open. Quit it first."; exit 1; }

# Each in a process of its own. Says which passed.
try_parts() { # the desktop folder, and where the logs go
  local part passed=() failed=()
  for part in "${parts[@]}"; do
    say "$part"
    if (cd "$1" && cargo test -q -p postlab-core --test scripts_real "three_macs_$part" -- --exact --ignored --nocapture) >"$2/$part.log" 2>&1 &&
      grep -q "1 passed" "$2/$part.log"; then
      passed+=("$part")
    else
      failed+=("$part")
      tail -n 60 "$2/$part.log"
    fi
    grep -E '^ +[0-9.]+ s  ' "$2/$part.log" | cut -c1-200 || true
  done
  say "passed: ${passed[*]:-none}. Failed: ${failed[*]:-none}. Logs: $2"
  [[ ${#failed[@]} -eq 0 ]]
}

if [[ $here == yes ]]; then
  # Each has an empty home. Without this its app would say that the models have to be downloaded first.
  export HF_HOME="${HF_HOME:-$HOME/.cache/huggingface}"
  try_parts desktop "$(mktemp -d)"
  exit
fi

run="${run:-$(gh run list --workflow macs.yml --branch sruj75/cloud-macs --limit 1 --json databaseId --jq '.[0].databaseId')}"
folder="${TMPDIR:-/tmp}/postlab-cloud-$run"
mkdir -p "$folder"
about() { gh run view "$run" --json status,attempt,jobs --jq "$1"; }

# The same PostLab as theirs, whatever you change here meanwhile. Built before there are Macs that wait for it.
desktop="$PWD/desktop"
if [[ -z "${MINE:-}" ]]; then
  if [[ ! -d "$folder/tree" ]]; then
    mkdir "$folder/tree"
    git archive "$(gh run view "$run" --json headSha --jq .headSha)" desktop python scripts docs examples spec | tar -x -C "$folder/tree"
  fi
  UV_PROJECT_ENVIRONMENT="$folder/tree/python/.venv" uv sync -q --frozen --all-extras --project "$folder/tree/python"
  unset POSTLAB_TEST_PYTHON
  desktop="$folder/tree/desktop"
fi
(cd "$desktop" && cargo test -q -p postlab-core --test scripts_real --no-run)

# GitHub drops a job that got no Mac within 15 minutes. Then both are asked for again.
for _ in 1 2 3 4 5 6 7 8; do
  try="$(about .attempt)"
  [[ ! -d "$folder/links-$try" ]] || break # those that are left from before
  until gh run download "$run" --pattern "link-*-$try" --dir "$folder/$try" 2>/dev/null && [[ $(ls "$folder/$try" | wc -l) -eq 2 ]]; do
    [[ "$(about '[.jobs[] | select(.status == "completed")] | length')" == 0 ]] || break
    rm -rf "${folder:?}/$try"
    sleep 15
  done
  if [[ -d "$folder/$try" && $(ls "$folder/$try" | wc -l) -eq 2 ]]; then
    mkdir "$folder/links-$try"
    cp "$folder/$try"/*/* "$folder/links-$try"
    break
  fi
  say "try $try: $(about '[.jobs[] | "\(.name) \(.conclusion // .status), \(.steps | length) steps"] | join("; ")')"
  [[ "$(about '[.jobs[] | select(.conclusion == "failure" and (.steps | length) > 0)] | length')" == 0 ]] || exit 1
  gh run cancel "$run" 2>/dev/null || true
  until [[ "$(about .status)" == completed ]]; do sleep 10; done
  gh run rerun "$run"
  sleep 20
done
[[ -d "$folder/links-$try" ]] || { say "GitHub had no two Macs."; exit 1; }
say "both Macs are there"

if ! POSTLAB_LINKS="$folder/links-$try" try_parts "$desktop" "$folder"; then
  say "The Macs stay. A part again: scripts/cloud/ask.sh $run PART. Or let them go: gh run cancel $run"
  exit 1
fi
gh run cancel "$run"
until [[ "$(about .status)" == completed ]]; do sleep 5; done
gh run download "$run" --pattern "seen-*-$try" --dir "$folder/seen"
cat "$folder"/seen/*/story.txt
say "what they saw: $folder/seen"
