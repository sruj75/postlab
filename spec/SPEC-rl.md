# Spec: rl — V1

Status: **approved** 2026-12-30 ("implement the remaining specs"), built. Module id: `rl` ([map](capability-map.md)). Builds on [SPEC-connections](SPEC-connections.md) and
[SPEC-movable-runs](SPEC-movable-runs.md). Replaces "only SFT". The script's calls and the losses are the [Gateway](SPEC-gateway.md)'s, who writes the answers is
[Network](SPEC-network.md)'s: a run asks for answers, and doesn't know who wrote them.

## Objective

RL scripts, such as [maths.py](../examples/maths.py) or your own, run with **both halves of RL spread over your connections' Macs**: writing answers, and
learning from them. However many Macs are idle, the script is the same. tinker-cookbook's RL scripts, unchanged, are how we test that.

## Why this suits many Macs

In RL much of the time goes into the model writing answers, and each answer is separate work. So Macs hardly have to talk:

```
            ┌────────────── new adapter, through your Mac ────────────────────┐
            │                                                                 ▼
  TRAIN: Mac A (+ B, C … with shared-batches)              WRITE: every idle Mac, A B C D E …
            ▲                                                                 │
            └── examples ◀── your script gives the rewards ◀── gateway ◀──────┘ text and probabilities,
                                                                                a few KB per answer
```

**Your reward code runs on your own Mac.** No code goes to a friend's.

## What we measured (2026-12-28, 8 GB M2, Qwen 3 0.6B in 4-bit)

| Writing answers | Tokens per second |
|---|---|
| Our engine today, one at a time | 23 |
| 4 at once | 70 |
| 16 at once | 142 |
| 32 at once | 206 |

As built (2026-12-30, the same Mac, tokens of up to 64 answers to 4 questions): one at a time 39, 16 at once 234 to 244, 32 at once 340, 64 at once 477.
What `stable_reinforce` needs recorded costs a tenth. With 16-bit numbers an answer's probabilities differ by up to 0.12 in the logarithm depending on what's written
next to it, so a long answer with the same seed can differ too. With 32 bits it's under 0.0001.

So writing in batches comes first: it's worth 9 Macs. By these numbers, the longest that writing the answers for one step can take
on that M2 alone:

| Questions × answers, 256 tokens each | One step |
|---|---|
| 128 × 16, the cookbook's default | 42 min |
| 16 × 8 | under 3 min |

Many answers end sooner. Bigger models are slower, and haven't been measured. **More Macs help directly.** Worked out for Macs all as fast as that M2,
with the cookbook's default sizes:

| Macs writing | 1 | 2 | 5 | 10 | 20 |
|---|---|---|---|---|---|
| Longest for one step | 42 min | 21 min | 8.5 min | 4.2 min | 2.1 min |

After writing comes training on those answers. With many writers that becomes the slow half, so it's spread too, by
[shared-batches](SPEC-shared-batches.md).

| Sending the new adapter to a Mac, rank 32, 16-bit | Direct, 4.3–10 MB/s | Through the free relay |
|---|---|---|
| Qwen 3 0.6B, 40 MB | 4–9 s | 12 min |
| Qwen 3 4B, 125 MB | 13–29 s | 36 min |

**As built:** the adapter comes to your Mac once, and goes from there to each helper. To ten Macs, a 4B takes 2 to 5 minutes that way, every step.

**Approved, and not built yet: passing it along.** Each Mac hands the adapter on while it's still receiving it. So ten Macs have it in about the time one needs.

Tried since (2027-01-02): two of GitHub's Macs wrote the answers of one run together. Not tried yet: 30 steps on GSM8K, and Macs in several homes.

## What a script can do

| Added | Note |
|---|---|
| Losses `importance_sampling`, `ppo`, `cispo`, `dro`, `gspo` | With Tinker's published formulas, defaults and settings |
| Loss `stable_reinforce` | The cookbook's default. See below |
| `sample` with many answers per call and many calls at once | Handed out in groups over all Macs in use |
| `record_stability_info`, `sequence_id`, provenance on examples | Checked as Tinker does: a wrong or expired one is refused |
| `save_weights_and_get_sampling_client(kind="inflight")` | New answers use the newest weights. One already being written is finished with its own |
| `compute_logprobs`, `topk_sample_logprobs`, `topk_prompt_logprobs` | Needed for DPO and distillation as well |

**`stable_reinforce`:** Tinker publishes its KL part (`kl_coeff` 0.01, `kl_estimator` "k1" or "k3"), and we use exactly that. It hasn't published the
rest. For that we use score centering ([Marek and Ryabinin, 2026](https://arxiv.org/abs/2609.20807)) in its plain form: REINFORCE, minus what any token
would have done on average, from the 32 most likely tokens recorded while the answer was written. Google's OpenRL (Apache 2.0) has it too, and ours
gives its numbers. OpenRL also weights by p/q as soon as a script sends the original probabilities, which the cookbook always does. Then the center
cancels to 0 and nothing is centered, so we don't do that (found 2026-12-30). The run's page says "PostLab's version of StableReinforce".

**`dro`** needs its `beta` in `loss_fn_config`, because Tinker's page names no default. `ppo` clips at 0.8 and 1.2, the "0.2" of that page.
**If you'd rather have only published formulas,** a script can choose any of the five others with one setting.

## Spreading the answers

- **The trainer** is picked as for any run ([SPEC-planner](SPEC-planner.md)). Every other idle Mac that can hold the model may write; its first download of the model
  happens in the background, and it joins when ready, at any point in the run.
- **While answers are written, the trainer writes too.** While it trains, the others can already write for the next step, if the script allows
  it, as the cookbook's asynchronous mode does.
- Macs take a new group of answers whenever they finish one, so a faster Mac does more.
- **A helper is used only if it saves time,** by measured speeds: writing its answers has to take longer than getting the adapter there. Over a
  relay that's rarely so.
- **A helper gives way at once** when anybody's run is waiting for a Mac. Only the trainer keeps its place.
- **Helpers of people who don't know each other** hand the adapter on once that's built, let in for this run only ([SPEC-connections](SPEC-connections.md)).
- A helper that leaves loses only its unfinished answers, which another Mac writes again. The script notices nothing.
- With one Mac, it does both in turn.
- With several RL runs at once, idle Macs go where they save the most time.
- An answer depends on the seed and its number, not on which Mac wrote it, apart from rounding between chips. The probabilities
  sent back are always from the Mac that wrote it, which is what these losses need.

## What you see

- **Per step, without any extra code:** answers written, their length, how many ended by themselves, tokens per second for each Mac,
  and time spent writing, sending and training.
- **The answers themselves:** question, answer, and how strongly it was rewarded or discouraged, read from what the script sends to train on.
- **The reward** is only known to the script. One line, `postlab.log(reward=…)`, puts it (or any number) on the page.
  `maths.py` does this.
- All of it stays on the user's Mac.

## How it's built

- `engine/losses.py`: each loss as one function. `engine/sampling.py`: many answers at once, the question worked through only once, as many as memory allows.
- **An engine session for writing only:** the model and one replaceable adapter, no optimizer.
- `network/answers.py`: hands out groups, collects them, repeats lost ones. `network/helping.py`: looks for a Mac that would help, and lets it go; `network/pick.py` has the rules.
- `gateway/recordings.py`: what was recorded while an answer was written, found again by its `sequence_id`. `runs/shown.py`: the answers that the page shows.

## Testing

- Every loss and its gradient against the published formula, worked out independently with autograd, and with changed settings.
- `stable_reinforce` against OpenRL's own numbers for the same input.
- Answers in batches have the same tokens as one at a time at temperature 0, and probabilities within 1e-4 (float32).
- 1, 3 and 8 engines with a tiny model, some slowed down, joining late or stopped halfway: the same set of answers for the same seed.
- Once it's built: passing the adapter along 8 engines, with one in the middle leaving.
- The adapter used for an answer is never older than the script was promised.
- **By hand:** a GSM8K run on all the real Macs we have.

## Success criteria

1. The cookbook's `rl_loop.py` runs with only the model and sizes chosen, its default loss included.
2. With Qwen 3 0.6B, 16 questions × 8 answers and 30 steps on GSM8K, the average reward of the last 5 steps is higher than of the first 5.
3. Writing answers in batches is at least 6 times as fast as today on the M2.
4. Every further Mac on a direct connection counts: the time for writing is at most 1.3 times what perfect sharing by speed would give. Checked with
   8 slowed-down engines on one computer, and with every real Mac we have.
5. The cookbook's on-policy distillation script finishes on a small model. (Learning from preferences doesn't need this module.)

## Boundaries

- **Always:** run rewards, tools and environments on the user's Mac; name the loss actually used.
- **Ask first:** changing a formula from Tinker's published one.
- **Never:** run a user's or the model's code on a host; quietly use another loss than the one asked for.

## Out of scope (deferred)

RL on a split model, which looks possible when many answers are written at once and is to be tried after `split-model`; one Mac writing for several people
at once; changing weights in the middle of an answer.
