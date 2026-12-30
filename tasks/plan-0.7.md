# Plan: the modules after 0.6

Approved 2026-12-30: "implement the remaining specs". Specs: [movable-runs](../spec/SPEC-movable-runs.md), [rl](../spec/SPEC-rl.md),
[shared-batches](../spec/SPEC-shared-batches.md), [split-model](../spec/SPEC-split-model.md), [parity](../spec/SPEC-parity.md).
The same day also [planner](../spec/SPEC-planner.md): "i approve them for the same 0.7".
Nothing is published, put online or sent to other people's Macs without a yes of its own.

## Order

```
A movable-runs ─▶ B rl (losses, answers, helpers) ─▶ C a team of Macs: sharing and splitting ─▶ D parity ─▶ E planner
```

Each step ends with its tests passing, the whole fast suite passing, and a commit. One-Mac tests run here. What needs several Macs runs on
three of GitHub's ([cloud-macs](../docs/cloud-macs.md)).

## Choices made here

- **Sharing and splitting are one thing** (the user, 2026-12-29: "one single hybrid strategy"). For each Mac, PostLab decides which layers in a row it holds: none, some or all. One Mac with all
  of them is an ordinary run; several with all share batches; parts split the model; parts that overlap do both. So there's one session kind, one ring and one planner, not two features.
- **The planner is one function without a network:** what each Mac can hold, its measured speed and its links go in; who holds what comes out.
- **The batch size is given, never changed** (from the research on 2026-12-29). First the model has to fit, then the script's batch is kept, then comes speed. Macs that wouldn't help are left
  free, and the run's page says when a batch is too small for more to help. A run times a few groups before it settles, and a split model has a limit on unfinished groups, since each takes memory on every Mac.
- **The gateway stays in charge of a run,** the engines never decide anything. Large data (gradients, numbers between layers, adapters) goes from Mac to Mac.
- **Mac to Mac, when the two aren't connected:** the run's owner tells each of them who the others are (changed 12-30, it was a signed pass). Built with C, the first that needs it.

## What the planner adds to C

C already holds layers in parts and copies, hands each group to whoever is done first, and compares its choice with what happened. E adds what decides **who** takes part:

| | Until now | With E |
|---|---|---|
| Model fits one Mac | Small Macs sit out | They hold a part and make it faster |
| Memory | 75% of all there is | What's free now, without pushing the owner's apps out |
| The owner | Not looked at | Back at the keyboard: their Mac stops within 10 seconds |
| Choice | Fits, then the fastest | The earliest finish, with links, downloads and the chance that a Mac stays |
| Two runs that want the same Macs | One after another | Each Mac holds itself for 20 seconds, so nobody is stuck |
| During a run | Macs join and leave | One Mac can also move to other layers |

## What decides if C goes on as written

The spec asks for a rough try of a 14B on an 8 GB and a 16 GB Mac over Wi-Fi first. That needs real Macs. Until then C is proven with tiny models in 8 engines and the real 0.6B in two, and
its criteria for real Macs stay open.
