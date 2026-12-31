#!/bin/bash
# A person who lends their Mac, on a cloud Mac, for .github/workflows/macs.yml. They only do what people can do: read
# the window, press its buttons, and pull the plug. Whoever asks is on your own Mac (ask.sh).
#
#   people.sh open APP     install PostLab, open it, wait until it's set up, and call yourself $WHO
#   people.sh invite FILE  copy invite links into a file, one per line: each part of the test uses one
#   people.sh lend         lend this Mac until the workflow is cancelled. The Mac that a run of $MOVES starts on crashes in
#                          the middle, comes back, and later leaves. From the crash on it's a run of $MOVED: the Mac that
#                          has it then does the first steps again, and mustn't take it for the beginning
#   people.sh show         a picture, the window's words, what uses the memory, and the logs
set -euo pipefail
cd "$(dirname "$0")"

TEMP="${RUNNER_TEMP:-/tmp}"
BIN="$TEMP/postlab-cloud"
SEEN="$TEMP/seen" # what the workflow keeps
APP=/Applications/PostLab.app
MOVES="Asker moving" MOVED="Asker moved" CRASH_AT=16 LEAVE_AT=28 AWAY_S=900
LINKS=12 # all parts, and all again
export POSTLAB_BUNDLE_ID=com.srujan.postlab.check
mkdir -p "$BIN" "$SEEN"

say() { printf '%s  %s\n' "$(date +%H:%M:%S)" "$*" | tee -a "$SEEN/story.txt"; }
fail() { printf '::error::%s\n' "$*" >&2; say "FAILED: $*"; exit 1; }
ui() {
  [[ -x "$BIN/ui" ]] || swiftc -O -o "$BIN/ui" ui.swift
  "$BIN/ui" "$@"
}
# Cloud Macs may have no direct way to each other. For a few megabytes, and only here, a relay does.
launch() { open --env POSTLAB_THROUGH_RELAY=1 -a "$APP"; }
now() { python3 -c 'import time; print(time.time())'; }
since() { python3 -c "import time; print(f'{time.time() - $1:.1f} s')"; }

# A dialog that's closing still covers the pages for a moment.
page() {
  for _ in $(seq 20); do ui page "$1" 2>/dev/null && return; sleep 0.5; done
  ui page "$1"
}

case "${1:-}" in
  open)
    ditto "$2" "$APP"
    codesign --verify --deep --strict "$APP"
    ui trusted || fail "this Mac doesn't let scripts read windows"
    start="$(now)"
    launch
    ui wait "Welcome to PostLab" 60
    ui wait "Start from a script" 900 || { ui read; fail "PostLab didn't get through its setup"; }
    say "set up in $(since "$start")"
    # Every change in the window from now on, with its time.
    nohup "$BIN/ui" watch "$SEEN/window-story.txt" >/dev/null 2>&1 &
    page Network
    ui press "Change your name"
    ui set "Your name" "$WHO"
    ui press Save
    ui wait "They see you as $WHO" 10
    # So little that the 1.7B model fits neither Mac alone, but both together. It's 2.1 GB of 7.
    page Share
    ui press Advanced
    ui slide "Memory for jobs" 30
    ui wait "Memory for jobs: 30%" 10
    ui press Basic
    ui wait "Ready for a job" 60 ;;
  invite)
    page Network
    mkdir -p "$(dirname "$2")"
    for _ in $(seq $LINKS); do
      printf '' | pbcopy
      ui press "Copy invite link"
      for _ in $(seq 20); do [[ "$(pbpaste)" == *"#1."* ]] && break; sleep 0.5; done
      [[ "$(pbpaste)" == *"#1."* ]] || fail "no link was copied"
      printf '%s\n' "$(pbpaste)" >>"$2"
    done
    [[ "$(sort -u "$2" | wc -l)" -eq $LINKS ]] || fail "the links aren't all different"
    say "copied $LINKS links" ;;
  lend)
    page Share
    did=nothing mine=no left_at=0
    while true; do
      sleep 1
      if [[ $did == left ]]; then
        ((SECONDS - left_at > AWAY_S)) || continue
        launch # in case that part is tried again
        ui wait "Share" 60
        page Share
        say "back again"
        did=nothing mine=no
      fi
      step="$(ui value "Steps done" 2>/dev/null || echo none)"
      whose="$(ui value Whose 2>/dev/null || true)"
      if ! [[ "$step" =~ ^[0-9]+$ && ("$whose" == "$MOVES" || ("$whose" == "$MOVED" && $did == crashed)) ]]; then
        [[ $did == crashed ]] || mine=no
      elif ((step > 0 && step < CRASH_AT)); then
        mine=yes
      elif [[ $did == nothing && $mine == yes ]] && ((step >= CRASH_AT)); then
        pkill -9 -x PostLab
        say "crashed after step $step"
        did=crashed
        sleep 45
        launch
        ui wait "Share" 60
        page Share
        say "PostLab is open again"
      elif [[ $did == crashed ]] && ((step >= LEAVE_AT)); then
        pkill -9 -x PostLab
        say "left after step $step"
        did=left left_at=$SECONDS
      fi
    done ;;
  show)
    screencapture -x "$SEEN/screen.png" || true
    ui read >"$SEEN/window.txt" || true
    top -l 1 -o mem -n 25 -stats pid,command,mem >"$SEEN/memory.txt" || true
    cp -R ~/Library/Logs/PostLab "$SEEN/logs" 2>/dev/null || true
    cp -R ~/Library/Logs/DiagnosticReports "$SEEN/crashes" 2>/dev/null || true
    cat "$SEEN/window.txt" "$SEEN/story.txt" ;;
  *) sed -n '2,10s/^# \{0,1\}//p' "$(basename "$0")"; exit 2 ;;
esac
