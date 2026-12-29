#!/bin/sh
# Fake postlab.link: records every command, answers `open` with the port asked for (or the next
# one from 45001), then says the path is direct. Everybody in `peers` is there, except the Macs
# whose ID starts with ffffffff. Ends when stdin closes.
# FAKE_LINK_DROP=1 says a second later that the connection is gone.
# FAKE_LINK_FAIL=1 exits 1 at once. FAKE_LINK_TAKEN=<port> answers link_error for that port.
if [ "$FAKE_LINK_FAIL" = "1" ]; then echo "x" >> "$FAKE_ARGS_FILE.link-starts"; echo "No module named 'iroh'" >&2; exit 1; fi
echo "x" >> "$FAKE_ARGS_FILE.link-starts"
echo "$@" > "$FAKE_ARGS_FILE.link-args"
if [ "$1" = "--identity-file" ]; then cat "$2" >> "$FAKE_ARGS_FILE.link-identity"; echo >> "$FAKE_ARGS_FILE.link-identity"; fi
next=45001
echo '{"event":"listening","id":"'"$(printf '%064d' 0)"'"}'
while IFS= read -r line; do
  echo "$line" >> "$FAKE_ARGS_FILE.link"
  id=$(echo "$line" | sed -n 's/.*"id":"\([0-9a-f]*\)".*/\1/p')
  port=$(echo "$line" | sed -n 's/.*"port":\([0-9]*\).*/\1/p')
  case "$line" in
    *'"open"'*)
      if [ "$port" != "0" ] && [ "$port" = "$FAKE_LINK_TAKEN" ]; then
        echo '{"event":"link_error","id":"'"$id"'","message":"port '"$port"': Address already in use"}'; next=46001; continue
      fi
      if [ "$port" = "0" ]; then port=$next; next=$((next + 1)); fi
      echo '{"event":"link_open","id":"'"$id"'","port":'"$port"'}'
      echo '{"event":"path","id":"'"$id"'","kind":"direct","rtt_ms":3}'
      if [ "$FAKE_LINK_DROP" = "1" ]; then (sleep 1; echo '{"event":"path","id":"'"$id"'","kind":"none","rtt_ms":null}') & fi ;;
    *'"peers"'*)
      for id in $(echo "$line" | grep -o '[0-9a-f]\{64\}' | grep -v '^ffffffff'); do
        echo '{"event":"peer","id":"'"$id"'","there":true,"kind":"relay","rtt_ms":40}'
      done ;;
    *) echo '{"event":"link_closed","id":"'"$id"'"}' ;;
  esac
done
