# Spec: runs

Status: **approved** 2026-12-20 to 2026-12-30, as it is now 2027-01-02. Module id: `runs` ([map](capability-map.md)). It keeps each run's calls in order, its saved states and its page. It gets calls from
[SPEC-gateway](SPEC-gateway.md), and [SPEC-network](SPEC-network.md) does them. It doesn't know that there's more than one computer.

## Objective

A researcher starts several runs, say one per learning rate, from one script or several. Each goes its way, and each has a page that says live how it goes and why it waits. What they save is on their own
Mac, and any later script can go on from it.

## A run

- **Each `create_lora_training_client` is a run.** Its calls are done one after another, in the script's order. What the SDK sends twice counts once: calls are told apart by their number.
- **No Mac free: the run waits,** and says why, Mac by Mac: "Studio: on battery". The app shows it at once, the SDK only after 15 minutes. If no Mac could ever take it, the call that makes
  it gives the reason for each Mac.
- **A script that goes on from its own saved state** is a new run, and gets the old one's Mac at once.
- **How far it is:** a script can give `steps`, `examples` and `step` (the ones done before) in its `user_metadata`, with the run or with its client. Then its page has "Step 5 of 12", the time left and a
  count that goes on, and Network knows whether another Mac is still worth it. Without, a run is taken to do as many steps again as it did already, and at least 20.

| How it ends | |
|---|---|
| The script ends or crashes | Within 2 seconds: the gateway knows the script's process |
| The script goes silent, or its process can't be found | After 5 minutes without its heartbeat. If another run waits for the Mac, after 35 seconds, so starting again is quick |
| **Stop** in the app | At once, and the script gets an error saying so |
| PostLab is quit | It asks first. Runs don't survive it, their saved states do |
| The user's own Mac sleeps | It doesn't end: the script sleeps too, and that time doesn't count |

When a run ends, its newest named sampler weights come to the user's Mac as an adapter, and the Macs' memory is freed.

**Asking a saved model without training:** the first question gets one of the connections' idle Macs. It's given back after 5 minutes without a question, and sooner if a run of the user's needs it.

## Saved states

- `save_state` and named sampler weights are brought to the user's Mac in the background and stay there, so a script goes on from one on any Mac, after any time. The Mac that made one keeps it for
  24 hours; **Finish** deletes it sooner.
- One SQLite file, `shelf.sqlite`, has every run and state with its labels, in PostLab's folder. Finding, labelling and deleting them needs no Mac to be online.
- **Expiry:** an hour to 10 years with `ttl_seconds`. Then it's deleted here and on every Mac that has it. Without it, a state is kept.
- An adapter for other programs is a second name for the same file, with the model's own name in its config. With `age_encryption_recipients` (up to 10) only who has one of these keys can read it.

## What a run writes

Every run tells the app how it goes in one format, one JSON object per line. Every line also goes to `progress.jsonl` in the run's folder, beside `job.json`.

```
{"event":"started","job_id":"…","steps":50,"examples":120,"host":{"chip":"…","memory_gb":64}}   ← a script may not say how many steps
{"event":"session","session_id":"s_…"}   ← opened on a Mac; again after a move, with the new one
{"event":"step","step":7,"loss":1.84,"tokens":912,"lr":0.0001,"elapsed_s":3.1}
{"event":"waiting","reason":"no_mac","why":"…"}   ← for a Mac: `started` or `moved` follows. Also own_mac, lent and moving
{"event":"checkpoint","step":10,"path":"…"}
{"event":"done","final_loss":0.41,"first_loss":2.37,"session_id":"s_…","sampler_path":"…"}
{"event":"error","code":"insufficient_memory","message":"…"}
{"event":"cancelled","step":8}
```

There are also `held_out` (a `forward` call), `numbers` (`postlab.log`), `wrote` (answers), `trained` (which Macs did this step), `moved`, `cant_move`, `download` and `adapter`. All events and fields are in
`python/src/postlab/progress.py` and `desktop/crates/core/src/events.rs`; both are tested with `spec/fixtures/progress.jsonl`.

**It stays backward compatible,** so old jobs open. A new field is fine; one that's renamed or removed also changes the app. `resumed` and `compare`, and some reasons for waiting, are only in older jobs.

## What its page shows, without any extra code

- Each step's loss, tokens and where its time went: writing answers, the Macs, sending, the script.
- Checks made with `compute_logprobs` can't be drawn as held-out loss: the gateway can't tell which tokens count.
- **RL:** answers written, their length, how many ended by themselves, and tokens per second for each Mac. And some of the answers themselves: question, answer, and how strongly it was rewarded or
  discouraged, read from what the script sends to train on.
- **Numbers of your own,** such as the reward, which only the script knows: `postlab.log(reward=0.4)` puts them on the page, at the last step. It uses one call that isn't in the SDK,
  `POST /api/v1/postlab/report`.
- **Where it moved:** "Moved to Apple M1 Pro at step 40, 6 steps done again". Steps done again don't appear twice. Between different chips it adds: "Tiny rounding differences are normal".

All of it stays on the user's Mac. How the page looks is in [SPEC-app](SPEC-app.md).

## What the app starts itself

Two small programs in `postlab/app/`. Like every program that the app starts, they take `--parent-pid`, and end when the app does.

- **Try it:** the untrained and the trained model answer side by side. `python -m postlab.app.tryit --host … --key-file … --sampler-path … --base-model …` runs for as long as the chat is open. It reads one
  request per line, `{"id", "messages", "max_tokens"=256, "temperature"=0.7}`, and writes `{"id", "base", "finetuned"}`. A bad request gets `{"id", "error": {"code", "message"}}`, and the next one still works.
- **Finish:** ends a session on another Mac and deletes its files there. `python -m postlab.app.finish --host … --key-file … --session …` prints `{"session_id", "deleted": true}`, or `false` when that Mac had
  already forgotten it, so finishing twice is fine. Anything else is `{"error": {"code", "message"}}` and exit code 1. Without it, that Mac frees its memory after 30 minutes and deletes the files after 24 hours.

## How it's built

```
python/src/postlab/runs/
  runs.py      → all runs: which script each belongs to, its answers, and how it ends
  run.py       → one run: what Network asks of it, and what its page shows
  script.py    → a script, and when it's over
  saved.py     → a saved state, and who samples from one
  shelf.py     → saved states and their labels, in one SQLite file
  journal.py   → a run's folder, its numbers, and where each step's time goes
  shown.py     → the answers that its page shows
```

## Testing

- Every row of "How it ends" has a test, and so has every event.
- Asked for again, an answer is the same one. The newest 1,000 are kept.
- Twenty runs on 8 engines that come and go: all finish, never two on one Mac.

## Success criteria

1. Ten runs from one script finish on however many Macs are idle, with no change to a script that works on Tinker. Macs that join halfway are used.
2. A script that crashed continues from its last `save_state` on a different Mac, a day later.

## Boundaries

- **Never:** lose or repeat a step without saying so; send a Mac anything except tokens, weights and settings; put a key into a run's folder, or examples other than the few answers that its page shows.

## Out of scope

Runs that survive quitting PostLab. Comparing runs.
