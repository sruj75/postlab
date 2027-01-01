# Spec: engine — V1

Status: **approved** 2026-12-20. On PyTorch since 2026-12-24 (MLX before). Module id: `engine` ([map](capability-map.md)). It's the last of the four parts:
it does the maths on one Mac, and doesn't know who decided what it does, and why.

## Objective

The engine is the process that runs on the **host** Mac. It holds one base model with
LoRA layers in memory and runs Tinker's training and sampling primitives on request
over HTTP. The weights never leave the host, except the LoRA adapter when the renter
asks to download it.

The app (`app-shell`) launches the engine. It is the only part of PostLab that imports
PyTorch. The renter's side ([Network](SPEC-network.md), Try it and Finish) talks to it only through the HTTP API below.

**Compared with:** Tinker SDK v0.43.0 (Apache-2.0), read from the wheel:
`ServiceClient.create_lora_training_client(base_model, rank=32, seed, train_mlp,
train_attn, train_unembed)`, `TrainingClient.forward_backward(data, loss_fn,
loss_fn_config)`, `optim_step(adam_params=AdamParams(...))`, `save_state(name)`,
`save_weights_for_sampler(name)`, `SamplingClient.sample(prompt, num_samples,
sampling_params)`. Field names and defaults on the wire match Tinker's types.

## Tech stack

- Python 3.11+ (the app-managed env), `torch` 2.16, `transformers` 5, `peft` 0.22, `bitsandbytes`
  0.51 for 4-bit layers, and `kernels` for their Metal versions on macOS 26.
- **One engine for every kind of machine,** so that all train the same 4-bit weights: another library rounds them differently.
- **The Metal kernels are native code from the Hugging Face Hub.** The exact commit is pinned, and fetched (1 MB) with the model before a job starts. If that fails, or before macOS
  26, it trains without them: the same results, more slowly.
- `fastapi`, `uvicorn` and `pydantic` v2, for request validation and typed models with very little code.
- Package: `postlab`, with an engine extra: `pip install postlab[engine]`.

## HTTP API (`/v1`, JSON)

From this Mac, every path except `GET /v1/health` requires `Authorization: Bearer <key>`, unknown paths
included, and the key is checked before the body is read. From another Mac no key is needed: iroh has proven who it is, and only connected people's Macs get this
far (SPEC-connections). The key is
32 random bytes, URL-safe base64. The app generates it, passes it in through a key file,
and the engine compares it in constant time. A wrong or missing key returns `401` with no
detail.

| Method + path | Tinker equivalent | Body → Response |
|---|---|---|
| `GET /health` | — | → `{ok: true, version}` (no auth) |
| `GET /info` | `get_server_capabilities` | → `{chip, memory_gb, macos, engine, busy, on_battery, only_on_power, battery_low, max_model_gb, version, yours}`. `version` is PostLab's; `yours`: it's busy with a run of whoever asks (both added in 0.6). `engine` is what runs the model, for example `torch 2.16.0`. `only_on_power` (added at Checkpoint D): new jobs are refused while `on_battery`; when it's false the host takes jobs on battery too, unless `battery_low` (added after G3: on battery below 40%) |
| `PUT /people` | – | `{macs: {Mac ID: person ID}}` → `{ok}`. Only from the app on the same Mac, with `--connections` (SPEC-connections): the whole list of who may use this Mac. Whoever is gone from it is cut off, their run stopped and their data deleted |
| `POST /sessions` | `create_lora_training_client` | `{base_model, rank=32, lora_alpha?, seed?, train_mlp=true, train_attn=true, train_unembed=true, helping=false, layers?}` → `{session_id, model_info}`. Returns `409` if another session is active, unless that one only helps: it makes way. `helping`: it works for a run on another Mac. `layers`: only these, for a split model |
| `POST /sessions/from_state` | `create_training_client_from_state[_with_optimizer]` | `{path, with_optimizer=false}` → `{session_id, model_info}`. `409` if another session is active; a checkpoint of the active session itself replaces it (the old one is unloaded, its files kept) |
| `POST /sessions/{sid}/forward_backward` | `forward_backward` | `{data: [Datum], loss_fn, loss_fn_config?}` → `ForwardBackwardOutput` |
| `POST /sessions/{sid}/forward` | `forward` | same as above, with no gradients |
| `POST /sessions/{sid}/optim_step` | `optim_step` | `{adam_params: AdamParams}` → `{metrics}` |
| `POST /sessions/{sid}/save_state` | `save_state` | `{name}` → `{path: "postlab://<sid>/weights/<name>"}` (adapter and optimizer) |
| `POST /sessions/{sid}/save_weights_for_sampler` | `save_weights_for_sampler` | `{name}` → `{path: "postlab://<sid>/sampler_weights/<name>"}` (adapter only) |
| `POST /sample` | `SamplingClient.sample` | `{model_path? \| base_model?, prompt: ModelInput, num_samples, sampling_params}` → `SampleResponse` |
| `POST /answers`, `DELETE /sessions/{sid}/answers/{name}` | many `sample` calls | Many answers to many prompts at once ([SPEC-rl](SPEC-rl.md)); one group isn't needed any more |
| `GET /weights/archive?path=postlab://…` | cookbook `weights.download` | → `.tar.gz` containing `adapter_model.safetensors` and `adapter_config.json`. It goes on from the last byte somebody has (`Range`) |
| `/states`, `/states/file`, `/states/piece`, `/states/done` | — | A saved state on its way from or to this Mac, file by file, and in pieces of 8 MB ([SPEC-movable-runs](SPEC-movable-runs.md)) |
| `POST /measure` | — | → `{speed}`. How fast this Mac is now, in under a second, before a model is split |
| `PUT /sessions/{sid}/team`, `…/mail/{name}`, `POST …/reach`, `…/part`, `…/settle`, `…/start_over`, `…/add_up`, `…/copy`, `…/stays` | — | A session that trains together with others: who they are, how fast the way to them is, a group through some layers, whether it counts, gradients in a ring, weights from another Mac ([SPEC-shared-batches](SPEC-shared-batches.md), [SPEC-split-model](SPEC-split-model.md)) |
| `PUT /offer` | — | `{available, room_gb}` → `{ok}`. Only this Mac's app: what others can have of it now ([SPEC-app-host](SPEC-app-host.md)) |
| `DELETE /sessions/{sid}` | — | → `{session_id}`. Ends the session if it's active, frees memory, deletes the session's files, or keeps its saved states (`keep_saved`). Also works for a past session after a restart. `?reason=stopped_by_host` (Host mode's Stop job), `?reason=on_battery` (unplugged mid-job) or `?reason=low_battery` (the battery reached 30% mid-job): afterwards every call for that session gets `410 stopped_by_host`, `503 on_battery` or `503 low_battery` instead of a 404, so the renter is told. The battery ones only pause it (0.4.1): its files stay, `from_state` of its checkpoints works again once the host takes jobs, and the renter's own `DELETE` removes them. After `stopped_by_host` nothing is left to resume. The engine remembers the last 64 such sessions, in memory only |

**Wire types**, same field names as Tinker:
- `ModelInput` = `{chunks: [{type: "encoded_text", tokens: [int]}]}`
- `TensorData` = `{data: [number], dtype: "int64"|"float32", shape: [int]}`
- `Datum` = `{model_input, loss_fn_inputs: {target_tokens: TensorData, weights: TensorData}}`
- `AdamParams` = `{learning_rate=1e-4, beta1=0.9, beta2=0.95, eps=1e-12, weight_decay=0.0, grad_clip_norm=0.0}`
- `SamplingParams` = `{max_tokens?, temperature=1, top_k=-1, top_p=1, seed?, stop?}`
- `SampleResponse` = `{sequences: [{tokens, logprobs?, stop_reason: "length"|"stop", sequence_id}]}`
- `ForwardBackwardOutput` = `{loss_fn_output_type: "ArrayRecord", loss_fn_outputs: [{logprobs: TensorData}], metrics: {"loss:sum": float}}`

**Errors** use `{error: {code, message}}`. Codes are `401`, `404 session_not_found`,
`404 checkpoint_not_found`, `409 busy`, `410 stopped_by_host`, `413 too_large`, `422 invalid_request`, `422 not_finite`, `500 gpu_failed`, `507 insufficient_memory`,
`503 on_battery`, `503 low_battery` and `503 not_available` (0.7: its owner is back, or too little memory is free; it doesn't say which).
Network deals with a few more by itself, and no run ends with them: `no_way`, `gave_way`, `not_needed`, `not_taken`, `not_connected`, `mailbox_full` and `disk_full`.

**Kept for a run that needs several Macs** (0.7, SPEC-planner section 5): `PUT /v1/hold` with a `PostLab-Ticket` header keeps this Mac for 20 seconds. Until then
anybody else, and any other ticket, gets `409 busy` for a hold, a measurement and a new session, and `/v1/info` says `busy`. The same ticket again starts the 20 seconds
anew. It ends with the session that carries the ticket, with `DELETE /v1/hold`, or by itself.

## Behavior

- **Loading:** `base_model` must match `^unsloth/[\w.-]+-bnb-4bit$`: models already stored in 4 bits,
  as safetensors. The model is fetched with the Hugging Face cache. The engine never
  passes `trust_remote_code`. Before loading, it estimates memory as weights size × 1.5 + 0.5 GB.
  If that's above `max_model_gb`, set by the app and by default 75% of physical RAM, it
  returns `507` without loading anything. The size comes from the local Hugging Face cache,
  else from the Hub; if neither knows, the estimate is skipped. The model is loaded from
  the snapshot's absolute path, never from a folder in the working directory. A failed
  download or load returns `422` naming the model. One thread reads the weights: with several, two can
  deadlock inside safetensors 0.8.0. 4-bit layers compute in float16 on a Mac, and in the model's own
  choice elsewhere.
- **LoRA:** stock PEFT. `rank` is its `r`, and `scale` is 20, so `lora_alpha` is 20 × rank,
  unless the request says otherwise: for scripts it's always 32 ([SPEC-gateway](SPEC-gateway.md)). Starting weights depend only on the seed and the layer's name.
  `dropout` is 0.0, and both are reported in `model_info`. Tinker doesn't expose alpha
  or scale, so we don't either. LoRA is applied to every transformer block
  (`num_layers=-1`). `train_attn` and `train_mlp` select which modules get LoRA. `train_unembed` puts
  LoRA on `lm_head` when the model has one. When embeddings are tied, it's skipped and
  `model_info.unembed_lora=false` says so.
- **`forward_backward`** adds gradients to the session's gradient buffer. Several calls
  before one `optim_step` accumulate, the same as Tinker. With `cross_entropy` the loss is over
  `target_tokens`, weighted per token by `weights`: `loss:sum` = Σ weight × (−logprob). The losses for RL are in `engine/losses.py`, one function each ([SPEC-rl](SPEC-rl.md)).
  `logprobs` are per target token.
  On a Mac a gradient can now and then pass float16's limit (65504), which makes it NaN. The call is
  then computed again with the loss scaled down by 2^6, then 2^12, and the gradients scaled back. If
  they, or the loss, still aren't finite, the call fails with `422 not_finite` and the buffer stays as it was.
- **`optim_step`** applies AdamW, with bias correction, with the given params. It applies `grad_clip_norm` if
  it's above 0, then clears the gradient buffer.
- **Retries:** whoever calls tries again after connection errors, timeouts and `5xx`, except where the host says it on purpose: `507`, `on_battery`, `low_battery`, `not_available` and
  `gpu_failed`. The waits grow from 0.5 to 8 seconds, for up to **60 seconds** from the first failure. Each call has one `Idempotency-Key`, and every retry reuses it. `4xx` errors are raised
  at once. When the time is over, the last error is raised, or `unavailable` if the host never answered.
- **Ordering and idempotency:** one worker thread runs requests in the order they
  arrive. Every mutating request carries `Idempotency-Key`. The engine caches the last
  64 responses per session and returns the cached one when a key repeats, so a
  retry after a network drop never applies gradients twice. Errors are cached too. The
  lookup runs on the worker, so a retry that arrives while the first attempt is running
  waits for it. Keys are 1–128 visible ASCII characters; a key reused for a different
  route returns `422`. Session creation, `from_state` and `/sample` share one scope.
  Two exceptions to the queue (added at G3, when an unplugged host took 6 s to say so and
  over 15 s to stop the job):
  - `GET /info` only reads, so it runs off the worker and answers during a long step.
  - A `DELETE` with a `reason` marks the session stopped as soon as it arrives. Calls
    already queued for that session then fail with the reason instead of running. The
    delete itself still waits for the call in flight, which can't be interrupted.
- **Checkpoints:** saved under `~/Library/Application Support/PostLab/host/sessions/<sid>/`.
  `weights/<name>` holds the adapter plus optimizer state. `sampler_weights/<name>`
  holds the adapter only. The adapter can be loaded by stock
  `PeftModel.from_pretrained(model, folder)`. The create request is kept beside it in `postlab.json`,
  which isn't part of the download. Checkpoints survive an engine restart, which is
  how the renter resumes. They're deleted on `DELETE /sessions/{sid}`, or 24 hours after
  the session was last used (the mtime of `<sid>/last_used`, refreshed by every request).
  The engine sweeps on startup, every hour, and before each new session; the active
  session is never swept. `from_state` takes `weights/` paths, and `sampler_weights/`
  ones without the optimizer. Saving a name again replaces that checkpoint atomically.
- **Sampling:** with `model_path`, the engine samples with that adapter. With
  `base_model`, it samples with LoRA turned off. Both use the one copy of the model
  already in memory; no second copy is loaded. Sampling needs an active session (`404
  session_not_found` otherwise). `base_model` must be the loaded model, and a `model_path`
  checkpoint (either kind) must come from the same base model and LoRA shapes (`422`).
  The session's own adapter, gradient buffer and optimizer are unchanged afterwards. Up to 64 answers are written at the same time, and a prompt is worked through once for all its answers.
  At temperature 0 it gives the same tokens as stock PEFT and transformers without a repetition
  penalty. Otherwise it applies the temperature, then `top_k`, then `top_p`. A sequence stops at `max_tokens` (default 1024, `stop_reason:
  "length"`), or at an EOS token of the tokenizer or the
  model's generation config, a `stop` token id or a `stop` string (`"stop"`); the
  stop token is included in `tokens`. `seed` seeds the request, so the same request gives
  the same samples. `sequence_id` is `q_<i>`. `logprobs` are those of the sampled tokens.
- **GPU memory:** once the weights for sampling are saved, the memory PyTorch kept for training (about
  2 GB for the 0.5B model) goes back to the Mac. If the GPU fails, `500 gpu_failed` says so.
- **Limits:** request body ≤ 32 MB. Each sequence ≤ what this Mac has memory for, at least 2,048 tokens ([SPEC-models](SPEC-models.md)).
  `max_tokens` ≤ 4,096, `rank` ≤ 256. `num_samples` ≤ 8 for `/sample`, and 1,024 for each prompt of `/answers`. A session idle for 30 minutes is unloaded, but
  its checkpoints are kept (checked every minute; every request to the session counts as
  use). The renter resumes with `from_state`.
- **Power:** with `--only-on-power`, a Mac on battery refuses new sessions and
  `from_state` with `503 on_battery`. Without the flag, a Mac on battery takes them down
  to 40% charge, and below that refuses them with `503 low_battery` (`/info`
  `battery_low`); the host app stops a running job at 30%, so a new one doesn't start
  only to stop minutes later. Either way a running session keeps working; the host app
  decides when to stop it.
- **Names** in `save_state` and the others must match `^[\w.-]{1,64}$`. Paths are
  resolved and must stay inside the session directory, which blocks path traversal.
- **No code from the renter:** the engine never runs `eval`, `pickle` or custom losses on
  renter input. A loss of the script's own is worked out on the user's Mac.
- **Listening address:** `127.0.0.1` only. Renters come in through the engine's iroh endpoint
  (`--identity-file`, SPEC-tunnel), which is encrypted end to end and forwards to that port.
  Without `--identity-file` nothing outside this Mac can reach the engine.
- **Progress:** each request writes one structured JSON log line (route, status, ms) to
  stdout. Each `optim_step` also writes `{"event":"train_step", session, step, tokens,
  loss, memory_gb}`: `step` counts optimizer steps, `tokens` is the running total of model
  inputs, and `loss` is the mean per weighted token since the last step. A replayed step
  isn't logged twice. Host mode reads these, with `session_started` and
  `session_deleted`/`_expired`/`_unloaded`, for its Current job, and `checkpoint_saved` (`kind`: `weights` or
  `sampler_weights`) to know when it's trained (SPEC-app-host). `session_loading` comes before the model
  is downloaded and loaded, and `session_load_failed` if that fails; `/info` says `busy` meanwhile.
- **Errors at start** end with one line a person can act on, because the app shows the last
  stderr line: a taken port gives "Port 8790 is already in use by another app. Quit that
  app, then try again." (exit code 1).
- **Parent gone:** with `--parent-pid`, the engine exits within about a second of the app
  going away, even when the app crashed and took the read end of stdout with it (the goodbye
  log line then fails, and must not stop the exit).

## Commands

```
uv sync --project python --extra engine --extra dev        # set up env
uv run --project python python -m postlab.engine \
    --key-file <path> --port 8790 [--identity-file <path>] [--max-model-gb 6] [--only-on-power]
uv run --project python pytest python/tests -q             # fast tests
uv run --project python pytest python/tests -q -m slow     # real-model e2e (downloads ~460 MB)
uv run --project python ruff check python && uv run --project python ruff format --check python
```

## Project structure

```
python/
  pyproject.toml              → package `postlab`, extras: engine, dev
  src/postlab/
    __init__.py               → `postlab.log`, for scripts
    _types.py                 → what Macs say to each other (pydantic), used by engine and gateway
    _client.py                → calls to one engine, with retries
    engine/
      __main__.py             → CLI entry: args, key file, bind addresses
      app.py                  → FastAPI routes, auth, error mapping
      session.py              → model + LoRA + grads + optimizer for one session
      checkpoints.py          → save, load, archive, TTL cleanup, path safety
      guards.py               → allowlist, memory estimate, battery, host facts, addresses
      sampling.py             → generation with adapter on or off
      losses.py, attention.py → the losses; long examples in little memory
      part.py, part_file.py   → some of a model's layers, and a small file with only those
      together.py, mail.py    → training with other Macs, and what they send each other
      states.py               → saved states on their way here or away
      hold.py, turns.py       → kept for a moment; whose turn it is
      device.py               → which GPU, its memory: the only file that knows Mac from NVIDIA
    gateway/, runs/, network/ → see SPEC-gateway, SPEC-runs, SPEC-network
    tunnel/                   → see SPEC-tunnel
    app/                      → what the app starts itself: see SPEC-progress
    cli.py, skill/            → the `postlab` command, and what it teaches coding agents
  tests/
    engine/                   → unit and API tests (tiny random model, no download)
    e2e/                      → @pytest.mark.slow, real model, localhost
```

## Code style

Typed, small modules, pydantic at the edges, and plain functions inside. Errors are
explicit and never swallowed.

```python
def cross_entropy_sum(logits: Tensor, targets: Tensor, weights: Tensor) -> tuple[Tensor, Tensor]:
    """Return (loss_sum, per_token_logprobs). loss_sum = Σ w·(−logp[target])."""
    nll = F.cross_entropy(logits.float().flatten(0, 1), targets.flatten(), reduction="none")
    nll = nll.view_as(targets)
    return (nll * weights).sum(), -nll.detach()
```

Ruff handles formatting and linting with a line length of 100. Names follow Tinker where
a Tinker concept exists: `forward_backward`, not `train_step`.

## Testing strategy

- **Unit** (pytest, no downloads): `cross_entropy_sum` against a hand-computed value;
  weights = 0 tokens contribute nothing; gradients accumulate across two
  `forward_backward` calls and match one call on the combined batch; `optim_step` clears
  the buffer; name and path validation rejects `../x`, `a/b` and names over 64
  characters.
- **API** (FastAPI `TestClient` with a tiny randomly initialized Llama built from
  `transformers` and injected through a model factory): a missing or wrong key returns
  `401`; a second session returns `409`; a repeated `Idempotency-Key` returns the cached
  response and applies gradients only once; save, then load from state, then
  `forward_backward` gives identical loss; the archive contains exactly the two adapter
  files; `DELETE` removes the session directory.
- **The same numbers:** on the tiny model, `loss:sum / Σweights` equals transformers' own loss for
  the same batch within 1e-5.
- **E2E (slow)**: the real Qwen 0.5B 4-bit model over localhost. Its answers equal those of stock
  transformers and peft.
- **Coverage expectation:** every route and every error code is hit by at least one test.

## Measured on a Mac (2026-12-24)

An M2 with 8 GB in normal use, 118 examples, batch 4, rank 32. It's why the engine is what it is; MLX is what it replaced.

| | MLX, cache capped | PyTorch, float16 |
|---|---|---|
| 0.5B: median s/step | 0.43–0.56 | 0.82 |
| 0.5B: whole-process peak | 2.4 GB | 3.9 GB |
| 1.5B: median s/step | 1.33 | 1.99 |
| 1.5B: whole-process peak | 3.7 GB | 4.1 GB |

- **float16, not the bfloat16 the model files ask for:** 1.5B went from 2.8 to 2.0 s/step. Gradients of a 4-bit layer match a plain
  one's to 4e-4.
- **Without the Metal kernels** (as before macOS 26) the losses are identical. A step takes 0.80 s instead of 0.76 on 0.5B and 3.2 s
  instead of 2.0 on 1.5B, and answers come 2 to 4 times slower.
- **Accumulated gradients match one combined batch** to about 2e-5 in float32, and 2% in float16. That's rounding, so exact checks run in float32.
- 50 steps in the engine itself: 45 s, loss 4.54 → 0.83.

## Boundaries

- **Always:** validate every request with pydantic; run the full fast test suite before a
  commit; keep wire field names identical to Tinker's.
- **Ask first:** adding a dependency beyond fastapi, uvicorn and pydantic; allowing
  other models; changing listening addresses; adding loss functions.
- **Never:** run renter-supplied code or unpickle renter data; log the key or dataset
  contents; listen on anything but `127.0.0.1`; serve files outside a session
  directory.

## Success criteria

1. All fast tests pass in under 60 seconds on the 8GB dev Mac. (Not so any more: they also test many Macs at once now, and take about 10 minutes.)
2. On the tiny model, 20 steps of `forward_backward` + `optim_step` on one repeated batch
   bring `loss:sum` below 50% of its starting value.
3. An adapter saved by the engine loads in stock `PeftModel.from_pretrained`,
   and stock generation gives the same tokens as the engine's `/sample` with the same
   seed and temperature 0.
4. Killing the engine mid-run, restarting it, and then calling
   `POST /sessions/from_state` with the last `weights/` path resumes with the same loss
   as before the kill.
5. All security boundaries in the Behavior section have a passing test.

## Out of scope (deferred)

- Pipelining or overlapping `forward_backward` and `optim_step` ("clock cycles"): one
  ordered worker is enough for one renter.
- Hugging Face models that aren't already in 4 bits: four times the download, and time to convert.
- Sessions with several models, or several renters at once.
- `engine/app.py` is the longest file, and could be clearer.

