#!/bin/sh
# Fake engine: announces its --port (4321 for --port 0) like `python -m postlab.engine`, then waits to be stopped.
# FAKE_ENGINE_FAIL=1 exits before becoming ready.
# FAKE_ENGINE_JOB=1 then runs a 2-step job: session_started, 2× train_step.
#   It belongs to the person whose ID is in the file $FAKE_ARGS_FILE.owner, if there is one.
# FAKE_ENGINE_LOADING=1 gets as far as loading a job's model.
# FAKE_ENGINE_JOB_AFTER_UNPLUG=1 loads a job's model until the file $FAKE_ARGS_FILE.loaded exists.
# FAKE_ENGINE_JOB_DONE=1 then saves a checkpoint, the finished adapter, and, once the file
#   $FAKE_ARGS_FILE.more exists, trains a third step.
# FAKE_ENGINE_JOB_END=1 also ends that session afterwards (after FAKE_ENGINE_JOB_END_DELAY s, default 0.2).
# FAKE_ENGINE_JOB_CRASH=1 crashes mid-job instead.
# FAKE_ENGINE_OFFLINE=1 never gets online; with FAKE_ENGINE_WIFI=1 it follows
#   the file $FAKE_ARGS_FILE.wifi: on, or off once that file exists.
# FAKE_ENGINE_ID_LATER=1 says who it is only once the file $FAKE_ARGS_FILE.id exists.
# FAKE_ENGINE_DIE=1 exits with code 3 after becoming ready (a crash).
if [ "$FAKE_ENGINE_FAIL" = "1" ]; then
  printf 'Traceback (most recent call last):\n  File "/x/postlab/engine/__main__.py", line 9\n' >&2
  echo "ModuleNotFoundError: No module named 'torch'" >&2; exit 1
fi
echo "$@" > "$FAKE_ARGS_FILE.engine"
PORT=4321
while [ $# -gt 0 ]; do
  [ "$1" = "--key-file" ] && cat "$2" > "$FAKE_ARGS_FILE.engine-key"
  [ "$1" = "--identity-file" ] && IDENTITY=$(cat "$2") && printf %s "$IDENTITY" > "$FAKE_ARGS_FILE.engine-identity"
  [ "$1" = "--port" ] && [ "$2" != "0" ] && PORT="$2"
  shift
done
echo '{"event":"request","method":"GET","route":"/v1/health","status":200,"ms":1.0}'
echo '{"event":"engine_ready","port":'"$PORT"',"version":"0.1.0","pid":1,"addresses":["127.0.0.1"]}'
network() { echo '{"event":"network","endpoint_id":"'"$ID"'","online":'"$1"',"relay":null,"addresses":[]}'; }
ID=$(printf %s "$IDENTITY" | shasum -a 256 | cut -c1-64)
[ "$FAKE_ENGINE_ID_LATER" = "1" ] && while [ ! -e "$FAKE_ARGS_FILE.id" ]; do sleep 0.05; done
if [ "$FAKE_ENGINE_WIFI" = "1" ]; then
  trap 'exit 0' TERM
  was=""
  while true; do
    now=true; [ -e "$FAKE_ARGS_FILE.wifi" ] && now=false
    [ "$now" != "$was" ] && network "$now"; was=$now; sleep 0.05
  done
elif [ "$FAKE_ENGINE_OFFLINE" = "1" ]; then network false; else network true; fi
if [ "$FAKE_ENGINE_DIE" = "1" ]; then sleep 0.2; echo "Segmentation fault" >&2; exit 3; fi
if [ "$FAKE_ENGINE_JOB_AFTER_UNPLUG" = "1" ]; then
  echo '{"event":"session_loading","base_model":"m"}'
  while [ ! -e "$FAKE_ARGS_FILE.loaded" ]; do sleep 0.05; done
  echo '{"event":"session_started","session":"s_abc123","base_model":"m"}'
fi
if [ "$FAKE_ENGINE_HELPS" = "1" ]; then
  echo '{"event":"session_loading","base_model":"m","helping":true}'
  echo '{"event":"session_started","session":"s_help","base_model":"m","owner":null,"helping":true}'
  while [ ! -e "$FAKE_ARGS_FILE.gave-way" ]; do sleep 0.05; done
  echo '{"event":"session_unloaded","session":"s_help","reason":"gave_way"}'
  echo '{"event":"session_started","session":"s_abc123","base_model":"m","owner":null,"helping":false}'
fi
if [ "$FAKE_ENGINE_LOADING" = "1" ]; then echo '{"event":"session_loading","base_model":"m"}'; fi
if [ "$FAKE_ENGINE_JOB" = "1" ]; then
  sleep 0.1
  OWNER=null; [ -e "$FAKE_ARGS_FILE.owner" ] && OWNER='"'$(cat "$FAKE_ARGS_FILE.owner")'"'
  echo '{"event":"session_started","session":"s_abc123","base_model":"unsloth/Qwen2.5-0.5B-Instruct-bnb-4bit","owner":'"$OWNER"'}'
  echo '{"event":"train_step","session":"s_abc123","step":1,"tokens":800,"loss":4.6,"memory_gb":1.2}'
  echo '{"event":"train_step","session":"s_abc123","step":2,"tokens":1600,"loss":3.3,"memory_gb":1.3}'
  if [ "$FAKE_ENGINE_JOB_DONE" = "1" ]; then
    echo '{"event":"checkpoint_saved","session":"s_abc123","kind":"weights","last":false}'
    echo '{"event":"checkpoint_saved","session":"s_abc123","kind":"sampler_weights","last":true}'
    while [ ! -e "$FAKE_ARGS_FILE.more" ]; do sleep 0.05; done
    echo '{"event":"train_step","session":"s_abc123","step":3,"tokens":2400,"loss":2.9,"memory_gb":1.3}'
  fi
  if [ "$FAKE_ENGINE_JOB_END" = "1" ]; then sleep "${FAKE_ENGINE_JOB_END_DELAY:-0.2}"; echo '{"event":"session_deleted","session":"s_abc123"}'; fi
  if [ "$FAKE_ENGINE_JOB_CRASH" = "1" ]; then sleep 0.2; echo "Killed: 9" >&2; exit 137; fi
fi
trap 'exit 0' TERM
while true; do sleep 0.1; done
