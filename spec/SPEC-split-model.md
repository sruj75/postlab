# Spec: split-model — V1

Status: **approved** 2026-12-30 ("implement the remaining specs"), built. Module id: `split-model` ([map](capability-map.md)). Builds on
[SPEC-movable-runs](SPEC-movable-runs.md) and [SPEC-models](SPEC-models.md). It's part of [Network](SPEC-network.md), which is what the drawing below calls the gateway: the two are one program.

## Objective

`base_model="Qwen/Qwen3-14B"` trains although no Mac in the group can hold it: each one holds some of its layers. The script and the
page stay the same.

## Already shown to work (2026-12-26, throwaway code)

- The real Qwen 2.5 0.5B in 4-bit, cut in two on the M2's GPU: each half loaded only its own layers, and the gradients were
  **identical** to the whole model's. The model's few ordinary weights were in float16 for this; the engine has them in bfloat16 today.
- 1.84 MB crossed the cut for 512 tokens, forward and back.
- Our tunnel carries about 40 MB/s on one Mac, so the network will be the limit, not the tunnel.

Tried since with two of GitHub's Macs (2027-01-02): Qwen 3 1.7B, which neither had room for, trained with layers 1–16 on one and 15–28 on the other.

**Not known yet, and it decides this spec:** a real 14B on an 8 GB and a 16 GB Mac over Wi-Fi.

## First, a rough try on two real Macs, the fewest that hold a 14B

| Question | Go ahead if |
|---|---|
| Does its share fit in the 8 GB Mac, with everything else open? | 20 steps without swapping or a crash |
| How much of the time is spent computing? | At least half |
| Are the gradients right across two chips? | Within 0.1% of the same split on one Mac |

If memory fails, the smallest Mac for splitting becomes 16 GB, and 14B waits for a third Mac. If speed fails, this spec
is rewritten before any product code.

## How it works

```
gateway ──tokens──▶ Mac A: layers 1–9 ⇄ Mac B: 10–22 ⇄ Mac C: 23–31 ⇄ Mac D: 32–40, loss
   │                   numbers between layers go forward, gradients come back the same way
   └── order, saved copies, one decision for all (below)
```

- **Two, five or more Macs, each talking to its neighbours directly.** They let each other in for that run only ([SPEC-connections](SPEC-connections.md)). Through the
  user's Mac, everything would travel twice and all of it over one connection.
- **The gateway keeps the order and the saved copies,** as the coordinator does in Agora (2026), but doesn't carry the numbers. `network/keep.py` has the copies.
- **Used when the model fits no single free Mac, or when splitting ends the run sooner** ([SPEC-planner](SPEC-planner.md) decides). Layers are shared
  out by measured speed, within each one's memory. The fewest Macs that hold a model, by our memory rule:

| Model | Enough |
|---|---|
| Qwen 3 14B, 40 layers | 8 + 16 GB, or 3 × 8 GB |
| Qwen 3 32B, 64 layers | 3 × 16 GB (8 + 16 + 16 only just) |

- **More Macs than needed** can hold layers that another one has too, and share the work on them, if each makes the run end at least 10% sooner. Otherwise
  they stay free for other work.

- **Several small groups of examples are under way at once**, so one Mac works while another waits for the network. There's a limit, since each
  unfinished group takes memory on every Mac it has passed through.
- **The user's own Mac can hold a share.** It's never chosen for ordinary runs. The first time, the app asks: "This model needs your Mac
  too. It will be slow to use meanwhile."
- **Direct connections only.** One 2,048-token group of a 14B moves about 42 MB, or twice that if the numbers can't be sent in
  16 bits: seconds direct, 12 minutes or more through the free relay.
- Each Mac downloads only the part of the model it holds.

## The same maths as one big Mac

Three things would silently go wrong if each Mac acted alone, so the gateway does them for all:
1. **Gradient clipping** uses the size of the whole gradient: each Mac reports its part, then all get the same factor.
2. **A number overflow** on one Mac makes every Mac redo that group at the same lower scale.
3. **Optimizer steps and saved states** happen on all of them for the same step, or on none.

Starting weights already depend only on seed and layer name (`gateway`). The saved result is **one ordinary adapter** with the original
layer numbers.

## When a Mac leaves

The copy and the calls of `movable-runs`, for all parts of the same step. Another Mac takes the missing layers, or the
layers are shared out again; everyone returns to the last copy and repeats the calls. If the remaining Macs can't hold the model, the run waits.

## What you see

- The run's page lists its Macs: layers, memory, speed, connection, and which one the others are waiting for.
- Time per step is divided into computing and waiting for the network.
- It's said plainly: the Macs with the first and last layers see your examples, and one in between sees numbers from which a
  determined owner could guess at them.

## How it's built

- **Engine, a session for some of the layers:** forward and back through its layers; it keeps a group's intermediate results until they're used.
  The ordinary session stays as it is.
- `engine/part.py`: fetches and writes a small model file with only those layers. Renaming them while loading breaks the 4-bit loader (tried).
- `engine/together.py` and `engine/mail.py`: what the Macs of a run say and send to each other.
- `network/team.py`: order, groups under way, clipping, overflow. `network/ways.py`: which Macs a group goes through. `network/plan.py`: who holds which layers. `network/state_files.py`: one ordinary adapter
  from all the parts.

## Testing

- Split 2, 3, 5 and 8 ways, and in two at every possible cut, tiny model: gradients within 1e-5 of the whole one in float32; clipping, overflow and
  saved states each have a test that fails if a Mac acts alone.
- The real 0.6B in two engines on one Mac, against the same model unsplit. Stop either engine at any moment.
- **By hand:** 14B on the fewest real Macs that hold it, and on more.

## Success criteria

1. `chat.py --model Qwen/Qwen3-14B` trains on the user's 8 GB and the friend's 16 GB Mac over a direct connection.
2. After 50 steps, held-out loss is lower than before training, and the adapter loads in stock `peft`.
3. It reaches at least 50% of the Macs' combined computing speed.
4. One Mac leaving and coming back changes no loss by more than rounding.
5. A model that fits one Mac is split only if the run ends at least 1.25 times as fast as on the best one alone.

## Boundaries

- **Always:** measure before dividing layers; ask before using the user's own Mac.
- **Ask first:** sending numbers in fewer than 16 bits, which changes the result.
- **Never:** split over a relay; show a split run as trained if one part missed a step.

## Out of scope (deferred)

- **Writing text with a split model** (`sample`, the app's Try it, and so RL): the script is told so. Held-out checks do work. Writing many answers at once
  should make it bearable: for 64 answers a 14B sends about 0.7 MB between two Macs per word. To be tried once this works.
- Splitting one layer across Macs. Moving layers during a run is in [SPEC-planner](SPEC-planner.md).
