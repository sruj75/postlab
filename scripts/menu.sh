#!/bin/sh
# Drive PostLab's menu bar menu from a script (manual tests, docs/manual-test.md).
#   scripts/menu.sh list            print the menu's items
#   scripts/menu.sh click "<item>"  press one item
# Needs Accessibility access for the terminal. "list" closes the menu with AXCancel: Escape
# and a second click leave it open, and an open menu holds back Apple Events (so a scripted
# `quit app "PostLab"` times out until the menu closes).
set -eu
case "${1:-}" in
list)
  osascript -e 'tell application "System Events" to tell process "PostLab"
    set mb to menu bar item 1 of menu bar 2
    click mb
    delay 1
    set names to name of every menu item of menu 1 of mb
    perform action "AXCancel" of menu 1 of mb
    return names
  end tell'
  ;;
click)
  osascript - "$2" <<'EOF'
on run argv
  tell application "System Events" to tell process "PostLab"
    set mb to menu bar item 1 of menu bar 2
    click mb
    delay 1
    click menu item (item 1 of argv) of menu 1 of mb
  end tell
end run
EOF
  ;;
*)
  echo "usage: scripts/menu.sh list | click \"<item>\"" >&2
  exit 2
  ;;
esac
