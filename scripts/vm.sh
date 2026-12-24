#!/usr/bin/env bash
# A clean Mac in a virtual machine, to install and test PostLab on without a second Mac.
# The image and the machines live on the T9, not on the internal disk.
#
#   scripts/vm.sh get              # download the clean macOS 15 image (23.7 GB), again if it's cut off
#   scripts/vm.sh new              # throw the test machine away, make a clean one, and start it
#   scripts/vm.sh start | stop     # the same machine again
#   scripts/vm.sh install [app]    # copy a PostLab.app into its Applications (default: build/PostLab.app)
#   scripts/vm.sh open [args]      # open PostLab there; 127.0.0.1:8787 there is this Mac's local list
#   scripts/vm.sh ssh [command]    # a shell there
#   scripts/vm.sh logs [folder]    # bring its logs and crash reports here
set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
ROOT="${POSTLAB_VM_ROOT:-/Volumes/T9/VMs}"
export TART_HOME="$ROOT/tart"
IMAGE_REPO=cirruslabs/macos-sequoia-vanilla # on ghcr.io
CLEAN=postlab-clean-15
NAME=postlab-test
KEY="$ROOT/ssh/id_ed25519"
LIST_PORT=8787

fail() { printf 'vm: %s\n' "$*" >&2; exit 1; }
[[ -d "$(dirname "$ROOT")" ]] || fail "$(dirname "$ROOT") isn't there: is the T9 plugged in?"
mkdir -p "$TART_HOME" "$ROOT/ssh" "$ROOT/logs"

exists() { [[ -d "$TART_HOME/vms/$1" ]]; }
is_running() { pgrep -f "tart run .*$NAME" >/dev/null; }
OPTIONS=(-o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR -o ConnectTimeout=5 -o ServerAliveInterval=5)
address() { tart ip "$NAME" 2>/dev/null || fail "$NAME has no address yet: is it running?"; }
remote() { ssh "${OPTIONS[@]}" -i "$KEY" "admin@$(address)" "$@"; }

start() {
  exists "$NAME" || fail "no $NAME: run scripts/vm.sh new"
  if ! is_running; then
    nohup tart run --no-graphics "$NAME" >"$ROOT/logs/run.log" 2>&1 &
    disown
  fi
  local ip="" i
  for i in $(seq 60); do
    ip="$(tart ip "$NAME" 2>/dev/null || true)"
    [[ -n "$ip" ]] && nc -z -G 2 "$ip" 22 2>/dev/null && break
    [[ $i == 60 ]] && fail "it didn't start in 2 minutes (see $ROOT/logs/run.log)"
    sleep 2
  done
  [[ -f "$KEY" ]] || ssh-keygen -q -t ed25519 -N "" -f "$KEY"
  # The image's own login is admin / admin. After this, the key is enough.
  if ! ssh "${OPTIONS[@]}" -o BatchMode=yes -i "$KEY" "admin@$ip" true 2>/dev/null; then
    printf '#!/bin/sh\necho admin\n' >"$ROOT/ssh/askpass" && chmod 700 "$ROOT/ssh/askpass"
    SSH_ASKPASS="$ROOT/ssh/askpass" SSH_ASKPASS_REQUIRE=force ssh "${OPTIONS[@]}" \
      -o PubkeyAuthentication=no "admin@$ip" \
      "mkdir -p .ssh && chmod 700 .ssh && cat >> .ssh/authorized_keys" <"$KEY.pub"
  fi
  echo "$NAME runs at $ip"
}

stop() { if is_running; then tart stop "$NAME"; fi; }

case "${1:-}" in
  get)
    exists "$CLEAN" && { echo "already here: $CLEAN"; exit 0; }
    PIECES="$ROOT/image" # 24 GB, in pieces, so a cut-off download carries on
    python3 -I "$REPO/scripts/vm-image.py" "$IMAGE_REPO" latest "$PIECES" "$CLEAN" || fail "couldn't get the image"
    rm -rf "$PIECES"
    echo "done: $CLEAN" ;;
  new)
    exists "$CLEAN" || fail "the clean image isn't here yet: scripts/vm.sh get"
    stop
    if exists "$NAME"; then tart delete "$NAME"; fi
    tart clone "$CLEAN" "$NAME"
    tart set "$NAME" --cpu 4 --memory 4096 # the least macOS takes
    start ;;
  start) start ;;
  stop) stop ;;
  install)
    APP="${2:-$REPO/build/PostLab.app}"
    [[ -d "$APP" ]] || fail "no app at $APP: run scripts/build-app.sh"
    remote "pkill -x PostLab; sleep 1; rm -rf /Applications/PostLab.app" || true
    tar -C "$(dirname "$APP")" -cf - "$(basename "$APP")" | remote "tar -C /Applications -xf -"
    remote "codesign --verify --deep --strict /Applications/PostLab.app && sw_vers -productVersion" ;;
  open)
    shift
    # PostLab there reaches the list on this Mac through this connection.
    pgrep -f "ssh .*-R $LIST_PORT:127.0.0.1:$LIST_PORT" >/dev/null ||
      ssh "${OPTIONS[@]}" -i "$KEY" -f -N -R "$LIST_PORT:127.0.0.1:$LIST_PORT" "admin@$(address)"
    remote "open -a /Applications/PostLab.app ${*:+--args $*}" ;;
  ssh) shift; remote "$@" ;;
  logs)
    OUT="${2:-$ROOT/logs/$(date +%Y%m%d-%H%M%S)}"
    mkdir -p "$OUT"
    remote "cd ~/Library && tar -cf - Logs/PostLab Logs/DiagnosticReports 2>/dev/null; true" | tar -C "$OUT" -xf - ||
      fail "there are no logs yet"
    remote "sw_vers; sysctl -n machdep.cpu.brand_string hw.memsize; df -h /; ifconfig -a" >"$OUT/device.txt"
    echo "$OUT" ;;
  *) sed -n '2,12s/^# \{0,1\}//p' "$0"; exit 2 ;;
esac
