# Plan: 0.6, a recipe or your own code, on a friend's Mac

Source specs: [SPEC-gateway](../spec/SPEC-gateway.md), [SPEC-models](../spec/SPEC-models.md),
[SPEC-dashboard](../spec/SPEC-dashboard.md) first release,
[SPEC-ready-runs](../spec/SPEC-ready-runs.md) part 1,
[SPEC-connections](../spec/SPEC-connections.md) without its passes, order in
[capability-map-0.6](../spec/capability-map-0.6.md). Tasks: [todo-0.6.md](todo-0.6.md). Written 2026-12-28.

**Approved by the user on 2026-12-28; recipes changed and approved on 2026-12-29** (Phase 4 is new).
**Connections were put into 0.6 by the user on 2026-12-29** (Phase 5 is new). Approved the same day.

This is the first step, and the one the others stand on. It runs one script or fine-tuning recipe on one Mac. Whose Mac that can be is
decided by connections: one person asks, the other accepts. Many Macs for one run and RL each get their own plan after it.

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
                                                                                                    ▼
        N0 tries ─ N1 who's calling ─ N2 whose run ┐                                          Phase 5, after [B]
                   N3 cards ─ N4 mailboxes ────────┴ N5 ask, accept, end ─ N6 instead of the list ┬ N8 pages ─ N9 your other Macs ─ [N]
                   N7 mockup for you to see (any time before N8) ─────────────────────────────────┘                                  │
                                                             D1 docs ─ D2 real Macs ─ [C] ◀──────────────────────────────────────────┘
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

- **Connections come after Checkpoint B.** T9 and N2 both change the engine's sessions, and scripts and recipes should be known to work before the way to a Mac changes.
- **They come before the real Macs,** so the friends change over and test once, not twice.
- **The old list and pairing codes stay until N6,** which replaces both in one step. So there's always one working way to a Mac, and never two at release.
- **The new service gets its own name.** The old one keeps running for PostLab 0.5 until everybody has moved.

## Risks

| Risk | Impact | What we do |
|---|---|---|
| A call seems to work but does something else than on Tinker | High | A test over every public SDK method: supported, or refused with a reason (T3) |
| A batch of 128 fills a laptop's memory | High | T2 measures group sizes on the 8 GB M2 before choosing one |
| Bigger models are too slow, or don't fit | Med | M2 checks on the real Mac; what we can't check says "Not tested by us" |
| A web page on the user's Mac talks to the gateway | Med | T1: key, `Host` and `Origin` checks, each with a test |
| The app's own jobs change their results | Med | E1 leaves their LoRA scale alone; the pirate test compares losses |
| A run stops when the user's laptop sleeps, which Dojo users don't expect | Med | Said at `launch()` and on the page; the run saves every 10 minutes and carries on (R3) |
| A mistake lets a stranger reach somebody's Mac | High | The check is before the engine (N1) and again in it (N2), each with its own test; three people with real engines in [N] |
| Rust and Python don't agree on IDs and signatures | Med | N0 tries it before anything is built on it |
| Phase 5 makes 0.6 later | Med | Everything up to Checkpoint B works without it, so it could still go out alone if you decide that |
| After the update nobody is connected, so no runs until people have asked and accepted | Med | Setup shows the link at once; the friends are told before publishing (D2) |
| An app on 0.5 and one on 0.6 meet | Low | They no longer see each other: 0.6 leaves the old list |

## Not in this plan

RL recipes, and learning from a teacher word by word, come with the `rl` step. The rough 14B split needs the friend's Mac for an evening and blocks nothing here.
Building a DMG and publishing are asked for separately.

**This release still works with one Mac per run and one run at a time.** Many Macs and RL are the next releases, in the map's order.
So passes for Macs that don't know each other aren't built here. Stars, group links and login with X or LinkedIn come later, as SPEC-connections lists them.
Recipes that need RL are listed as "later".

## Phase 5b: Invite links and the welcome page

Source spec: [SPEC-invite-links](../spec/SPEC-invite-links.md). **Proposed 2026-12-29, waiting for a yes.** It changes what Phase 5 built, before Phase 6 tries it on real Macs.

```
L1 service: one message per invitation ─ L2 press and connected ─ L3 quick enough ┬ L4 the page ─ L5 the install ┐
                                                                                 ├ L6 Connections page ─────────┼ L8 the old way goes ─ [L] ─ L9 docs ─ D2
                                                          L7 the welcome page ───┴──────────────────────────────┘
```

**Decisions**
- **New beside old, then the old goes (L8).** So the app works after every step.
- **The message that asks stays.** An invitation only changes who answers it: your PostLab instead of you. Cards, stamps, disconnecting and your other Macs' lists aren't touched.
- **The service may change freely:** it has never been deployed.
- **The riskiest first:** that the service can't use an invitation, and that two people can't use the same one (L1, L2).

| Risk | Impact | What we do |
|---|---|---|
| Without a second yes, a mistake connects a stranger | High | L1 and L2 test a service that sees everything and tries; the check for strangers before the engine stays as it is |
| The browser doesn't hand the invitation over after installing | Med | L5 is tried in Safari and Chrome; otherwise they press the link again, which still works |
| A page in the browser at the first start annoys people who weren't invited | Low | Once ever, and it says it can be closed. It can be left out without touching the rest |
| Links that were made cost requests | Low | Every minute only while one is open; at most 20 open, but one look serves all of them |
