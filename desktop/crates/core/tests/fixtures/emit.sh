#!/bin/sh
# Test child: prints numbered lines, writes to stderr, then exits with $1 (default 0).
# With IGNORE_TERM=1 it ignores SIGTERM so the runner has to escalate to SIGKILL.
[ "$IGNORE_TERM" = "1" ] && trap '' TERM
for i in 1 2 3; do
  echo "{\"n\":$i}"
  sleep "${STEP_DELAY:-0.05}"
done
echo "something went wrong" >&2
exit "${1:-0}"
