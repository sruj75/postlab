#!/bin/bash
# Three people with PostLab on three cloud Macs, for .github/workflows/macs.yml. They only do what people can do:
# read the window, press its buttons, open a link, use the terminal, and pull the plug.
#
#   people.sh open APP          install PostLab, open it, wait until it's set up, and call yourself $WHO
#   people.sh invite NAME…      copy an invite link for each
#   people.sh connect NAME      open the link that's for NAME, and press Connect
#   people.sh refused NAME      the same with a link that NAME has used
#   people.sh idle N SECONDS    until N Macs can take runs
#   people.sh train NAME STEPS  the Chat recipe, as a run called NAME, until it's over
#   people.sh same NAME NAME    the first run went on at another Mac, and has the numbers of the second
#   people.sh lend              lend this Mac until Asker is through. The one that starts the long run crashes in
#                               the middle, comes back, and later leaves for good
#   people.sh left SECONDS      until only one Mac can take runs
#   people.sh get NAME SECONDS  what another Mac of this workflow run has uploaded
#   people.sh show              a picture, the window's words, and the logs
set -euo pipefail
cd "$(dirname "$0")"

TEMP="${RUNNER_TEMP:-/tmp}"
BIN="$TEMP/postlab-cloud"
SEEN="$TEMP/seen" # what the workflow keeps
APP=/Applications/PostLab.app
JOBS=~/"Library/Application Support/PostLab/rent/jobs"
CRASH_AT=8 LEAVE_AT=20 # only the long run gets there
export POSTLAB_BUNDLE_ID=com.srujan.postlab.check
mkdir -p "$BIN" "$SEEN"

say() { printf '%s  %s\n' "$(date +%H:%M:%S)" "$*" | tee -a "$SEEN/story.txt"; }
fail() { printf '::error::%s\n' "$*" >&2; say "FAILED: $*"; exit 1; }
ui() {
  [[ -x "$BIN/ui" ]] || swiftc -O -o "$BIN/ui" ui.swift
  "$BIN/ui" "$@"
}
now() { python3 -c 'import time; print(time.time())'; }
since() { python3 -c "import time; print(f'{time.time() - $1:.1f} s')"; }

# Has that Mac's job ended, or did it never get a Mac?
over() {
  [[ "$(gh api "repos/$GITHUB_REPOSITORY/actions/runs/$GITHUB_RUN_ID/attempts/$TRY/jobs" \
    --jq ".jobs[] | select(.name == \"$1\") | .status" 2>/dev/null)" == completed ]]
}
# until SECONDS WHOSE COMMAND…: tries the command every 5 seconds, as long as those Macs are there.
until_true() {
  local end=$((SECONDS + $1)) whose="$2" who
  shift 2
  until "$@" >/dev/null 2>&1; do
    ((SECONDS < end)) || return 1
    for who in $whose; do if over "$who"; then say "$who's Mac is gone"; return 1; fi; done
    sleep 5
  done
}
# A dialog that's closing still covers the pages for a moment.
page() {
  for _ in $(seq 20); do ui page "$1" 2>/dev/null && return; sleep 0.5; done
  ui page "$1"
}
download() { gh run download "$GITHUB_RUN_ID" --repo "$GITHUB_REPOSITORY" --name "$1-$TRY" --dir "$TEMP/$1"; }
# What the page behind the link does. A check build has a scheme of its own.
press_link() {
  open "postlab-check://connect#$(sed 's/^[^#]*#//' "$TEMP/links/$1")"
  ui wait "Connect with" 20
  ui press Connect
  page Network
}
idle_macs() { ui wait "$1 idle Mac" 1; }
# job.json of the run with this name: which Mac it started on.
mac_of() {
  python3 - "$JOBS" "$1" <<'PY'
import json, pathlib, sys
for file in pathlib.Path(sys.argv[1]).glob("*/job.json"):
    about = json.loads(file.read_text())
    if about.get("name") == sys.argv[2]:
        print(about.get("host_name", ""))
PY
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
    say "set up in $(since "$start")"
    # Every change in the window from now on, with its time.
    nohup "$BIN/ui" watch "$SEEN/window-story.txt" >/dev/null 2>&1 &
    page Network
    ui press "Change your name"
    ui set "Your name" "$WHO"
    ui press Save
    ui wait "They see you as $WHO" 10 ;;
  invite)
    page Network
    mkdir -p "$TEMP/links"
    for name in "${@:2}"; do
      printf '' | pbcopy
      ui press "Copy invite link"
      for _ in $(seq 20); do [[ "$(pbpaste)" == *"#1."* ]] && break; sleep 0.5; done
      [[ "$(pbpaste)" == *"#1."* ]] || fail "no link was copied"
      pbpaste >"$TEMP/links/$name"
      sleep 3 # the button says Copied for a moment
    done
    cmp -s "$TEMP/links/$2" "$TEMP/links/$3" && fail "two invites, one link"
    say "a link each for ${*:2}" ;;
  connect)
    start="$(now)"
    press_link "$2"
    ui wait "1 connection" 60 || { ui read; fail "not connected"; }
    say "connected in $(since "$start")" ;;
  refused)
    press_link "$2"
    ui wait "was already used" 60 || { ui read; fail "nobody said that this link was used"; }
    ui wait "1 connection" 5 && fail "a used link connected somebody"
    say "a used link connects nobody" ;;
  idle)
    page Network
    until_true "$3" "First Second" idle_macs "$2" || { ui read; fail "$2 Macs never were there at once"; }
    ui read | tee "$SEEN/network.txt"
    ui press Advanced
    sleep 2
    ui read >"$SEEN/network-advanced.txt"
    ui press Basic
    say "$2 Macs can take runs: $(grep -c "relay" "$SEEN/network.txt" || true) through a relay" ;;
  train)
    name="$2" steps="$3"
    WORK="$BIN/work"
    mkdir -p "$WORK"
    cd "$WORK"
    if [[ ! -d .venv ]]; then
      uv venv --quiet --python 3.12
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
      .venv/bin/python data.py
    fi
    cat >train.py <<PY
from postlab import TrainConfig, recipes

run = TrainConfig(
    model="Qwen/Qwen3-0.6B",
    dataset="my-chats.jsonl",
    recipe=recipes.Chat(num_rollout=$steps, global_batch_size=4, save_interval=5),
    name="$name",
).launch()
PY
    start="$(now)"
    .venv/bin/python train.py
    ui wait "$name" 10
    say "$name: in the window $(since "$start") after python was started"
    before="" mac="" end=$((SECONDS + 2400))
    while ((SECONDS < end)); do
      text="$(ui read 2>/dev/null || true)"
      had="$mac"
      mac="$(mac_of "$name")"
      [[ "$mac" == "$had" ]] || say "$name: on $mac"
      state="$(grep -m1 -xE "Waiting for (its first step|a Mac)|Moving to another Mac|Training|No connection|Cut off|Done|Failed|Stopped.*|Downloading" <<<"$text" || true)"
      step="$(grep -m1 -oE "Step [0-9]+( of [0-9]+)?" <<<"$text" || true)"
      if [[ "$state" != "$before" ]]; then
        say "$name: ${state:-?}, $step"
        screencapture -x "$SEEN/$name-${state// /-}.png" || true
        printf '%s\n' "$text" >"$SEEN/$name-${state// /-}.txt"
        before="$state"
      fi
      case "$state" in
        Done) say "$name: over in $(since "$start"), on $mac"; exit 0 ;;
        Failed | Stopped*) printf '%s\n' "$text"; fail "$name: $state" ;;
        "Cut off") printf '%s\n' "$text"; fail "$name: cut off, and nobody should have to press Continue" ;;
      esac
      sleep 1
    done
    fail "$name isn't over" ;;
  same)
    python3 - "$JOBS" "$2" "$3" <<'PY' | tee -a "$SEEN/story.txt" || fail "$2 and $3 aren't the same"
import json, pathlib, sys
runs = {}
for file in pathlib.Path(sys.argv[1]).glob("*/job.json"):
    lines = (file.parent / "progress.jsonl").read_text().splitlines()
    runs[json.loads(file.read_text()).get("name")] = [json.loads(line) for line in lines]
losses = []
for name in sys.argv[2:]:
    steps = [e for e in runs[name] if e["event"] == "step"]
    losses.append({e["step"]: e["loss"] for e in steps})
    moves = [e for e in runs[name] if e["event"] == "moved"]
    took = max((b["elapsed_s"] - a["elapsed_s"] for a, b in zip(steps, steps[1:])), default=0)
    print(f"{name}: {len(losses[-1])} steps, moved {[(m['step'], m['again']) for m in moves]}, longest pause {took:.0f} s")
    if name == sys.argv[2] and not moves:
        sys.exit("it never moved")
a, b = losses
apart = max((abs(a[s] - b[s]) / abs(b[s]) for s in b), default=0)
print(f"the furthest a loss is apart: {apart:.2e}")
sys.exit(a.keys() != b.keys() or not b or apart > 1e-6)
PY
    say "$2 has the numbers of $3" ;;
  lend)
    page Share
    did=nothing mine=no
    until over Asker; do
      if [[ $did == left ]]; then sleep 10; continue; fi
      step="$(ui value "Steps done" 2>/dev/null || echo none)"
      if ! [[ "$step" =~ ^[0-9]+$ ]]; then
        [[ $did == nothing ]] && mine=no
      elif ((step > 0 && step < CRASH_AT)); then
        mine=yes
      elif [[ $did == nothing && $mine == no ]] && ((step >= CRASH_AT)); then
        say "the long run came here at step $step"
        did=stays
      elif [[ $did == nothing ]] && ((step >= CRASH_AT)); then
        pkill -9 -x PostLab
        say "crashed after step $step"
        did=crashed
        sleep 45
        open -a "$APP"
        ui wait "Share" 60
        page Share
        say "PostLab is open again"
      elif [[ $did == crashed ]] && ((step >= LEAVE_AT)); then
        pkill -9 -x PostLab
        say "left for good after step $step"
        did=left
      fi
      sleep 1
    done
    say "Asker is through" ;;
  left)
    page Network
    until_true "$2" "" idle_macs 1 || { ui read; fail "it isn't one Mac"; }
    say "one Mac is left" ;;
  get)
    until_true "$3" "Asker First" download "$2" || fail "\"$2\" didn't come" ;;
  show)
    screencapture -x "$SEEN/screen.png" || true
    ui read >"$SEEN/window.txt" || true
    cp -R ~/Library/Logs/PostLab "$SEEN/logs" 2>/dev/null || true
    cp -R ~/Library/Logs/DiagnosticReports "$SEEN/crashes" 2>/dev/null || true
    for file in "$JOBS"/*/; do
      [[ -d "$file" ]] || continue
      mkdir -p "$SEEN/jobs/$(basename "$file")"
      cp "$file"{job.json,progress.jsonl} "$SEEN/jobs/$(basename "$file")" 2>/dev/null || true
    done
    cat "$SEEN/window.txt" "$SEEN/story.txt" ;;
  *) sed -n '2,17s/^# \{0,1\}//p' "$(basename "$0")"; exit 2 ;;
esac
