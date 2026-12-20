#!/bin/sh
# Fake sl_basic: records its arguments, then prints progress events.
# FAKE_RECIPE_FAIL=1 ends with an error event and exit 1.
echo "$@" > "$FAKE_ARGS_FILE"
for a in "$@"; do [ "$prev" = "--key-file" ] && cat "$a" > "$FAKE_ARGS_FILE.recipe-key"; prev="$a"; done
echo '{"event":"started","job_id":"j_1","steps":3,"examples":118}'
echo 'this line is not json and must not break the run'
echo '{"event":"step","step":1,"loss":3.0,"tokens":200,"lr":0.0001,"elapsed_s":0.5}'
echo '{"event":"step","step":2,"loss":2.0,"tokens":200,"lr":0.0001,"elapsed_s":1.0}'
if [ "$FAKE_RECIPE_FAIL" = "1" ]; then
  echo '{"event":"error","code":"insufficient_memory","message":"not enough memory"}'
  exit 1
fi
echo '{"event":"step","step":3,"loss":1.0,"tokens":200,"lr":0.0001,"elapsed_s":1.5}'
echo '{"event":"done","first_loss":3.0,"final_loss":1.0}'
