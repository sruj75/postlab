# Spec: recipes — V1

Status: **approved** 2026-12-20. Module id: `recipes`. Depends on `sdk`. Inherits Tech Stack,
Commands, Project Structure, Code Style and Boundaries from `SPEC-engine.md`. Only
differences are listed here.

## Objective

`sl_basic` is **the job**. It's the supervised fine-tune that the app's "Train" button
and Self-test run. It's the PostLab version of Tinker cookbook's `sl_basic.py`: it runs
on the **renter's** Mac, reads a dataset, tokenizes it, drives the training loop through
`sdk`, takes checkpoints, downloads the adapter, compares the base and fine-tuned models,
and reports progress as JSON lines on stdout for the app to read.

## Command

```
uv run --project python python -m postlab.recipes.sl_basic \
  --host http://127.0.0.1:8790 --key-file <path> \
  --data python/src/postlab/recipes/data/pirate_toy.jsonl \
  --base-model unsloth/Qwen2.5-0.5B-Instruct-bnb-4bit \
  --steps 50 --batch-size 4 --lr 1e-4 --rank 32 \
  --save-every 10 --out ~/Library/Application\ Support/PostLab/rent/jobs/<job_id> \
  [--resume] [--eval-prompts <file>] [--close-at-end]
```

`--out` defaults to `~/Library/Application Support/PostLab/rent/jobs/<job_id>`. It holds
`progress.jsonl` (every stdout line, appended), `state.json` (`job_id`, `checkpoint_step`,
`checkpoint`, `first_loss`, `last_loss`) and `adapter/`. `--resume` needs the same `--out`
(or `--job-id`) as the run it continues, and fails with `error` code `nothing_to_resume`
when there's no checkpoint. `--eval-prompts` is a JSON list of non-empty strings; a bad
file fails with `invalid_eval_prompts` before anything is sent to the host.

## Dataset formats (JSONL, one example per line)

- **Chat:** `{"messages": [{"role": "user"|"system"|"assistant", "content": str}, ...]}`
- **Prompt/completion:** `{"prompt": str, "completion": str}`

Tokenization uses the base model's chat template from the renter-side tokenizer. Every
example becomes one `Datum` using Tinker's shift convention: `model_input = tokens[:-1]`
and `target_tokens = tokens[1:]`. `weights` is **0 on prompt and system tokens and 1 on
assistant or completion tokens**. That's the same masking as the cookbook renderers.
Examples longer than `max_seq_len` are truncated from the left of the prompt, and each
truncation is counted in the progress output. Invalid lines stop the run before training
starts, with the line number in the error.

## Loop

1. Create the training client, or with `--resume` load the newest `weights/` checkpoint
   recorded in `<out>/state.json`.
2. For each step: take the next batch of `batch_size` examples (shuffled with a fixed
   seed, cycling through the data), run `forward_backward(batch, "cross_entropy")`, then
   `optim_step(AdamParams(learning_rate=lr))`. Mean loss = `loss:sum / Σweights`.
3. Every `save_every` steps and at the end, call `save_state` and record the path in
   `state.json`.
4. At the end, call `save_weights_and_get_sampling_client`, then
   `weights.download(...)` into `<out>/adapter/`.
5. **Compare:** for each eval prompt (5 by default, built in for the pirate set), sample at
   temperature 0 and `max_tokens=64` from the **base model** and from the
   **fine-tuned adapter**.
6. Call `close()` on the session, which deletes the renter's data on the host.

If the engine is restarted mid-run, the client gets `404 session_not_found`. The recipe
then resumes automatically from the last checkpoint (up to 3 times per run), with the
optimizer state and the same batch order, so the losses match a run that was never
interrupted. The app doesn't have to do anything. Once the resumed session has a newer
checkpoint, the recipe deletes the older session on the host. With `--resume`, the old
session may still be open on the host; `from_state` of its own checkpoint replaces it.
`410 stopped_by_host` (the host owner pressed Stop job, or turned hosting off)
is never resumed: the recipe ends with that error.

`503 on_battery` (the host was unplugged) and `503 low_battery` (its battery reached 30%) pause the
job (0.4.1). The recipe says `waiting`, asks `/info` every 5 seconds, and once the host takes jobs it
resumes from the last checkpoint and says `resumed`. A host that's unreachable or busy meanwhile is
waited for too, for 24 hours at most, which is how long the host keeps the saves. A job unplugged before
its first checkpoint starts over. The adapter's download needs no power: it goes on.

**A full disk on the renter's Mac** doesn't end the job: training goes on without its log, whose lines are
written later. If the result doesn't fit, the recipe says `waiting` with `disk_full` and saves it once there's
room, without downloading it again.

## Progress protocol (stdout, one JSON object per line, used by the app)

Progress always goes to stdout; there is no `--json-progress` flag (decided in T6).

```
{"event":"started","job_id":"…","steps":50,"examples":120,"host":{"chip":"…","memory_gb":64}}   ← "host" is optional until the engine has /v1/info (T12)
{"event":"session","session_id":"s_…"}   ← opened on the host; again after a resume, with the new one
{"event":"step","step":7,"loss":1.84,"tokens":912,"lr":0.0001,"elapsed_s":3.1}
{"event":"checkpoint","step":10,"path":"postlab://…/weights/step-10"}
{"event":"waiting","reason":"on_battery"}   ← or low_battery: `resumed` follows; or disk_full (this Mac's): `adapter` follows
{"event":"resumed","from_step":20}
{"event":"download","done_bytes":35200000,"total_bytes":70400000}
{"event":"adapter","dir":"…/adapter"}
{"event":"compare","prompt":"…","base":"…","finetuned":"…"}
{"event":"done","final_loss":0.41,"first_loss":2.37}
{"event":"error","code":"insufficient_memory","message":"…"}
{"event":"cancelled","step":8}   ← A2: SIGTERM or Ctrl-C
```

Logs for people go to stderr. Stdout carries only these lines, so the app can parse it
safely. The process exits with `0` when it reaches `done`, `1` after `error`, and `143`
after `cancelled` (A2).

## Toy dataset: `pirate_toy.jsonl`

About 120 chat examples, committed to the repo, covering ordinary questions answered in
consistent pirate speak. There are 5 separate held-out eval prompts. **Behavior check
(automated):** an answer counts as "pirate" if it contains at least 2 of these markers:
`arr`, `matey`, `ahoy`, `ye`, `aye`, `me hearties` (word boundaries, case-insensitive).

## Testing strategy

- **Unit:** chat and prompt/completion lines produce the correct weight masks (golden
  token and weight arrays for one fixed tokenizer); invalid JSONL gives the right line
  number; the progress lines validate against a JSON schema shared with the app.
- **Integration** (tiny model, in-process engine): a 5-step run emits `started` → 5×`step`
  → `checkpoint` → `adapter` → `compare` → `done`; killing the engine after step 3 and
  restarting it produces `resumed` and still finishes.
- **E2E (`-m slow`)** is the Self-test pipeline: real Qwen 0.5B 4-bit model, localhost, 50
  steps. Asserts below.

## Success criteria (this is the job's pass/fail, used by the app's Self-test)

1. `final_loss < first_loss × 0.6`.
2. `<out>/adapter/` contains `adapter_model.safetensors` and `adapter_config.json`.
3. At least **4 of 5** fine-tuned answers are "pirate", and at most **1 of 5** base
   answers are.
4. The 50-step run finishes in under 10 minutes on the 8GB dev Mac. This is a guide, not
   a hard limit, and the run time gets measured and recorded.

**Measured (T16, 2026-12-21, M2 8 GB dev Mac, `tests/e2e/test_pirate.py`):** 50 steps,
batch 4, lr 1e-4, rank 32 with the defaults above. Loss 4.62 → 1.02 (22% of the first
step). Pirate check: fine-tuned 5/5, base 0/5. 263 s in total (247 s of training, then
adapter download and compare), within the 10-minute guide. Step times vary from 0.4 s to
about 9 s with no clear trend; the cause hasn't been profiled because the total is well
under the guide.

## Boundaries (differences from the engine spec)

- **Always:** keep the progress protocol backward compatible; a new field is fine, but
  renaming or removing one needs an update to the app spec too.
- **Never:** send anything to the host except tokens, weights and settings.

## Out of scope (deferred)

- Learning-rate schedules, eval loss on a validation split, and early stopping.
- RL and DPO recipes.
- Hugging Face dataset IDs as `--data`. V1 uses local files only.

## Resolved questions

1. Pirate speak is approved as the toy "did it learn?" task.

## Amendment A1 (approved 2026-12-20)

**Problem:** Loop step 6 closes the host session at the end of a job, and closing a
session deletes the fine-tuned weights on the host. The app's "Try it" chat samples on
the host (capability map decision 7), so after a job finished there would be nothing left
to chat with.

**Change:**
1. **Loop step 6 is replaced.** The session stays open after `done`, and the `done` event
   gains `"session_id"` and `"sampler_path"`. Data on the host is deleted when the renter
   clicks **Finish** (`postlab.recipes.close`), or by the engine's existing cleanup: the
   session is unloaded after 30 minutes idle and its files are deleted after 24 hours.
   `--close-at-end` keeps the old behavior, and Self-test uses it.
2. **New command `python -m postlab.recipes.chat --host … --key-file … --sampler-path …`.**
   It's a long-running helper for "Try it": it reads one JSON request per line on stdin,
   `{"id", "messages", "max_tokens"=256, "temperature"=0.7}`, and writes
   `{"id", "base", "finetuned"}` on stdout. It needs Python because the tokenizer and chat
   template live there. A bad request gets `{"id", "error": {"code", "message"}}` (`id` is
   `null` when the line isn't JSON) and the helper keeps going; it exits `0` at EOF.
   `--base-model` (default the pirate model) picks the tokenizer and the base side.
3. **New command `python -m postlab.recipes.close --host … --key-file … --session …`**
   for the Finish button. It prints `{"session_id", "deleted": true}`, or `"deleted": false`
   when the host had already forgotten the session, so closing twice is fine. Other
   failures print `{"error": {"code", "message"}}` and exit `1`. Like every module the app
   launches, it takes `--parent-pid` (added in T23).
4. **New flag `--validate-only`** on `sl_basic`. It parses and tokenizes the dataset,
   prints `{"event":"validated","examples","tokens","truncated"}`, and exits without
   contacting the host (`--host` and `--key-file` aren't needed). `tokens` counts every
   token of every example after truncation. The app uses it to check the dataset file before a job starts.

## Amendment A2 (added in T22, 2026-12-21; for review at Checkpoint D)

**Problem:** the app's Cancel stopped `sl_basic` with SIGTERM, which left its session open
on the host. The host then said Busy for up to 30 minutes (until the idle unload), so
SPEC-app-rent's "cancelling mid-job and then running a new job works" failed. Nothing
was written to `progress.jsonl` either, so the Jobs list showed the job as Stopped.

**Change:**
1. On SIGTERM (or Ctrl-C), `sl_basic` deletes its open host sessions (best effort: the
   host's own cleanup covers a failure), prints `{"event":"cancelled","step":N}` with the
   last reported step, and exits `143`.
2. Only the first SIGTERM counts, and later ones are ignored until the recipe exits.
   The app's `Process.terminate()` reaches both uv and Python, and uv forwards its own,
   so Python gets two. Without this rule, the second one killed it mid-cleanup.
3. Deleting waits behind the step the host is running, so the app gives Cancel 30 seconds
   before SIGKILL (`JobsModel.cancelGrace`).
4. (Added at the T24 review.) A SIGTERM that arrives while a session is being created is
   held until the create call returns, then acted on. Cancelled halfway, the host would
   finish creating the session, and the cleanup wouldn't know its id to close it: the host
   stayed Busy for 30 minutes. A model load longer than the 30 s grace still ends in
   SIGKILL; the host's Stop job or idle unload covers that.

