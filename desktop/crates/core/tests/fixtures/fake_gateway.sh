#!/bin/sh
# Fake postlab.gateway: records every command, says it's ready once it has a key, and prints what's
# in FAKE_GATEWAY_SAY (a file) as soon as that exists: the events of a script's run. The run's folder
# is made as the real one makes it, in the folder after --jobs. "crash" there kills it.
# FAKE_GATEWAY_TAKEN=1 finds its port taken. FAKE_GATEWAY_FAIL=1 exits 1 at once.
echo "x" >> "$FAKE_ARGS_FILE.gateway-starts"
echo "$@" > "$FAKE_ARGS_FILE.gateway-args"
if [ "$FAKE_GATEWAY_TAKEN" = "1" ]; then echo "Port 8791 is already in use by another app. Quit that app, then try again." >&2; exit 1; fi
if [ "$FAKE_GATEWAY_FAIL" = "1" ]; then echo "No module named 'google'" >&2; exit 1; fi
(while kill -0 $$ 2>/dev/null; do  # not longer than the script, however it ended
  if [ -f "$FAKE_ARGS_FILE.gateway-say" ]; then
    mv "$FAKE_ARGS_FILE.gateway-say" "$FAKE_ARGS_FILE.gateway-said"
    if grep -q "^crash" "$FAKE_ARGS_FILE.gateway-said"; then kill -9 $$; exit; fi
    cat "$FAKE_ARGS_FILE.gateway-said"
  fi
  sleep 0.02
done) &
speaker=$!
trap 'kill $speaker; exit 0' TERM
while IFS= read -r line; do
  echo "$line" >> "$FAKE_ARGS_FILE.gateway"
  case "$line" in *'"cmd":"key"'*) echo '{"event":"ready","port":8791}' ;; esac
done
kill $speaker
