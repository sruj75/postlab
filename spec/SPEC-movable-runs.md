# Spec: movable-runs — V1

Status: **approved** 2026-12-30 ("implement the remaining specs"), built. Module id: `movable-runs` ([map](capability-map.md)). Builds on
[SPEC-gateway](SPEC-gateway.md) and [SPEC-connections](SPEC-connections.md). Several runs at once are kept by [Runs](SPEC-runs.md). Which Mac each gets, and moving it, is the work of
[Network](SPEC-network.md): a run itself never learns that its Mac changed.

## Objective

A researcher starts several runs, say one per learning rate. When a friend's Mac leaves, its run carries on somewhere else
with the same numbers. The script does nothing for this.

## Already shown to work (2026-12-26, throwaway code)

Two engines with a tiny model, one stopped before step 14. The run moved to the other and finished with **exactly** the
same losses, both from a saved state and from the very beginning. Both were on one computer. Not tried: two chips, a real model, a real link.

## Several runs

- Each run gets its own Mac. `create_lora_training_client` can be called many times, from one script or several.
- **When no Mac is free, the run waits.** The SDK keeps waiting by itself and shows the reason we give, Mac by Mac: "Studio: on battery".
  The SDK shows a reason only after 15 minutes; the app shows it at once.
- **Which Mac:** the free one where the run would be over first: the download of what's missing, the training at that Mac's own measured speed, and what it costs if that Mac leaves.
  If it's nearly even, the one that helped least lately. A Mac we haven't measured is judged by
  memory, never by the name of its chip. When several of your runs wait, the one needing the most memory goes first.
- **When several people wait,** a Mac that gets free goes to the person who has used that Mac least in the last 7 days, with all their Macs counted together. Each Mac decides
  this itself, so nobody has to run a queue. A run that's going isn't interrupted for it.
- **A run that needs several Macs** asks them all at once and takes all or none, so two runs never wait for each other ([SPEC-planner](SPEC-planner.md), 5).
- Speeds come from real steps (tokens per second for each model) and are remembered on the user's Mac.
- **A script with two runs and one Mac** would wait forever: one waits for a Mac while the other sits idle on it. So a run without a call for 10 seconds lends its Mac to
  another run of the same script, and gets one again, with the same numbers, when it's called. If a
  script's process can't be found, its runs lend too: it may be the same script. (Changed while building, 2026-12-30: the draft only said so in the app.) Using two
  runs in turn this way is slow, since the model is loaded each time.

## Moving a run

Network keeps two things on the user's Mac for each run:

- **A copy of its state:** the adapter and the optimizer's memory, at an exact step.
- **Every call since that copy**, in order.

A new Mac gets the copy, then the calls again. That gives the same weights, whatever the script was doing.

**When a Mac disappears:**
1. For 2 minutes, wait for the same Mac. A closed lid or a Wi-Fi change is usually over by then.
2. Then take another free one, or several, from the newest copy.
3. With no copy, start from the beginning on another Mac: the same result, only later.
4. With no other Mac, wait for any, up to 24 hours.

If the user's own Mac sleeps, the script sleeps with it, and all its runs wait and then go on; a run whose host gave up on it after
30 minutes is brought back from its copy. If a host's owner stopped the run, step 1 is skipped. The script sees none of this: its call just takes longer.

**How often a copy is made:** in the background, while training goes on, and every 10 minutes at most. None is made with less than 5 GB free on the user's disk.

| Model, rank 32 | One copy | Direct, 4.3 MB/s | Direct, 10 MB/s | Through the free relay |
|---|---|---|---|---|
| Qwen 3 0.6B | 0.24 GB | 1 min | 25 s | 1.2 h |
| Qwen 3 4B | 0.75 GB | 3 min | 1.3 min | 3.6 h |
| Qwen 3 8B | 1.1 GB | 4.3 min | 1.8 min | 5.3 h |

Rank 8 is a quarter of this. When a copy would take over 30 minutes, it's given up and tried again half an hour later: the app says "Can't move: slow
connection", and step 3 applies. Our own relay would change that; it's a separate decision, since it costs money.

**`save_state`** is copied to the user's Mac too, so a script can continue from it on any Mac, after any time.

## What you see

- **Jobs** shows all runs with their Mac, step and loss, and waiting ones with the reason.
- A run's page marks where it moved: "Moved to Apple M1 Pro at step 40, 6 steps done again". Steps done again don't appear twice.
- Between different chips it adds: "Tiny rounding differences are normal".

## How it's built

- `runs/runs.py` holds many runs. `network/network.py` knows whose turn it is, and when a quiet run lends its Mac.
- `network/moving.py` makes copies, brings them here and moves a run. `network/keep.py` has the copy and the calls since in the run's folder.
- **Engine:** its state can be downloaded (the resumable way adapters already are) and uploaded in pieces of 8 MB. An upload must be
  safetensors with exactly the names and shapes that model has, and counts toward the host's 24-hour cleanup.
- `network/pick.py` has the rules, and `network/speeds.py` the measured speeds. `engine/turns.py` decides between people.
- **App:** `jobs.rs` follows many runs instead of one.
- The calls contain the examples. They stay on the user's Mac, readable only by that account, and are deleted when the run ends.

## Testing

- For each kind of call, stop the Mac just before, during and just after it: the final weights are the same every time.
- Copy cut off halfway, a full disk, a damaged copy (the one before is used), a new Mac that also disappears.
- Twenty runs on 8 engines that come and go: all finish, never two on one Mac.
- **By hand:** all the real Macs we have, one put to sleep mid-run.

## Success criteria

1. Ten runs from one script finish on however many Macs are idle, with no change to a script that works on Tinker. Macs that join halfway are used.
2. Unplugging the friend's Mac from the network for good at step 30 of 100: the run finishes on another Mac, held-out loss within 1% of an
   undisturbed run.
3. On the same chip, that difference is zero.
4. Copying in the background makes a step at most 10% slower.
5. A script that crashed continues from its last `save_state` on a different Mac, a day later.

## Boundaries

- **Always:** finish writing a copy before relying on it; keep the previous one until then.
- **Ask first:** running or paying for our own relay.
- **Never:** lose or repeat a step without saying so; send one host's data to another except to move that run, or for Macs working on it together.

## Out of scope (deferred)

- Several runs sharing one Mac's model, which would suit sweeps of small models.
- Runs that survive quitting PostLab, moving a healthy run to a faster Mac.
