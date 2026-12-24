#!/bin/sh
# Fake postlab.recipes.close: records its arguments, prints {"session_id", "deleted"}.
# FAKE_CLOSE_GONE=1 says "deleted": false (the host had already forgotten it).
# FAKE_CLOSE_FAIL=1 prints an error and exits 1.
echo "$@" > "$FAKE_ARGS_FILE.close"
for a in "$@"; do [ "$prev" = "--session" ] && sid="$a"; prev="$a"; done
if [ "$FAKE_CLOSE_FAIL" = "1" ]; then
  echo '{"error":{"code":"unavailable","message":"cannot reach host"}}'; exit 1
fi
if [ "$FAKE_CLOSE_GONE" = "1" ]; then echo "{\"session_id\":\"$sid\",\"deleted\":false}"; exit 0; fi
echo "{\"session_id\":\"$sid\",\"deleted\":true}"
