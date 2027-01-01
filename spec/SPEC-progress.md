# Spec: progress — the lines a run writes, and what the app starts itself

Status: **approved** 2026-12-20. Module id: `progress`
([map](capability-map.md)). Depends on [`engine`](SPEC-engine.md).

## Objective

Every run tells the app how it goes in one format, one JSON object per line. [Runs](SPEC-runs.md) writes it, for people's own scripts.
This spec also has the two small programs in `postlab/app/` that the app starts itself:

| Program | When |
|---|---|
| `tryit.py` | **Try it**: the untrained and the trained model answer side by side |
| `finish.py` | **Finish**: ends a session on the host and deletes its files there |

## Progress protocol

```
{"event":"started","job_id":"…","steps":50,"examples":120,"host":{"chip":"…","memory_gb":64}}   ← a script may not say how many steps
{"event":"session","session_id":"s_…"}   ← opened on the host; again after a resume, with the new one
{"event":"step","step":7,"loss":1.84,"tokens":912,"lr":0.0001,"elapsed_s":3.1}
{"event":"checkpoint","step":10,"path":"postlab://…/weights/step-10"}
{"event":"waiting","reason":"no_mac","why":"…"}   ← for a Mac: `started` or `moved` follows. Also own_mac, lent and moving. on_battery, low_battery and disk_full are only in older jobs
{"event":"resumed","from_step":20}   ← only in older jobs
{"event":"download","done_bytes":35200000,"total_bytes":70400000}
{"event":"adapter","dir":"…/adapter"}
{"event":"compare","prompt":"…","base":"…","finetuned":"…"}   ← only in older jobs
{"event":"done","final_loss":0.41,"first_loss":2.37,"session_id":"s_…","sampler_path":"…"}
{"event":"error","code":"insufficient_memory","message":"…"}
{"event":"cancelled","step":8}
```

There are also `held_out` (a `forward` call), `numbers` (`postlab.log`), `wrote` (answers, and who wrote them), `trained` (which Macs did this step, and why), `moved` and `cant_move`. Network says what it
knows of these as it happens, and `runs/journal.py` writes them down. All events and fields are in `python/src/postlab/progress.py` and
`desktop/crates/core/src/events.rs`; both are tested with `spec/fixtures/progress.jsonl`. Every line also goes to `progress.jsonl` in the job's folder.

**It stays backward compatible,** so old jobs open. A new field is fine; one that's renamed or removed also changes the app.

## Try it

`python -m postlab.app.tryit --host … --key-file … --sampler-path … --base-model …` runs for as long as the chat is open. It reads one request per line,
`{"id", "messages", "max_tokens"=256, "temperature"=0.7}`, and writes `{"id", "base", "finetuned"}`. A bad request gets `{"id", "error": {"code", "message"}}` and the next one still works. It ends
with its input.

## Finish

`python -m postlab.app.finish --host … --key-file … --session …` prints `{"session_id", "deleted": true}`, or `false` when the host had already forgotten the session, so finishing twice is fine. Anything
else is `{"error": {"code", "message"}}` and exit code `1`. Without Finish, the host frees its memory after 30 minutes and deletes the files after 24 hours.

## Boundaries

- **Never:** send anything to the host except tokens, weights and settings.
- Every program the app starts takes `--parent-pid`, and ends when the app does.
