# Spec: engine

Status: **approved** 2026-12-20, on PyTorch since 2026-12-24, as it is now 2027-01-02. Module id: `engine` ([map](capability-map.md)). It does the maths on one Mac.

## Objective

The engine is the process that runs on the **host**, the Mac that lends. It holds one base model with LoRA layers in memory, and trains and writes with it on request over HTTP. It doesn't know who decided what
it does, or why: that's [SPEC-network](SPEC-network.md). The weights never leave the host, except the LoRA adapter.

The app starts it. It's the only part of PostLab that imports PyTorch.

## Tech stack

- Python 3.11 in the app's own environment, `torch` 2.16, `transformers` 5, `peft` 0.22, `bitsandbytes` 0.51 for 4-bit layers, `fastapi`, `uvicorn` and `pydantic` 2.
- **One engine for every kind of machine,** so that all train the same 4-bit weights: another library rounds them differently.
- **The Metal kernels are native code from the Hugging Face Hub.** The exact commit is pinned, and fetched (1 MB) with the model before a job starts. If that fails, or before macOS 26, it trains without them: the
  same results, more slowly.

## HTTP API (`/v1`, JSON)

From this Mac, every path except `GET /v1/health` requires `Authorization: Bearer <key>`, unknown paths included, compared in constant time. The key is read from a file, never an argument. A wrong or missing one
gets `401` with no detail. From another Mac, the tunnel says who calls ([SPEC-tunnel](SPEC-tunnel.md)). **Every session and saved state belongs to a person.** For anybody else it doesn't exist.

Names and defaults are Tinker's where it has the same: `forward_backward`, not `train_step`. All types are in `python/src/postlab/_types.py`.

| Method + path | What it does |
|---|---|
| `GET /health`, `GET /info` | Is it there; chip, memory, versions, battery, whether it's busy, and whether with a run of whoever asks |
| `PUT /people`, `PUT /offer` | Only from this Mac's app: who may use it, by Mac ID, and what others can have of it now. Whoever is gone from the list is cut off, their run stopped and their data deleted |
| `POST /measure` | How fast this Mac is now, in under a second, before a model is split |
| `PUT /hold`, `DELETE /hold` | Keeps this Mac for 20 seconds for a run that needs several, by a `PostLab-Ticket` header. Until then anybody else, and any other ticket, gets `409 busy`. It ends with the session that carries the ticket, or by itself |
| `POST /sessions` | `{base_model, rank=32, lora_alpha?, seed?, train_mlp, train_attn, train_unembed, helping, layers?}`. `409` if another session is active, unless that one only helps: it makes way |
| `POST /sessions/from_state` | The same from a saved state, with or without the optimizer's memory |
| `DELETE /sessions/{sid}` | Ends it, frees memory and deletes its files, or keeps its saved states (`keep_saved`) |
| `POST …/forward_backward`, `…/forward`, `…/optim_step` | As on Tinker |
| `POST …/save_state`, `…/save_weights_for_sampler` | `{name}` → `postlab://<sid>/weights/<name>` with the optimizer's memory, or `…/sampler_weights/<name>` without |
| `POST /answers`, `DELETE …/answers/{name}` | Many answers to many prompts at once; one group isn't needed any more |
| `POST /sample` | Answers to one prompt, for **Try it** |
| `GET /weights/archive` | An adapter as `.tar.gz`. It goes on from the last byte somebody has (`Range`) |
| `/states`, `/states/file`, `/states/piece`, `/states/done` | A saved state on its way from or to this Mac, file by file, and in pieces of 8 MB |
| `PUT …/team`, `POST …/reach`, `…/part`, `…/settle`, `…/start_over`, `…/add_up`, `…/copy`, `…/stays`, `PUT …/mail/{name}` | A session that trains together with others: who they are, how fast the way to them is, a group through some layers, whether it counts, gradients in a ring, weights from another Mac, and what these Macs send each other |

**Errors** are `{error: {code, message}}`: `401`, `404 session_not_found`, `404 checkpoint_not_found`, `409 busy`, `410 stopped_by_host`, `413 too_large`, `422 invalid_request`, `422 not_finite`, `500 gpu_failed`,
`503 on_battery`, `503 low_battery`, `503 not_available` (its owner is back, or too little memory is free; it doesn't say which), `507 insufficient_memory`. Network deals with a few more by itself, and no run ends with
them: `no_way`, `gave_way`, `not_needed`, `not_taken`, `not_connected`, `mailbox_full` and `disk_full`.

## Behavior

- **Loading:** only models already stored in 4 bits, as safetensors: `^unsloth/[\w.-]+-bnb-4bit$`, never `trust_remote_code`. Before loading it estimates the memory, weights × 1.5 + 0.5 GB. If that's above what
  the app allows (by default 75% of the memory), it answers `507` and loads nothing. With `layers`, only their part is downloaded and written to a small file: renaming layers while loading breaks the 4-bit loader
  (tried). One thread reads the weights: with several, two can deadlock inside safetensors 0.8.0. 4-bit layers compute in float16 on a Mac.
- **LoRA:** PEFT's own, on every block, without dropout. `lora_alpha` is 20 × rank unless the request says otherwise, and the gateway always says 32. Starting weights depend only on the seed and the layer's name.
  `train_unembed` puts LoRA on the last layer if the model has one of its own. If it's the first one again, it's skipped and `model_info` says so.
- **`forward_backward`** adds to the session's gradients. Several before one `optim_step` accumulate. All losses are in `engine/losses.py`, each one function.
- **Overflow:** on a Mac a gradient can now and then pass float16's limit (65504). The call is then computed again with the loss scaled down by 2^6, then 2^12, and the gradients scaled back. If they, or the loss,
  still aren't finite, it fails with `422 not_finite`, and the gradients stay as they were.
- **`optim_step`** is AdamW with bias correction. It clips if `grad_clip_norm` is above 0, and clears the gradients.
- **Long examples** are compared 512 tokens at a time, with the same numbers. A batch that would fill more than half of the room is trained the lean way, which works layers out a second time instead of keeping
  them. How long an example may be follows from the memory ([SPEC-models](SPEC-models.md)).
- **Ordering and idempotency:** one worker thread does requests in the order they arrive. Each that changes something carries an `Idempotency-Key`. The last 64 answers of a session are kept, errors too, and a key
  that comes again gets the same one. So a retry never applies gradients twice. A key used for a different route gets `422`. Not in the queue: `/info`, which only reads; whatever waits for other Macs, so that this
  one goes on with another group meanwhile; and a `DELETE` with a reason, which marks the session stopped as soon as it arrives, so that queued calls fail with that reason instead of running.
- **Retries** are the caller's: after connection errors, timeouts and `5xx`, except where the host says it on purpose (`507`, `on_battery`, `low_battery`, `not_available`, `gpu_failed`). The waits grow from 0.5 to
  8 seconds, for up to **60 seconds** from the first failure, with one key. `4xx` errors are raised at once.
- **Checkpoints** are in `~/Library/Application Support/PostLab/host/sessions/<sid>/`, and survive a restart. They're deleted with the session, or 24 hours after it was last used. Saving a name again replaces that one
  atomically. A state that comes from elsewhere is only there once all of it is: whole, only numbers, and with exactly the names and shapes that the model has.
- **Sampling:** with an adapter, or with LoRA turned off. Both use the one copy of the model in memory, and the session's own adapter, gradients and optimizer are the same afterwards. At temperature 0 it gives the
  same tokens as stock PEFT. Otherwise it applies the temperature, then `top_k`, then `top_p`. Up to 64 answers are written at the same time, and a prompt is worked through once for all its answers. An answer depends
  on its seed and its number.
- **Limits:** a request has at most 32 MB, an answer 4,096 tokens, a rank 256. Mail nobody here has asked for yet takes at most 512 MB. A session idle for 30 minutes leaves memory; its checkpoints stay.
- **Power:** with `--only-on-power`, a Mac on battery refuses new sessions with `503 on_battery`. Without it, it takes them down to 40%, and below that says `503 low_battery`. The app stops a running job at 30%, so
  a new one doesn't start only to stop minutes later.
- **DELETE** with a reason is the app's: `stopped_by_host`, `on_battery`, `low_battery` or `not_available`. Afterwards every call of that session gets it instead of a `404`, so the renter is told. After
  `stopped_by_host` nothing is left to resume. The others only pause it: its files stay. The engine remembers the last 64 such sessions.
- **When several people wait,** it's the turn of whoever used this Mac least in the last 7 days (`engine/turns.py`). Those who wait ask every 2 seconds.
- **Names** must match `^[\w.-]{1,64}$`, and paths must stay inside the session's folder.
- **Listening address:** `127.0.0.1` only. Without `--identity-file` nothing outside this Mac can reach the engine.
- **Logging:** each request writes one JSON line (route, status, ms) to stdout, each step `train_step`, and a session its `session_loading`, `_started`, `_load_failed`, `_deleted`, `_expired` or `_unloaded`. The app
  reads these for its Current job.
- **Errors at start** end with one line a person can act on: "Port 8790 is already in use by another app. Quit that app, then try again."
- **Parent gone:** with `--parent-pid`, the engine exits within about a second of the app going away, also when that crashed.

## Measured on a Mac (2026-12-24)

An M2 with 8 GB in normal use, 118 examples, batch 4, rank 32. MLX is what PyTorch replaced: it was faster, and trains no Windows or Linux machine.

| | MLX, cache capped | PyTorch, float16 |
|---|---|---|
| 0.5B: median s/step | 0.43–0.56 | 0.82 |
| 0.5B: whole-process peak | 2.4 GB | 3.9 GB |
| 1.5B: median s/step | 1.33 | 1.99 |
| 1.5B: whole-process peak | 3.7 GB | 4.1 GB |

- **float16, not the bfloat16 the model files ask for:** 1.5B went from 2.8 to 2.0 s/step. Gradients of a 4-bit layer match a plain one's to 4e-4.
- **Without the Metal kernels** the losses are identical. A step takes 0.80 s instead of 0.76 on 0.5B and 3.2 s instead of 2.0 on 1.5B, and answers come 2 to 4 times slower.
- **Accumulated gradients match one combined batch** to about 2e-5 in float32, and 2% in float16. That's rounding, so exact checks run in float32.

## Structure

```
python/src/postlab/engine/
  __main__.py · app.py      → arguments; routes, who's asking, sessions
  session.py · losses.py · attention.py · sampling.py → model, LoRA, gradients and optimizer; the losses; long examples; answers
  part.py · part_file.py    → some of a model's layers, and a small file with only those
  together.py · mail.py     → training with other Macs, and what they send each other
  checkpoints.py · states.py → saved states on disk, and on their way
  guards.py · device.py     → memory, battery, facts about this Mac; the GPU: the only file that knows Mac from NVIDIA
  hold.py · turns.py        → kept for a moment; whose turn it is
```

`_types.py` says what Macs send each other, and `_client.py` calls one engine, with retries.

## Testing

- **Fast,** a tiny random Llama, no download: every route and every error code; losses and their gradients against the published formulas, worked out independently with autograd, with changed settings too;
  `stable_reinforce` against OpenRL's own numbers; answers in batches with the same tokens as one at a time at temperature 0, and probabilities within 1e-4 (float32); long examples give the same numbers.
- **The same numbers:** `loss:sum / Σweights` equals transformers' own loss for the same batch within 1e-5.
- **Slow,** the real 0.5B over localhost: its answers equal those of stock transformers and PEFT.

## Success criteria

1. An adapter saved by the engine loads in stock `PeftModel.from_pretrained`, and stock generation gives the same tokens with the same seed at temperature 0.
2. Killing the engine mid-run, restarting it and going on from the last saved state gives the same loss as before.
3. On the tiny model, 20 steps on one repeated batch bring `loss:sum` below 50% of its starting value.
4. All security rules under Behavior have a passing test.

## Boundaries

- **Always:** check every request with pydantic; keep field names identical to Tinker's.
- **Ask first:** a new dependency; other models; another listening address; another loss.
- **Never:** run code from a renter, `eval` or `pickle`; log the key or examples; listen on anything but `127.0.0.1`; serve files outside a session's folder; write a renter's examples to a file.

## Out of scope

Models that aren't already in 4 bits: four times the download, and time to convert. Several models, or several people's sessions, at once.
