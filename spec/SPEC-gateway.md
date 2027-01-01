# Spec: gateway

Status: **approved** 2026-12-28, as it is now 2027-01-02. Module id: `gateway` ([map](capability-map.md)). It turns Tinker's calls into ours, and our answers into Tinker's. What a call
does is in [SPEC-runs](SPEC-runs.md), and which Macs do it in [SPEC-network](SPEC-network.md).

## Objective

A researcher runs their own training script. It trains on their connections' Macs, and PostLab shows it live. It's written for Tinker 0.43.0, and nothing in it changes:

```sh
postlab start my_sft.py                    # address and key are filled in
```

```
my_sft.py ─Tinker's API─▶ gateway ─▶ runs ─▶ network ─our HTTP API─▶ 127.0.0.1:p ══tunnel══▶ engine on another Mac
          localhost:8791              │         ▲
                     events for a page│         │which Macs are there
                                      └▶ the app┘
```

`python -m postlab.gateway` is one program with three parts, which the app keeps running while PostLab is open, window or not. It knows nothing about iroh: if it stops, no connection drops. And the
engine knows nothing about Tinker.

## Tinker-compatible

**A training script written for Tinker runs here, unchanged.** Something is built because a script needs it to train, not because Tinker has it. A user can look up every call and setting in
[a table](../docs/tinker-compatible.md): each line names its test, and a test reads the page.

**What we swap is only the server** (the user, 2026-12-31). Tinker is a client, the `tinker` library in a script, and a server that gets its calls. PostLab is another server: the same calls at the same
addresses, and replies in the same format. So a script runs as it is, with another `TINKER_BASE_URL` and `TINKER_API_KEY`. Spindle also has users own the infrastructure and pick GPUs. PostLab doesn't: it
chooses the Macs, and nobody is asked.

| The script decides, as on Tinker | PostLab decides, and it's never a setting |
|---|---|
| Data, prompts, rewards, the whole training loop | Which Macs, how many, and how the model and the batch are divided |
| Learning rate, LoRA rank, and the other settings of a call | The engine under it, and how much it does at once |
| A built-in loss, or one of its own | Which models there are, and how long an example may be |
| Temperature, most tokens, and the other sampling settings | Whose turn it is, and when a run moves. There are no prices |

What's on the left works exactly as on Tinker. What's on the right is shown on the run's page, for reading only.

**Anything else answers at once** with "PostLab doesn't support … yet", and never seems to have worked. Why some of it isn't there:

| Not on PostLab | Why |
|---|---|
| Copying a saved state, bringing in an adapter from elsewhere, listing sessions, projects and traces, chat for other programs | No training script of the cookbook needs it. The app shows each run, and **Try it** asks a saved model |
| Publishing a checkpoint | Perhaps later, to your connections and not to the world |
| Images and sound | Our models are text only, for now |
| The Dimuon optimizer | **Can't be done:** Thinking Machines hasn't published how it works. The error names AdamW. It's never swapped quietly, since its learning rate is 10–100 times higher |
| Models of a hundred billion parameters | **Can't be done** on laptops ([SPEC-models](SPEC-models.md)) |
| Billing, audit log, organisations, permissions per project | Nothing is billed, and a run belongs to one person. Usage is shown as Mac hours |
| Tinker Serving, for products | PostLab is for training |
| Any code on any machine, as Modal has it | Other people's Macs only run PostLab's own code |

Two that Modal's Spindle has are named in the [map](capability-map.md) and not specified yet: `shared-models`, several runs on one loaded model, and `full-training`, all of a small model's weights.

## Connecting code

- **Every script says `import tinker`:** the official package (Apache-2.0), which is installed with ours. `postlab` adds only what the SDK doesn't have: `postlab.log`.
- **`postlab start my_script.py`** sets the address and the key, and nobody copies them. The app writes them to a file in PostLab's folder that only this user can read, instead of the Keychain, which
  would ask for permission for every script. If both are set already, they come first. A key without an address is ignored, so a key for another service never comes here, nor ours to another address.
  The file opens only the gateway on this Mac. **New key…** replaces it.
- **Our scripts name the address,** `base_url=os.environ["TINKER_BASE_URL"]`. Without `postlab start` they stop at once. Without an address, the SDK would go to Tinker's own service, with the user's
  examples, if they have an account there.
- If port 8791 is taken, the page says so. PostLab doesn't quietly use another one, since scripts have this one written in.
- The SDK insists on `tinker://` at the front of a saved state's path, so own code sees that name there. The app's pages write `postlab://`, and the gateway takes both.
- **Versions of the SDK:** the oldest that we support, the one we name, and the newest, which may fail without stopping a release, but it's seen (`scripts/tinker-versions.sh`). The oldest is 0.38
  (November 2026): older ones load a saved state in another way, and are told to update.

## The same numbers as on Tinker

- **`lora_alpha` is 32,** not the engine's own 20 × rank. With ours, the learning rate that Tinker's cookbook advises for Qwen 3 (7.5e-4) ruins the model. Held-out loss, same data, rank 32, real Qwen 3
  0.6B in 4-bit on an 8 GB M2 (2026-12-26):

  | LoRA scale | Step 0 | Step 6 |
  |---|---|---|
  | 20 (the engine's own) | 2.79 | 5.02 |
  | 1 (Tinker's, as SkyRL reads it: alpha 32) | 2.79 | 0.56 |

- **Starting weights depend only on the seed and each layer's name.** Without a seed, one is picked and written down. So a run can start over anywhere, or be split across Macs, from the same weights.
- **An example that's too long is refused,** saying which one and how long it is. It's never cut short. The limit is what the Macs online have memory for, at least 2,048 tokens, and
  `get_server_capabilities` says it. Tinker's cookbook cuts examples itself with `max_length=2048`.
- `sample` writes up to 4,096 tokens per answer. Of sampling clients made without a name, the newest 8 work. An older one says so, instead of filling a Mac's disk.
- **`create_custom_loss`** needs nothing of ours: the SDK works it out on the user's Mac unless a server asks for it. So a user's loss never runs on somebody else's.
- **Models** go by Tinker's names: `Qwen/Qwen3-8B` trains `unsloth/Qwen3-8B-bnb-4bit`. The app says it's the 4-bit version.

## RL

- **All losses of Tinker:** `importance_sampling`, `ppo`, `cispo`, `dro` and `gspo` with its published formulas, defaults and settings. `ppo` clips at 0.8 and 1.2, the "0.2" of that page. `dro` needs its
  `beta` in `loss_fn_config`, because that page names no default.
- **`stable_reinforce`,** the cookbook's default, in an open version: Tinker publishes its KL part (`kl_coeff` 0.01, `kl_estimator` "k1" or "k3"), and we use exactly that, but not the rest. For that we use
  score centering ([Marek and Ryabinin, 2026](https://arxiv.org/abs/2609.20807)) in its plain form: REINFORCE, minus what any token would have done on average, from the 32 most likely tokens recorded
  while the answer was written. Google's OpenRL (Apache 2.0) has it too, and ours gives its numbers. OpenRL also weights by p/q as soon as a script sends the original probabilities, which the cookbook
  always does. Then the center cancels to 0 and nothing is centered, so we don't do that. The run's page says "PostLab's version of StableReinforce". Who would rather have only published formulas chooses
  another loss with one setting.
- **What's recorded for it** stays on the user's Mac, for 24 hours after it was last trained on, and up to 4 GB. The script names the answer behind each part of an example, and that's checked as Tinker
  does: a wrong or expired one is refused.
- **`save_weights_and_get_sampling_client(kind="inflight")`:** new answers use the newest weights. One that's being written is finished with its own.
- **Your reward code runs on your own Mac,** like the whole loop.

## Testing

- **The real SDK, always,** never our own client: every supported call goes through `tinker` 0.43.0 to a real engine with a tiny model, and each refused one gives its reason.
- **A test goes through every public method of the SDK** and fails if one is neither supported nor on the refused list. So a new version can't add something we don't notice.
- **Same maths:** a script gives the same losses through the gateway as directly on the engine, a batch of 32 cut up matches the uncut one within 1e-5 (float32), custom-loss gradients match plain
  autograd, with one or several target words per position.
- **The cookbook** is our test of compatibility, not a feature: its scripts for the methods we offer are started with a small model (`scripts/cookbook.sh`).
- **Reference runs:** the same script on PostLab and on a plain trainer without it, and on one Mac and on several. Kept with what's needed to do it again: commit, SDK, model, Macs, the numbers of each step,
  and what it doesn't show. One seed proves nothing yet. For each: the loss or reward, the seconds of a step, and how far the log-probabilities of training and of writing are apart.
- **A saved state is proven,** not only saved: load it, do the same step again, compare.
- **Privacy:** wrong key, another `Host` header, a request from a web page.

The way to show it is that of https://github.com/modal-labs/spindle. Spindle has no licence, so nothing is copied from it.

## Success criteria

1. tinker-cookbook's supervised script with a Qwen 3 model runs on the friend's Mac, started from the user's Mac. Only the two settings, the model and the dataset are chosen; no code changes.
2. It's in the app within 2 seconds of starting, and each step within 1 second of the script knowing it.
3. With the cookbook's advised learning rate, held-out loss after 50 steps is lower than before training.
4. A 30-second network cut mid-run changes no loss.
5. The downloaded adapter loads in stock `peft` and gives the same tokens as the run's own `sample` at temperature 0.
6. No SDK call hangs, or seems to work when it didn't.
7. The cookbook's scripts for chat, maths RL, preferences, distillation, prompt distillation and rubric run on a small model without code changes.
8. Everything marked "Yes" in the table behaves the same whether a run uses one Mac or many.
9. A script asks a saved model without training anything, and the Mac is given back.
10. The cookbook's `rl_loop.py` runs with only the model and sizes chosen, its default loss included.
11. With Qwen 3 0.6B, 16 questions × 8 answers and 30 steps on GSM8K, the average reward of the last 5 steps is higher than of the first 5.

Not shown yet on real Macs between two homes: 1 to 6. Nor 11, which takes this Mac for hours.

## Boundaries

- **Always:** require the key on every call; listen on `127.0.0.1` only; test against the exact `tinker` version we name; keep the table true for it; name the loss actually used; run rewards, tools and
  environments on the user's Mac.
- **Ask first:** supporting another `tinker` version or another loss; leaving out something listed as "Yes"; changing a formula from Tinker's published one; anything sent outside the Macs.
- **Never:** run a user's code, or the model's, on another person's Mac; quietly use another loss than the one asked for; write a key to arguments or logs; pass on the SDK's own usage reports, which are
  accepted and thrown away; log examples.

## Out of scope

Changing weights in the middle of an answer.
