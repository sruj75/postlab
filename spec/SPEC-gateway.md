# Spec: gateway — V1 (0.6)

Status: **approved** 2026-12-28. Module id: `gateway` ([map](capability-map.md)). Tech stack, code style and
everything not named here come from [SPEC-engine](SPEC-engine.md), [SPEC-tunnel](SPEC-tunnel.md)
and [SPEC-desktop](SPEC-desktop.md).

**Changed, approved 2026-12-31:** "Connecting code": every script says `import tinker`.

## Objective

A researcher runs their own training script. It trains on a friend's Mac, and PostLab shows it live. It's written
for Tinker 0.43.0, and nothing in it changes:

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
           events for the page│  │ which Macs are there
                              ▼  │
                             the app
```

- **`python -m postlab.gateway`** is a new helper the app keeps running while PostLab is open, window or not.
- It's separate from `postlab.link`: it knows nothing about iroh, and if it stops, no connection drops.
- **PostLab picks the Mac**, in `network/pick.py`. The app says over stdin which Macs are there, each with its localhost
  address, and again whenever that changes. A Mac that refuses before the first step is replaced by the next one.
- **The engine stays simple:** it doesn't know about Tinker's API.

## Behavior

### Connecting code
- **Every script says `import tinker`:** the official package (Apache-2.0), which is installed with ours. `postlab` adds only what the SDK doesn't have: `postlab.log`.
- The SDK insists on `tinker://` at the front of a saved state's path, so own code sees that name there. The app's pages write `postlab://`, and the gateway takes both.
- **`postlab start my_script.py`** sets the address and the key, `TINKER_BASE_URL` and `TINKER_API_KEY`, and nobody copies them. The app writes them to a file in PostLab's folder
  that only this user can read, instead of the Keychain, which would ask for permission for every script. If both are set already, they come first. A key without an address is ignored, so a key for
  another service never comes here, nor ours to another address. The file opens only the gateway on this Mac, and nobody else's. **New key…** replaces it.
- **Our scripts name the address,** `base_url=os.environ["TINKER_BASE_URL"]`. Without `postlab start` they stop at once. Without an address, the SDK would go to Tinker's own service, with the user's
  examples, if they have an account there.
- All pages are in [SPEC-dashboard](SPEC-dashboard.md).
- If port 8791 is taken, the page says so. It doesn't quietly use another one, since scripts have this one written in.

### What a script can do

Everything that training needs: "What of Tinker works", below. **Anything else answers at once** with "PostLab doesn't support … yet", and never seems to have worked.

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
| A second run | "One run at a time for now", with the name of the other one. A script that goes on from its own saved state replaces its own run |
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
- **Numbers of your own,** such as a reward: `postlab.log(reward=0.4)` puts them on the page, at the last step. It uses one call that isn't in the SDK, `POST /api/v1/postlab/report`.
- **Stop** ends the run, and the script gets an error saying so.

## Tinker-compatible

**A training script written for Tinker runs here, unchanged.** Something is built because a script needs it to train, not because Tinker has it. A user can look up every call and setting in
[a table](../docs/tinker-compatible.md): each line names its test, and a test reads the page.

**What we swap is only the server** (the user, 2026-12-31). Tinker is a client, the `tinker` library in a script, and a server that gets its calls. PostLab is another server: the same calls at the same
addresses, and replies in the same format. So a script runs as it is, with another `TINKER_BASE_URL` and `TINKER_API_KEY`. The server is PostLab's gateway on the user's own Mac, and behind it their
connections' Macs train together. Spindle also has users own the infrastructure and pick GPUs. PostLab doesn't: it chooses the Macs, and nobody is asked.

| The script decides, as on Tinker | PostLab decides, and it's never a setting |
|---|---|
| Data, prompts, rewards, the whole training loop | Which Macs, how many, and how the model and the batch are divided |
| Learning rate, LoRA rank, and the other settings of a call | The engine under it, and how much it does at once |
| A built-in loss, or one of its own | Which models there are, and how long an example may be |
| Temperature, most tokens, and the other sampling settings | Whose turn it is, and when a run moves. There are no prices |

What's on the left works exactly as on Tinker. What's on the right is shown on the run's page, for reading only.

### What of Tinker works

| Tinker | On PostLab |
|---|---|
| Training with `cross_entropy`, AdamW, custom losses, saved states | Yes |
| All RL losses, provenance, inflight sampling | Yes; `stable_reinforce` in an open version |
| `sample` with many answers and calls at once, prompt and top-k probabilities | Yes |
| Several target words per position (distillation) | Yes |
| `create_custom_loss`, the loss sent as a calculation | Yes, worked out on the user's Mac: same gradients, one more pass |
| List, find, label, delete and expire saved states | Yes |
| Download an adapter | Yes, from the user's Mac |
| Copy a saved state, or bring in an adapter from elsewhere | No: no training script needs it. It says so |
| Run names, `user_metadata` | Yes, kept on the user's Mac |
| Listing sessions, projects, traces | No: the app shows each run and where its time goes. Naming a project changes nothing |
| The cookbook's own scripts | They run as own code, with models that fit. Not shown in the app: its two [examples](../examples) are ours |
| The cookbook's training loops, chat formats and benchmarks | Yes, unchanged: they run on the user's Mac |
| The cookbook's `weights`: download, join with the model, publish | Yes |
| Console: runs, live metrics, saved states and the room they take, trying a saved model | Yes, in the app |
| Trying a saved model over the OpenAI and Anthropic interfaces | No: `sample` does it, and the app's **Try it** |
| The `tinker` command line | Yes, for the calls above |
| Long examples | 2,048 tokens on every Mac, more where memory allows |
| Publishing a checkpoint | No: it says so. Perhaps later, to your connections and not to the world |
| Images and sound | Not yet: our models are text only |
| Dimuon | **Can't be done:** Thinking Machines hasn't published how it works |
| Models of a hundred billion parameters | **Can't be done** on laptops. See [SPEC-models](SPEC-models.md) |
| Billing, audit log, organisations | Not applicable: nothing is billed. The calls say so. Usage is shown as Mac hours |
| Permissions per project | A run and its saved states belong to one person; no projects ([SPEC-connections](SPEC-connections.md)) |
| Tinker Serving, for products | Not planned: PostLab is for training |

**Dimuon:** a script that asks for it gets an error naming AdamW as the alternative. PostLab never swaps it quietly, since its learning
rate is 10–100 times higher.

### Compared with Modal's Training

| Modal | On PostLab |
|---|---|
| Spindle: your own code with the Tinker interface | The table above |
| Spindle: a saved model over the OpenAI interface | No, see the table above |
| Spindle: several runs share one loaded model | `shared-models`, to be specified |
| Spindle: training all of a model's weights | `full-training`, to be specified; for small models only |
| Any code on any machine | No: friends' Macs only run PostLab's own code |

### Details that matter

- **Long examples:** each Mac works out from its memory how long an example it can train per model (measured on Qwen 3 0.6B up to 4,096 tokens), and keeps to it. A script is told the limit through
  `get_server_capabilities`; a longer example is refused, never cut.
- **Saved states** live on the user's Mac ([SPEC-movable-runs](SPEC-movable-runs.md)), so finding and labelling them needs no Mac to be online.
- **Trying a saved model** uses a connection's idle Mac, and gives it back after 5 minutes without a question.
- **Expiry** deletes on the user's Mac and on hosts. The default stays "keep".

- **A loss made with `create_custom_loss`** needs nothing of ours: the SDK sends it only if the server asks for it, and else works it out on the user's Mac. So a loss is never run on somebody else's.

### How it's shown

As https://github.com/modal-labs/spindle does it. Spindle has no licence, so nothing is copied from it. What it does, and we do too:

- **A Tinker script runs as it is.** Only the address and the key change. Tests use the real SDK, never our own client.
- **Versions of the SDK:** the oldest that we support, the one we name, and the newest. The newest may fail without stopping a release, but it's seen. Built: `scripts/tinker-versions.sh`. The oldest is 0.38 (November 2026): older ones load a saved state in another way, and are told to update.
- **Reference runs:** the same script on PostLab and on a plain trainer without PostLab, with the same data and settings; and on one Mac and on several. Kept with what's needed to do it again: commit, SDK, model, Macs, numbers of each step, and what it doesn't show. One seed proves nothing yet.
- **Three numbers for each:** the loss or reward, the seconds of a step, and how far the log-probabilities of training and of writing are apart.
- **A saved state is proven,** not only saved: load it, do the same step again, compare.

## How it's built

```
python/src/postlab/gateway/
  __main__.py     → arguments, the app's commands on stdin, events on stdout
  api.py          → Tinker's routes and futures
  wire.py         → Tinker's protobuf ⇄ our types
  proto/          → Tinker's message format, copied from tinker 0.43.0 (Apache-2.0, notice kept)
python/src/postlab/runs/
  runs.py         → all runs: which script each belongs to, and how it ends
  run.py          → one run: its saved states, its numbers, and what its page shows
  shelf.py        → saved states and their labels, in one SQLite file on the user's Mac
  journal.py      → a run's folder and its numbers
python/src/postlab/network/
  network.py      → which Macs are there, whose turn it is, and finding one for a run
  computer.py     → all the Macs of one run: what it asks for a step and for answers
  moving.py       → what a run needs to go on at another Mac, and its saved states' way here
  helping.py      → a Mac that helps a run, and the search for one
  pick.py         → the rules: which Mac can do it, and which is the fastest
  speeds.py       → how fast each Mac really was
  place.py        → one engine on some Mac: calls, retries, the result's download
  team.py         → several Macs that do one step together
  sharing.py      → who joins a run, and with how much
  answers.py      → several Macs that write answers
python/tests/gateway/
desktop/crates/core/src/gateway.rs   → runs the helper, tells it which Macs are there, feeds Jobs
```

- **Storage:** the same job folder, `job.json` and `progress.jsonl` as today. New fields are optional, so old jobs still open.
- **Engine, six additions:** `lora_alpha`; starting weights by layer name; the logprobs of a given text for a saved adapter; ending a session but
  keeping its saved states; how long it computed; training long examples in little memory, and saying how many tokens fit at once.
- **`states-<run>.json`** in the job folder says where a run's saved states are, so a script can go on from them after PostLab was restarted.
- **How far it is:** a script can give `steps`, `examples` and `step` (the ones done before) in its `user_metadata`, with the run or with its client. Then its page has "Step 5 of 12", the time left and a count that
  goes on, and PostLab knows whether another Mac is still worth it. A script that comes back from a saved state is a new run on the page, which begins at `step`.
- **New dependency:** `protobuf`, in the app's runtime. In the tests only: `tinker-cookbook`.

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
- **Every row of "When something goes wrong"** has a test.
- **A test goes through every public method of the SDK** and fails if one is neither supported nor on the refused list. So a new SDK
  version can't add something we don't notice.
- Each supported method against the real SDK and a tiny model. Each refused one gives its reason.
- `create_custom_loss`: same gradients as the same loss as a function, with one or several target words per position.
- The cookbook is our test of compatibility, not a feature: its scripts for the methods we offer are started with a small model.
- **Privacy:** wrong key, another `Host` header, a request from a web page.
- **Slow:** the cookbook's supervised loop with the real 0.6B.

## Success criteria

1. tinker-cookbook's supervised script with a Qwen 3 model runs on the friend's Mac, started from the user's Mac. Only the two
   settings, the model and the dataset are chosen; no code changes.
2. It's in the app within 2 seconds of starting, and each step within 1 second of the script knowing it.
3. With the cookbook's advised learning rate, held-out loss after 50 steps is lower than before training.
4. A 30-second network cut mid-run changes no loss.
5. The downloaded adapter loads in stock `peft` and gives the same tokens as the run's own `sample` at temperature 0.
6. No SDK call hangs, or seems to work when it didn't.
7. The cookbook's scripts for chat, maths RL, preferences, distillation, prompt distillation and rubric run on a small model without code changes.
8. Everything marked "Yes" behaves the same whether a run uses one Mac or many.
9. A script asks a saved model without training anything, and the Mac is given back.

## Boundaries

- **Always:** require the key on every call; listen on `127.0.0.1` only; test against the exact `tinker` version we name; keep the table true for it.
- **Ask first:** supporting another `tinker` version or another loss; leaving out something listed as "Yes"; anything sent outside the Macs.
- **Never:** run a user's code on a host; write a key to arguments or logs; pass on the SDK's own usage reports, which are accepted and thrown away; log examples.

## Out of scope (deferred)

- Several runs at once, moving a run to another Mac, and keeping full saved states on the user's Mac: `movable-runs`.
- Splitting a model or sharing batches: their own modules.
- Comparing runs: with `movable-runs`.
- Custom metrics from the script and RL losses: `rl`.
