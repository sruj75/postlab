# Spec: parity — V1

Status: **approved** 2026-12-30 ("implement the remaining specs"), being built. Module id: `parity` ([map](capability-map-0.6.md)). Everything in the Tinker SDK that no other module covers, and
the one table that says what works.

## Objective

A Tinker user can look up any feature and see whether it works on PostLab. Whatever friends' Macs can do, it does.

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

## The whole of Tinker 0.43.0

| Tinker | On PostLab | Module |
|---|---|---|
| Training with `cross_entropy`, AdamW, custom losses, saved states | Yes | `gateway` |
| All RL losses, provenance, inflight sampling | Yes; `stable_reinforce` in an open version | `rl` |
| `sample` with many answers and calls at once, prompt and top-k probabilities | Yes | `rl` |
| Several target words per position (distillation) | Yes | here |
| `create_custom_loss`, the loss sent as a calculation | Yes, worked out on the user's Mac: same gradients, one more pass | here |
| List, find, label, copy, delete and expire saved states | Yes | here |
| Download, or bring in, an adapter | Yes, from and to the user's Mac | here |
| Sessions, projects, run names, `user_metadata`, traces | Yes, kept on the user's Mac | here |
| The cookbook's recipes | They run as own code, with models that fit. Not shown in the app: our own [recipes](SPEC-ready-runs.md) take their place | tested here |
| The cookbook's training loops, chat formats and benchmarks | Yes, unchanged: they run on the user's Mac | tested here |
| The cookbook's `weights`: download, join with the model, publish | Yes, if our adapter files read the same as Tinker's; tested here | here |
| Console: runs, live metrics, traces, session controls, saved states and the room they take, chat with a saved model | Yes, in the app | `dashboard` |
| Trying a saved model over the OpenAI and Anthropic interfaces | Yes, on localhost | here |
| The `tinker` command line | Yes, for the calls above | here |
| Long examples | 2,048 tokens on every Mac, more where memory allows | here |
| Publishing a checkpoint | To your connections, not to the world | later |
| Images and sound | Not yet: our models are text only | later |
| Dimuon | **Can't be done:** Thinking Machines hasn't published how it works | — |
| Models of a hundred billion parameters | **Can't be done** on laptops. See [SPEC-models](SPEC-models.md) | — |
| Billing, audit log, organisations | Not applicable: nothing is billed. The calls say so. Usage is shown as Mac hours | — |
| Permissions per project | A run and its saved states belong to one person; no projects ([SPEC-connections](SPEC-connections.md)) | `connections` |
| Tinker Serving, for products | Not planned: PostLab is for training | — |

**Dimuon:** a script that asks for it gets an error naming AdamW as the alternative. PostLab never swaps it quietly, since its learning
rate is 10–100 times higher.

## Compared with Modal's Training

| Modal | On PostLab |
|---|---|
| Dojo: pick a model, data and a recipe | The same shape, with recipes named by what they do: [SPEC-ready-runs](SPEC-ready-runs.md) |
| Spindle: your own code with the Tinker interface | The table above |
| Spindle: a saved model over the OpenAI interface | The table above |
| Spindle: several runs share one loaded model | `shared-models`, to be specified |
| Spindle: training all of a model's weights | `full-training`, to be specified; for small models only |
| Any code on any machine | No: friends' Macs only run PostLab's own code |

## Details that matter

- **Long examples:** each Mac works out from its memory how long an example it can train per model (measured on Qwen 3 0.6B up to 4,096 tokens), and keeps to it. A script is told the limit through
  `get_server_capabilities`; a longer example is refused, never cut.
- **Saved states** live on the user's Mac once `movable-runs` is there, so finding and labelling them needs no Mac to be online.
- **Trying a saved model** uses a connection's idle Mac, and gives it back after 5 minutes without a message.
- **Expiry** deletes on the user's Mac and on hosts. The default stays "keep".

## How it's built

`gateway/shelf.py` (saved states, sessions, labels; one SQLite file on the user's Mac), `gateway/chat.py` (the two chat interfaces), `gateway/trace.py` (a script's timeline). A loss made with `create_custom_loss` needs nothing of ours: the
SDK sends it only if the server asks for it, and else works it out on the user's Mac, so a loss is never run on somebody else's (found while building, 2026-12-30). The table for users is [docs/tinker-parity.md](../docs/tinker-parity.md), by call and by setting: each line names its test, and a test reads the page.

## Testing

- **A test goes through every public method of the SDK** and fails if one is neither supported nor on the refused list. So a new SDK
  version can't add something we don't notice.
- Each supported method against the real SDK and a tiny model. Each refused one gives its reason.
- `create_custom_loss`: same gradients as the same loss as a function, with one or several target words per position.
- The cookbook is our test of compatibility, not a feature: its scripts for the methods we offer are started with a small model.

## Shown the way Spindle shows it

The user, 2026-12-30: parity as in https://github.com/modal-labs/spindle, against https://github.com/thinking-machines-lab/tinker. Spindle has no licence, so nothing is copied from it. What it does, and we do too:

- **A Tinker script runs as it is.** Only the address and the key change. Tests use the real SDK, never our own client.
- **Versions of the SDK:** the oldest that we support, the one we name, and the newest. The newest may fail without stopping a release, but it's seen. Built: `scripts/tinker-versions.sh`. The oldest is 0.38 (November 2026): older ones load a saved state in another way, and are told to update.
- **Reference runs:** the same script on PostLab and on a plain trainer without PostLab, with the same data and settings; and on one Mac and on several. Kept with what's needed to do it again: commit, SDK, model, Macs, numbers of each step, and what it doesn't show. One seed isn't called parity.
- **Three numbers for each:** the loss or reward, the seconds of a step, and how far the log-probabilities of training and of writing are apart.
- **A saved state is proven,** not only saved: load it, do the same step again, compare.

## Success criteria

1. No SDK call hangs, or seems to work when it didn't.
2. The cookbook's recipes for chat, maths RL, preferences, distillation, prompt distillation and rubric run on a small model without code changes.
3. Everything marked "Yes" behaves the same whether a run uses one Mac or many.
4. The OpenAI Python package chats with a saved model by changing its address, key and model name.

## Boundaries

- **Always:** keep the table true for the version it names.
- **Ask first:** moving to a newer `tinker`; leaving out something listed as "Yes".
- **Never:** pretend support.
