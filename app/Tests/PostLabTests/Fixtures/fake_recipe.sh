#!/bin/sh
# Fake sl_basic: records its arguments, then prints progress events like the real recipe.
# FAKE_RECIPE_FAIL=1 ends with an error event and exit 1.
# FAKE_LINGER=<s> keeps running after `done`, like Python shutting down.
# FAKE_NO_ADAPTER=1 reports an adapter folder but writes no files into it.
echo "$@" > "$FAKE_ARGS_FILE"
for a in "$@"; do
  [ "$prev" = "--key-file" ] && cat "$a" > "$FAKE_ARGS_FILE.recipe-key"
  [ "$prev" = "--out" ] && out="$a"
  prev="$a"
done
echo '{"event":"started","job_id":"j_1","steps":3,"examples":118,"host":{"chip":"Apple M2","memory_gb":8.0}}'
echo 'this line is not json and must not break the run'
echo '{"event":"step","step":1,"loss":3.0,"tokens":200,"lr":0.0001,"elapsed_s":0.5}'
echo '{"event":"step","step":2,"loss":2.0,"tokens":200,"lr":0.0001,"elapsed_s":1.0}'
if [ "$FAKE_RECIPE_FAIL" = "1" ]; then
  echo '{"event":"error","code":"insufficient_memory","message":"not enough memory"}'
  exit 1
fi
echo '{"event":"step","step":3,"loss":1.0,"tokens":200,"lr":0.0001,"elapsed_s":1.5}'
mkdir -p "$out/adapter"
if [ "$FAKE_NO_ADAPTER" != "1" ]; then
  echo '{}' > "$out/adapter/adapter_config.json"
  echo 'x' > "$out/adapter/adapters.safetensors"
fi
echo "{\"event\":\"adapter\",\"dir\":\"$out/adapter\"}"
for q in 1 2 3 4 5; do
  echo "{\"event\":\"compare\",\"prompt\":\"Question $q?\",\"base\":\"A plain answer.\",\"finetuned\":\"Arr, a pirate answer, matey!\"}"
done
echo '{"event":"done","first_loss":3.0,"final_loss":1.0}'
sleep "${FAKE_LINGER:-0}"
