#!/bin/sh
# Fake engine: announces a port like `python -m postlab.engine`, then waits to be stopped.
# FAKE_ENGINE_FAIL=1 exits before becoming ready.
if [ "$FAKE_ENGINE_FAIL" = "1" ]; then echo "ModuleNotFoundError: No module named 'mlx'" >&2; exit 1; fi
echo "$@" > "$FAKE_ARGS_FILE.engine"
while [ $# -gt 0 ]; do [ "$1" = "--key-file" ] && cat "$2" > "$FAKE_ARGS_FILE.engine-key"; shift; done
echo '{"event":"request","method":"GET","route":"/v1/health","status":200,"ms":1.0}'
echo '{"event":"engine_ready","port":4321,"version":"0.1.0","pid":1}'
trap 'exit 0' TERM
while true; do sleep 0.1; done
