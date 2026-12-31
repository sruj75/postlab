#!/bin/sh
# Fake postlab.app.selftest: records its arguments, then prints progress events like the real one.
# FAKE_RECIPE_FAIL=1 ends with an error event and exit 1.
# FAKE_LINGER=<s> keeps running after `done`, like Python shutting down.
# FAKE_NO_ADAPTER=1 reports an adapter folder but writes no files into it.
# FAKE_HANG=1 stops after step 2 and waits (to be cancelled). On SIGTERM it takes
#   FAKE_CANCEL_DELAY seconds (closing the host session), says `cancelled` and exits 143,
#   like the real recipe; with FAKE_IGNORE_TERM=1 it ignores SIGTERM (only SIGKILL stops it).
# FAKE_REFUSE="<port>:<code> …" ends with that error before the first step, on those hosts.
# FAKE_SESSION=1 says which host session it used, for Try it and Finish.
# With --validate-only: prints `validated`, or with FAKE_VALIDATE_FAIL=1 an invalid_dataset error.
# Like the real recipe, events also go to <out>/progress.jsonl.
echo "$@" > "$FAKE_ARGS_FILE"
for a in "$@"; do
  [ "$prev" = "--key-file" ] && cat "$a" > "$FAKE_ARGS_FILE.recipe-key"
  [ "$prev" = "--out" ] && out="$a"
  [ "$prev" = "--host" ] && port="${a##*:}"
  [ "$a" = "--validate-only" ] && validate=1
  prev="$a"
done
if [ "$validate" = "1" ]; then
  if [ "$FAKE_VALIDATE_FAIL" = "1" ]; then
    echo '{"event":"error","code":"invalid_dataset","message":"line 3: not valid JSON"}'; exit 1
  fi
  echo '{"event":"validated","examples":120,"tokens":31045,"truncated":2}'; exit 0
fi
[ -n "$out" ] && mkdir -p "$out"
emit() { echo "$1"; [ -n "$out" ] && echo "$1" >> "$out/progress.jsonl"; }
emit '{"event":"started","job_id":"j_1","steps":3,"examples":118,"host":{"chip":"Apple M2","memory_gb":8.0}}'
for refusal in $FAKE_REFUSE; do
  if [ "${refusal%%:*}" = "$port" ]; then
    echo "$port" >> "$FAKE_ARGS_FILE.refused"
    emit '{"event":"error","code":"'"${refusal#*:}"'","message":"no"}'; sleep "${FAKE_REFUSE_LINGER:-0}"; exit 1
  fi
done
[ "$FAKE_SESSION" = "1" ] && emit '{"event":"session","session_id":"s_abc123"}'
echo 'this line is not json and must not break the run'
emit '{"event":"step","step":1,"loss":3.0,"tokens":200,"lr":0.0001,"elapsed_s":0.5}'
emit '{"event":"step","step":2,"loss":2.0,"tokens":200,"lr":0.0001,"elapsed_s":1.0}'
if [ "$FAKE_HANG" = "1" ]; then
  if [ "$FAKE_IGNORE_TERM" = "1" ]; then trap '' TERM; else
    trap 'sleep "${FAKE_CANCEL_DELAY:-0}"; emit "{\"event\":\"cancelled\",\"step\":2}"; exit 143' TERM
  fi
  while true; do sleep 0.1; done
fi
if [ "$FAKE_RECIPE_FAIL" = "1" ]; then
  emit '{"event":"error","code":"insufficient_memory","message":"not enough memory"}'
  exit 1
fi
emit '{"event":"step","step":3,"loss":1.0,"tokens":200,"lr":0.0001,"elapsed_s":1.5}'
mkdir -p "$out/adapter"
if [ "$FAKE_NO_ADAPTER" != "1" ]; then
  echo '{}' > "$out/adapter/adapter_config.json"
  echo 'x' > "$out/adapter/adapter_model.safetensors"
fi
emit "{\"event\":\"adapter\",\"dir\":\"$out/adapter\"}"
for q in 1 2 3 4 5; do
  emit "{\"event\":\"compare\",\"prompt\":\"Question $q?\",\"base\":\"A plain answer.\",\"finetuned\":\"Arr, a pirate answer, matey!\"}"
done
session=""
[ "$FAKE_SESSION" = "1" ] && session=',"session_id":"s_abc123","sampler_path":"postlab://s_abc123/sampler_weights/final"'
emit '{"event":"done","first_loss":3.0,"final_loss":1.0'"$session"'}'
sleep "${FAKE_LINGER:-0}"
