# Spec: shared-batches — V1

Status: **approved** 2026-12-30 ("implement the remaining specs"), built. Module id: `shared-batches` ([map](capability-map.md)). Builds on
[SPEC-movable-runs](SPEC-movable-runs.md). It's part of [Network](SPEC-network.md): the run that asks for a step doesn't know how many Macs did it.

## Objective

One run finishes sooner because several Macs each work through part of every batch. The script doesn't change, and neither does the
result.

This is for every kind of training: normal fine-tuning, and the training half of RL.

## When it helps

Every step, the Macs have to add up their gradients. **They do it in a ring:** each Mac passes pieces to the next one, all at the same time. So the
time hardly grows with the number of Macs, where sending everything through one Mac would grow with each:

| Qwen 3 4B, rank 32, full precision, 10 MB/s each way | 2 Macs | 5 Macs | 10 Macs | 20 Macs |
|---|---|---|---|---|
| In a ring | 25 s | 40 s | 45 s | 48 s |
| Through one Mac, for comparison | 50 s | 200 s | 450 s | 950 s |

For Qwen 3 8B it's about 1.5 times as long. Rank 8 takes a quarter. All of this is calculated, not measured.

- **Tinker scripts often send 128 examples per step,** and RL ones up to 2,048. On laptops that's minutes of work, and sharing should pay off. With 4 examples it never does.
- **PostLab decides per run, and how many Macs** ([SPEC-planner](SPEC-planner.md)): it starts at all only for a gain of at least 1.25 times against the
  best Mac alone, and each further Mac has to make the run end at least 10% sooner, by measured speeds. It never changes the batch size. Only Macs that would otherwise be idle are used. A waiting run gets a Mac first.
- A ring is as fast as its slowest connection, so a Mac with a slow one is left out if that's quicker for everyone.

## How it works

1. Network cuts a batch into small groups. The next one goes to whoever would be done first, so a faster Mac does more. Nobody sets the split.
2. At `optim_step`, the Macs add up their gradients in the ring and all end with the same sum. If the model is split too, the Macs that hold the same
   layers have a ring of their own.
3. Every Mac takes the same step. They compare a fingerprint of their weights; if chips rounded differently, all take the
   first Mac's.

- **Exact:** adding gradients gives the same sum as one Mac doing the whole batch, apart from rounding. Nothing is averaged late or left out.
- **Clipping and overflow** are handled as in `split-model`: on the sum, and for everyone at once.
- **A Mac that leaves** loses only its groups since the last step; the others do them again and close the ring without it. The run never stops for it.
- **A Mac that joins** gets the current state first, and counts from the next step.
- A slow Mac holding everyone up for 3 steps in a row is let go.
- Direct connections only, as for splitting.

## What you see

The run's page lists its Macs with their share of the work, and the speed against one Mac alone: "1.6× as fast as Apple M1 Pro alone",
from measurements, not an estimate.

## How it's built

On the user's Mac, in `network/`: `batches.py` cuts a batch and puts the results together again, `team.py` hands out the groups and tells the Macs the order of the ring, `plan.py` and `sharing.py` decide after every step
whether extra Macs are worth it, and `helping.py` finds them. On every Mac that trains: `engine/together.py` adds up the gradients in the ring, and `engine/mail.py` passes the pieces on, from Mac to Mac over iroh,
which [SPEC-connections](SPEC-connections.md) allows, for that run only.

## Testing

- 1, 2, 3, 5 and 8 engines, tiny model, float32: weights after 20 steps within 1e-5 of each other.
- One engine made 5 times slower, stopped mid-batch or mid-ring, or joining halfway: the same weights.
- Eight engines with slowed-down connections: the times follow the table above.
- A fingerprint that's wrong on purpose is noticed and repaired.
- **By hand:** Qwen 3 4B on all the real Macs we have, with batches of 4 and 128.

## Success criteria

1. A script with batches of 128 and Qwen 3 4B gets faster with each real Mac that PostLab adds, and is at least 1.25 times faster on two than on the
   faster one alone.
2. After 50 steps, held-out loss is within 1% of that one Mac's.
3. With batches of 4, PostLab uses one Mac by itself.
4. Any Mac leaving mid-batch costs less than one step.

## Boundaries

- **Always:** wait for every group before a step; show the measured gain.
- **Ask first:** anything that changes the maths to save traffic, such as rounding gradients or exchanging them every few steps.
- **Never:** share a run when it's slower than one Mac; take a Mac another run is waiting for.

## Out of scope (deferred)

Gradients in half the size (it changes the last digits; worth a test once this works).
