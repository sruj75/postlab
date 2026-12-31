# Spec: gateway — V1 (0.6)

Status: **approved** 2026-12-28 with [plan-0.6](../tasks/plan-0.6.md). Module id: `gateway` ([map](capability-map-0.6.md)). Tech stack, code style and
everything not named here come from [SPEC-engine](SPEC-engine.md), [SPEC-network](SPEC-network.md),
[SPEC-group](SPEC-group.md) and [SPEC-desktop](SPEC-desktop.md).

**Changed, approved 2026-12-29:** "Connecting code", so that own code needs no outside name and no settings to copy. The rest of this spec is built and stays.

## Objective

A researcher runs their own training script. It trains on a friend's Mac, and PostLab shows it live. A new script says `import postlab`;
one written for Tinker 0.43.0 runs without a change:

```sh
postlab start my_sft.py                    # address and key are filled in
```

## Already shown to work (2026-12-26, throwaway code)

- `tinker` 0.43.0 trained through a small translator on our unchanged engine, custom losses included.
- tinker-cookbook 0.9.0's supervised training loop, unchanged, ran 8 steps with the real Qwen 3 0.6B in 4-bit on an
  8 GB M2: held-out checks, learning-rate decay, saved states. It used 15 kinds of call.
- **Our LoRA scale breaks Tinker's advice.** Same data, rank 32, the cookbook's learning rate for Qwen 3 (7.5e-4),
  held-out loss at step 0 and step 6:

  | LoRA scale | Step 0 | Step 6 |
  |---|---|---|
  | 20 (ours) | 2.79 | 5.02 |
  | 1 (Tinker's, as SkyRL reads it: alpha 32) | 2.79 | 0.56 |

- The cookbook has no chat format for Qwen 2.5, the only family we list. It has one for Qwen 3.

Not tried yet: two Macs, a relay, a model above 0.6B.

## How it fits together

```
my_sft.py ──Tinker's API──▶ gateway ──our HTTP API──▶ 127.0.0.1:p ══link, iroh══▶ engine on a friend's Mac
           localhost:8791     │  ▲
                events, "I need a Mac"  │  "use this one"
                              ▼  │
                             the app
```

- **`python -m postlab.gateway`** is a new helper the app keeps running while PostLab is open, window or not.
- It's separate from `postlab.link`: it knows nothing about iroh, and if it stops, no connection drops.
- **The app picks the Mac**, with `pick.rs` as it is. The gateway asks for one over stdout, and gets its localhost
  address over stdin. A Mac that refuses before the first step is replaced by the next one.
- **The engine stays simple:** it doesn't know about Tinker's API.

## Behavior

### Connecting code
- **New code** says `import postlab`: the same classes and functions, under our name. They come from the `tinker` package (Apache-2.0), which is installed with ours.
- The SDK insists on `tinker://` at the front of a saved state's path, so own code sees that name there. Recipes and the `postlab` command write `postlab://`, and the gateway takes both.
- **Existing scripts** run unchanged with `postlab start my_script.py`, `import tinker` included.
- **Address and key are found by themselves.** The app writes them to a file in PostLab's folder that only this user can read, instead of the Keychain, which would ask for permission for every
  script. `TINKER_BASE_URL` with `TINKER_API_KEY` still works and comes first. A key without an address is ignored, so a key for
  another service never comes here, nor ours to another address. The file opens only the gateway on this Mac, and nobody else's. **New key…** replaces it.
- **Our older client,** `postlab.ServiceClient(base_url=…, api_key=…)` straight to one engine, moves inside: only the app's form uses it.
- All pages are in [SPEC-dashboard](SPEC-dashboard.md).
- If port 8791 is taken, the page says so. It doesn't quietly use another one, since scripts have this one written in.

### What a script can do

| Supported | How |
|---|---|
| `create_lora_training_client`, `get_info`, `get_tokenizer`, `get_server_capabilities` | One run at a time |
| `forward`, `forward_backward` with `cross_entropy`, `optim_step` (AdamW) | Overlapping calls run in the order they were made |
| `forward_backward_custom` | The SDK runs the loss on the user's Mac: no code reaches the host |
| `save_state`, `create_training_client_from_state` with or without the optimizer | Same Mac, for 24 hours, as today |
| `save_weights_for_sampler`, `save_weights_and_get_sampling_client`, `sample`, `compute_logprobs` | Needed for held-out checks |
| `user_metadata`, `display_name`, reading a run's details | The name is shown in the app |

**Anything else answers at once** with "PostLab doesn't support … yet", and never seems to have worked. That includes
the RL losses, Dimuon, images and top-k logprobs. Most of these come later: [SPEC-rl](SPEC-rl.md), [SPEC-parity](SPEC-parity.md).

### The same numbers as on Tinker
- Runs from the gateway use `lora_alpha` 32, not 20 × rank. The app's own jobs keep theirs.
- **Starting weights depend only on the seed and each layer's name.** Without a seed, the gateway picks one and records it.
  The same run can then start over anywhere, or be split across Macs, and begin from the same weights.
- **Big batches are cut up:** the cookbook sends 128 examples at once, which won't fit on a laptop. The gateway sends
  them in small groups and adds up the results: the same gradients, apart from rounding.
- A call that partly failed is retried without counting any group twice.
- Examples longer than what the Macs online have memory for (at least 2,048 tokens) are refused, saying which example and how long it is. They're never cut short. Tinker's cookbook cuts them itself with `max_length=2048`.
- `sample` writes up to 4,096 tokens per answer.
- Of sampling clients made without a name, the newest 8 work. An older one says so, instead of filling the host's disk.

### Models
- Tinker's names work: `Qwen/Qwen3-8B` trains `unsloth/Qwen3-8B-bnb-4bit`. The app says it's the 4-bit version.
- This version adds Qwen 3 0.6B, 1.7B, 4B and 8B. The full list and its rules are in [SPEC-models](SPEC-models.md).

### When something goes wrong

| What happens | What the script and the app see |
|---|---|
| No Mac can take it | An error with the reason for each Mac. No queue |
| A second run, or a form job is running | "One run at a time for now", with the name of the other one. A script that goes on from its own saved state replaces its own run |
| The connection drops for under 60 s | Nothing: calls are retried, and none counts twice |
| Longer, or the host unplugs or stops it | The run ends with the reason. The script can start again from its last saved state |
| The script ends or crashes | The run ends within 2 seconds: the gateway knows the script's process |
| The script goes silent, or its process can't be found | After 5 minutes without its heartbeat, the run ends. A new run that asks for the Mac ends it after 35 seconds already, so starting again is quick |
| The user's own Mac sleeps | That time doesn't count. After up to 30 minutes the run goes on; by then the host has freed its memory, and the run ends. Its saved states are still there |
| The SDK sends a call twice | It counts once: calls are told apart by their number |
| PostLab is quit | It asks first, as it does for a job |

When a run ends, the newest named sampler weights are copied to the user's Mac and the host's memory is freed. Its saved states
stay there for 24 hours; **Finish** deletes them sooner.

### In the app
- A run from code is on the **Jobs** page like any job, and opens itself when it starts. What its page shows is in [SPEC-dashboard](SPEC-dashboard.md).
- `forward` calls are drawn as held-out loss. Checks made with `compute_logprobs` can't be: the gateway can't tell which tokens count.
- A recipe with a loss of its own (Preferences) says what it was, and its held-out loss, with one call that isn't in the SDK: `POST /api/v1/postlab/report`. Otherwise the chart would show a number without meaning.
- A recipe's run is announced as soon as `launch()` has checked it, with another such call: `POST /api/v1/postlab/coming`. Its process still loads its libraries and your examples for
  some seconds, and the app shows it meanwhile. If it ends before it asks for a Mac, the same call says why. Not while another run is going, and not for Teacher, whose answers come
  first as a run of their own.
- **Stop** ends the run, and the script gets an error saying so.

## How it's built

```
python/src/postlab/gateway/
  __main__.py     → arguments, the app's commands on stdin, events on stdout
  api.py          → Tinker's routes and futures
  wire.py         → Tinker's protobuf ⇄ our types
  place.py        → one engine on some Mac: calls, retries, the result's download
  runs.py         → one run: its Mac, call order, batch cutting, how it ends
  journal.py      → a run's folder and its numbers
  proto/          → Tinker's message format, copied from tinker 0.43.0 (Apache-2.0, notice kept)
python/tests/gateway/
desktop/crates/core/src/gateway.rs   → runs the helper, answers it with a Mac, feeds Jobs
```

- **Storage:** the same job folder, `job.json` and `progress.jsonl` as today. New fields are optional, so old jobs still open.
- **Engine, six additions:** `lora_alpha`; starting weights by layer name; the logprobs of a given text for a saved adapter; ending a session but
  keeping its saved states; how long it computed; training long examples in little memory, and saying how many tokens fit at once.
- **`states-<run>.json`** in the job folder says where a run's saved states are, so a script can go on from them after PostLab was restarted.
- **A name for the whole run:** a script that gives `training_run_id` in its `user_metadata` goes on in the same job folder when it comes back with that name, and its
  charts continue. `steps`, `examples` and `step` (the ones done so far) there are shown too. Our own recipes do this ([SPEC-ready-runs](SPEC-ready-runs.md)).
  They also give an `attempt`, the same for as long as their process runs. After a failed call they start a new session, and by those two names the gateway knows that it's still the same run:
  nothing is shown as ended, and **Stop** counts between two tries too.
- **New dependency:** `protobuf`, in the app's runtime. In the tests only: `tinker-cookbook`.
- The form keeps working.

## Commands

```
(cd python && uv run --all-extras pytest tests/gateway -q)      # tiny model, no download
(cd python && uv run --all-extras pytest tests -q -m slow)      # with the real 0.6B
cargo test --manifest-path desktop/Cargo.toml --workspace
npm --prefix desktop test
```

## Testing

- **The real SDK, always:** every supported call goes through `tinker` 0.43.0 to a real engine with the tiny model.
- **Same maths:** a script gives the same losses through the gateway as directly on the engine; a batch of 32 cut up
  matches the uncut one within 1e-5 (float32); custom-loss gradients match plain autograd.
- **Every row of "When something goes wrong"** has a test, and so does each unsupported method.
- **Privacy:** wrong key, another `Host` header, a request from a web page.
- **Slow:** the cookbook's supervised loop with the real 0.6B.

## Success criteria

1. tinker-cookbook's supervised recipe with a Qwen 3 model runs on the friend's Mac, started from the user's Mac. Only the two
   settings, the model and the dataset are chosen; no code changes.
2. It's in the app within 2 seconds of starting, and each step within 1 second of the script knowing it.
3. With the cookbook's advised learning rate, held-out loss after 50 steps is lower than before training.
4. A 30-second network cut mid-run changes no loss.
5. The downloaded adapter loads in stock `peft` and gives the same tokens as the run's own `sample` at temperature 0.
6. The app's own fine-tune jobs train as before: same LoRA scale, and a held-out loss within what three different seeds gave before the change.

## Boundaries

- **Always:** require the key on every call; listen on `127.0.0.1` only; test against the exact `tinker` version we name.
- **Ask first:** supporting another `tinker` version or another loss; anything sent outside the Macs.
- **Never:** run a user's code on a host; write a key to arguments or logs; pass on the SDK's own usage reports, which are accepted and thrown away; log examples.

## Out of scope (deferred)

- Several runs at once, moving a run to another Mac, and keeping full saved states on the user's Mac: `movable-runs`.
- Splitting a model or sharing batches: their own modules.
- Comparing runs: with `movable-runs`.
- Custom metrics from the script and RL losses: `rl`. The `tinker` command line: `parity`.
