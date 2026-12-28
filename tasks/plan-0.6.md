# Plan: 0.6, a recipe or your own code, on a friend's Mac

Source specs: [SPEC-gateway](../spec/SPEC-gateway.md), [SPEC-models](../spec/SPEC-models.md),
[SPEC-dashboard](../spec/SPEC-dashboard.md) first release,
[SPEC-ready-runs](../spec/SPEC-ready-runs.md) part 1, order in
[capability-map-0.6](../spec/capability-map-0.6.md). Tasks: [todo-0.6.md](todo-0.6.md). Written 2026-12-28.

**Approved by the user on 2026-12-28; recipes changed and approved on 2026-12-29** (Phase 4 is new).

This is the first step, and the one the others stand on. It runs one script or fine-tuning recipe on one Mac. Networks, many Macs and RL each get
their own plan after it.

```
E1 same numbers as Tinker ─┐
E2 text probabilities ─────┴─ T1 a script trains ─ T2 big batches ─ T3 save, resume, sample ─ [A] the cookbook, unchanged
                                                                                                │
        ┌───────────────────────────────────────────────────────────────────────────────────────┘
        P0 mockup for you to see (any time before T8)
        T4 asks for a Mac ─ T5 when things go wrong ─ T6 app runs it ─ T7 live in Jobs ─ T8, T9 pages ─ [B] the whole app
        M1 names (after T1) ─ M2 each model checked                                                 │
        R1–R4 runs, carrying on, chat, command line (after [A], M1)                                 │
        K1 our names ─ K2 own code ─ K3 your data ─ K4 Chat ┬ K5 Preferences ┬ K7 proven ─ T8       │
                                                            └ K6 Teacher ────┘                      │
                                                             D1 docs ─ D2 real Macs ─ [C] ◀─────────┘
```

## Decisions

- **The real `tinker` package is the test from the first day.** Every gateway test calls it, never our idea of its messages.
- **The gateway is our `httpx` client away from the engine,** as the recipes are. It resends with the same idempotency key, which the engine
  already understands, so nothing counts twice.
- **It must not know there's only one Mac.** A run asks for "a place to compute" and hands it small groups of examples. Today that's one engine; later
  steps put many Macs behind the same call. This is the one thing built with later in mind, since changing it afterwards would touch everything.
- **Jobs stay jobs.** The app follows a run through the same `progress.jsonl` lines as today, with a few optional fields, so the page, the list and Finish
  need no second path.
- **A number is Tinker's or it's refused.** Unknown fields and losses give an error, never a guess.
- **`compute_logprobs` uses the saved adapter it names.** The throwaway gateway used the run's current weights, which is wrong once training goes on.
- **Recipes are a client like any other:** they use `tinker` against the gateway, so there's one way for work to reach a Mac.
- **One loop per recipe,** which the recipe runs and `recipes copy` hands out. No second version beside it.
- **Every step is a commit** of its own, with its tests passing.
- **"Resume" is two things** and each has its own test: a new run from a checkpoint (fresh optimizer) and the same run after an interruption (everything kept).
- **Dojo's interface is checked against Dojo's package,** not against our reading of its docs.

## Risks

| Risk | Impact | What we do |
|---|---|---|
| A call seems to work but does something else than on Tinker | High | A test over every public SDK method: supported, or refused with a reason (T3) |
| A batch of 128 fills a laptop's memory | High | T2 measures group sizes on the 8 GB M2 before choosing one |
| Bigger models are too slow, or don't fit | Med | M2 checks on the real Mac; what we can't check says "Not tested by us" |
| A web page on the user's Mac talks to the gateway | Med | T1: key, `Host` and `Origin` checks, each with a test |
| The app's own jobs change their results | Med | E1 leaves their LoRA scale alone; the pirate test compares losses |
| A run stops when the user's laptop sleeps, which Dojo users don't expect | Med | Said at `launch()` and on the page; the run saves every 10 minutes and carries on (R3) |
| An app on 0.5 and one on 0.6 meet | Low | Picking already skips Macs with another version |

## Not in this plan

RL recipes, and learning from a teacher word by word, come with the `rl` step. The rough 14B split needs the friend's Mac for an evening and blocks nothing here.
Building a DMG and publishing are asked for separately.

**This release still works with one Mac per run and one run at a time.** Networks, many Macs and RL are the next releases, in the map's order.
Recipes that need RL are listed as "later".
