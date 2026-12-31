# Spec: progress — the lines a run writes, and what the app starts itself

Status: **approved** 2026-12-20. Module id: `progress`
([map](capability-map.md)). Depends on [`sdk`](SPEC-sdk.md).

## Objective

Every run tells the app how it goes in one format, one JSON object per line. Two things write it: the [gateway](SPEC-gateway.md), for people's own scripts, and the self-test.
This spec also has the three small programs in `postlab/app/` that the app starts itself:

| Program | When |
|---|---|
| `selftest.py` | **Self-test**: a real job on this Mac, to see that everything works |
| `tryit.py` | **Try it**: the untrained and the trained model answer side by side |
| `finish.py` | **Finish**: ends a session on the host and deletes its files there |

## Progress protocol

```
{"event":"started","job_id":"…","steps":50,"examples":120,"host":{"chip":"…","memory_gb":64}}   ← a script may not say how many steps
{"event":"session","session_id":"s_…"}   ← opened on the host; again after a resume, with the new one
{"event":"step","step":7,"loss":1.84,"tokens":912,"lr":0.0001,"elapsed_s":3.1}
{"event":"checkpoint","step":10,"path":"postlab://…/weights/step-10"}
{"event":"waiting","reason":"on_battery"}   ← or low_battery: `resumed` follows; or disk_full (this Mac's): `adapter` follows
{"event":"resumed","from_step":20}
{"event":"download","done_bytes":35200000,"total_bytes":70400000}
{"event":"adapter","dir":"…/adapter"}
{"event":"compare","prompt":"…","base":"…","finetuned":"…"}
{"event":"done","final_loss":0.41,"first_loss":2.37,"session_id":"s_…","sampler_path":"…"}
{"event":"error","code":"insufficient_memory","message":"…"}
{"event":"cancelled","step":8}
```

The gateway adds `held_out`, `numbers`, `wrote`, `trained` and `moved`. All events and fields are in `python/src/postlab/progress.py` and
`desktop/crates/core/src/events.rs`; both are tested with `spec/fixtures/progress.jsonl`. Every line also goes to `progress.jsonl` in the job's folder.

**It stays backward compatible,** so old jobs open. A new field is fine; one that's renamed or removed also changes the app.

## The self-test

```
python -m postlab.app.selftest --host http://127.0.0.1:8790 --key-file <path> \
  --data python/src/postlab/app/data/pirate_toy.jsonl --steps 50 --out <job folder> [--close-at-end]
```

It runs on this Mac against an engine of its own, reads a file of chats, trains on them through `sdk`, takes checkpoints, downloads the adapter and compares both models. Stdout
has only the lines above; logs for people go to stderr. It exits with `0` after `done`, `1` after `error` and `143` after `cancelled`.

1. Each line of the file is `{"messages": [{"role": "user"|"system"|"assistant", "content": str}, …]}`. A bad line ends it before training, with the line's number.
2. A chat becomes one `Datum`: `model_input = tokens[:-1]`, `target_tokens = tokens[1:]`, and `weights` 1 on what the assistant says, else 0. One that's longer than
   `--max-seq-len` loses tokens on the left.
3. For each step: the next `--batch-size` examples (a fixed order for a seed), `forward_backward`, `optim_step`. The loss is `loss:sum / Σweights`.
4. Every `--save-every` steps and at the end it saves its state. At the end it saves the adapter, brings it to `<out>/adapter/`, and asks both models five questions at temperature 0.
5. The session stays open after `done`, so its result can be asked. `--close-at-end` closes it, which deletes its files on the host; the app's Self-test uses that.

**When something happens to the host:**

- Restarted (`404 session_not_found`): it goes on from its last checkpoint by itself, up to 3 times, with the same losses as if nothing had happened. Older sessions are deleted once a newer
  checkpoint exists.
- `503 on_battery` or `low_battery`: it says `waiting`, asks every 5 seconds, and goes on with `resumed` once the host takes jobs. For 24 hours at most.
- `410 stopped_by_host`: it ends. Its owner wanted that.

**A full disk on this Mac** doesn't end it: training goes on without its log, whose lines are written later. If the result doesn't fit, it says `waiting` with `disk_full` and saves it
once there's room, without downloading it again.

**Cancel** is SIGTERM. It deletes its sessions on the host, says `cancelled` and exits. A second SIGTERM is ignored, and one that arrives while a session is being created waits until the
session has an ID, or the host would stay busy with it.

### Did it learn? Pirates

`pirate_toy.jsonl` has about 120 ordinary questions, answered like a pirate. An answer counts as "pirate" if it has at least 2 of these: `arr`, `matey`, `ahoy`, `ye`, `aye`, `me hearties`
(whole words, any case). The five questions at the end aren't in the file.

**It passes when:**

1. `final_loss < first_loss × 0.6`.
2. `<out>/adapter/` has `adapter_model.safetensors` and `adapter_config.json`.
3. At least **4 of 5** answers of the trained model are "pirate", and at most **1 of 5** of the untrained one's.

50 steps should take under 10 minutes on an 8 GB Mac. **Measured** 2026-12-21 (M2, 8 GB, `tests/e2e/test_pirate.py`): loss 4.62 → 1.02, 5 of 5 against 0 of 5, 263 s.

## Try it

`python -m postlab.app.tryit --host … --key-file … --sampler-path … [--base-model …]` runs for as long as the chat is open. It reads one request per line,
`{"id", "messages", "max_tokens"=256, "temperature"=0.7}`, and writes `{"id", "base", "finetuned"}`. A bad request gets `{"id", "error": {"code", "message"}}` and the next one still works. It ends
with its input.

## Finish

`python -m postlab.app.finish --host … --key-file … --session …` prints `{"session_id", "deleted": true}`, or `false` when the host had already forgotten the session, so finishing twice is fine. Anything
else is `{"error": {"code", "message"}}` and exit code `1`. Without Finish, the host frees its memory after 30 minutes and deletes the files after 24 hours.

## Boundaries

- **Never:** send anything to the host except tokens, weights and settings.
- Every program the app starts takes `--parent-pid`, and ends when the app does.
