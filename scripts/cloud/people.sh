#!/bin/bash
# Two people with PostLab on two cloud Macs, for .github/workflows/macs.yml. They only do what people can do:
# read the window, press its buttons, open a link, use the terminal.
#
#   people.sh open APP             install PostLab, open it, and wait until it's set up
#   people.sh invite FILE          press Copy invite link, and write the link down
#   people.sh connect FILE         open somebody's link and press Connect
#   people.sh refused FILE         the same with a link that somebody else has used
#   people.sh connected SECONDS    until somebody's Mac can take runs
#   people.sh train STEPS          install PostLab for Python and train the Chat recipe
#   people.sh offline SECONDS      until the other Mac is Offline
#   people.sh get NAME FOLDER SECONDS   what another Mac of this workflow run has uploaded
#   people.sh show                 a picture, the window's words, and the logs
set -euo pipefail
cd "$(dirname "$0")"

BIN="${RUNNER_TEMP:-/tmp}/postlab-cloud"
SEEN="${RUNNER_TEMP:-/tmp}/seen" # what the workflow keeps
APP=/Applications/PostLab.app
export POSTLAB_BUNDLE_ID=com.srujan.postlab.check
mkdir -p "$BIN"

fail() { printf '::error::%s\n' "$*" >&2; exit 1; }
say() { printf '%s  %s\n' "$(date +%H:%M:%S)" "$*"; }
ui() {
  [[ -x "$BIN/ui" ]] || swiftc -O -o "$BIN/ui" ui.swift
  "$BIN/ui" "$@"
}
now() { python3 -c 'import time; print(time.time())'; }
since() { python3 -c "import time; print(f'{time.time() - $1:.1f} s')"; }

# What the page behind the link does. A check build has a scheme of its own.
press_link() {
  open "postlab-check://connect#$(sed 's/^[^#]*#//' "$1")"
  ui wait "Connect with" 20
  ui press Connect
  ui page Network
}

case "${1:-}" in
  open)
    ditto "$2" "$APP"
    codesign --verify --deep --strict "$APP"
    ui trusted || fail "this Mac doesn't let scripts read windows"
    start="$(now)"
    open -a "$APP"
    ui wait "Welcome to PostLab" 60
    ui wait "Use a recipe" 900 || { ui read; fail "PostLab didn't get through its setup"; }
    say "set up in $(since "$start")" ;;
  invite)
    ui page Network
    ui wait "Invite someone" 20
    printf '' | pbcopy
    ui press "Copy invite link"
    for _ in $(seq 20); do [[ "$(pbpaste)" == *"#1."* ]] && break; sleep 0.5; done
    [[ "$(pbpaste)" == *"#1."* ]] || fail "no link was copied"
    pbpaste >"$2"
    say "a link was made" ;;
  connect)
    start="$(now)"
    press_link "$2"
    ui wait "1 connection" 60
    say "connected in $(since "$start")" ;;
  refused)
    start="$(now)"
    press_link "$2"
    ui wait "was already used" 60
    if ui wait "1 connection" 5; then fail "a used link connected somebody"; fi
    say "refused in $(since "$start")" ;;
  connected)
    ui page Network
    ui wait "1 idle Mac" "$2" || { ui read; fail "nobody's Mac can take a run"; }
    ui read ;;
  train)
    WORK="$BIN/work"
    mkdir -p "$WORK"
    cd "$WORK"
    [[ -d .venv ]] || uv venv --quiet --python 3.12
    wheel=("$APP"/Contents/Resources/python/postlab-*.whl)
    uv pip install --quiet "${wheel[0]}[training]"
    cat >data.py <<'PY'
import json, pathlib, postlab
rows = (pathlib.Path(postlab.__file__).parent / "recipes/data/pirate_toy.jsonl").read_text().splitlines()
chats = [json.loads(row)["messages"] for row in rows if row.count('"role"') == 2]
with open("my-chats.jsonl", "w") as file:
    for ask, answer in chats:
        file.write(json.dumps({"prompt": ask["content"], "completion": answer["content"]}) + "\n")
PY
    cat >train.py <<PY
from postlab import TrainConfig, recipes

run = TrainConfig(
    model="Qwen/Qwen3-0.6B", dataset="my-chats.jsonl", recipe=recipes.Chat(num_rollout=$2)
).launch()
open("launched", "w").close()
run.wait(timeout=1500)
PY
    .venv/bin/python data.py
    ui page Start
    start="$(now)"
    .venv/bin/python train.py &
    training=$!
    until [[ -f launched ]]; do kill -0 "$training" || fail "launch() failed"; sleep 0.05; done
    launched="$(now)"
    ui wait "Chat · " 60
    say "in the window $(since "$start") after python was started, $(since "$launched") after launch() was back"
    # What it looks like while it trains.
    ui wait "Training" 600
    for _ in $(seq 300); do [[ "$(ui read 2>/dev/null || true)" =~ Step\ [2-9]\ of ]] && break; sleep 1; done
    mkdir -p "$SEEN"
    screencapture -x "$SEEN/training.png" || true
    ui read >"$SEEN/training.txt"
    cat "$SEEN/training.txt"
    wait "$training"
    say "$2 steps, everything included, in $(since "$start")" ;;
  offline)
    ui page Network
    start="$(now)"
    ui wait Offline "$2"
    say "Offline after $(since "$start")" ;;
  get)
    end=$((SECONDS + $4))
    until gh run download "$GITHUB_RUN_ID" --repo "$GITHUB_REPOSITORY" --name "$2" --dir "$3" 2>/dev/null; do
      ((SECONDS < end)) || fail "\"$2\" didn't come in $4 s"
      sleep 5
    done
    say "got $2" ;;
  show)
    mkdir -p "$SEEN"
    screencapture -x "$SEEN/screen.png" || true
    ui read >"$SEEN/window.txt" || true
    cp -R ~/Library/Logs/PostLab "$SEEN/logs" 2>/dev/null || true
    cp -R ~/Library/Logs/DiagnosticReports "$SEEN/crashes" 2>/dev/null || true
    cat "$SEEN/window.txt" ;;
  *) sed -n '2,14s/^# \{0,1\}//p' "$0"; exit 2 ;;
esac
