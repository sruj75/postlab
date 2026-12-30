# Capability map: 0.6 and after

Status: 0.6 (`gateway`, `models`, `dashboard`, `ready-runs` part 1) **approved** 2026-12-28; `movable-runs`, `rl`, `shared-batches`, `split-model`, `parity` and `planner` 2026-12-30 (plan: [plan-0.7](../tasks/plan-0.7.md)); the rest are drafts. `connections` was put into 0.6 on 2026-12-29 and approved the same day. `ready-runs`, the start page
and how own code connects were changed and approved again on 2026-12-29. Plan for the first step: [plan-0.6](../tasks/plan-0.6.md).

**Goal:** training like on Tinker or Modal, on the Macs of people who know each other. Researchers write the training; PostLab takes care of the
machines. **Recipes** are proven templates for everyday training: pick one, put in your data, start. Who needs more control goes on to **code**: the recipe's own, or their own from the
start. PostLab is the network behind both and the dashboard in front.

**No outside brand in the product** (app, commands, package, messages). These specs do name others, to say exactly what we're compatible with.

| Module id | Responsibility | Depends on | Spec | Status |
|---|---|---|---|---|
| `gateway` | The official Tinker SDK trains one run on one Mac, and the app shows it live | `engine`, `connections`, `desktop` | [SPEC-gateway](SPEC-gateway.md) | approved |
| `models` | Which models can be trained, under Tinker's own names | `engine`, `gateway` | [SPEC-models](SPEC-models.md) | approved |
| `dashboard` | The app as live telemetry of runs started from code | `gateway`, `desktop`; grows with every module | [SPEC-dashboard](SPEC-dashboard.md) | approved |
| `connections` | People connect with who they know, by link; PostLab uses their idle Macs by itself, and sees at once who's online. No server of ours | `network` | [SPEC-connections](SPEC-connections.md) | approved, in 0.6; replaces `networks` and 0.5's `group` |
| `rl` | All of Tinker's RL, spread over many Macs | `movable-runs` | [SPEC-rl](SPEC-rl.md) | approved 2026-12-30 |
| `ready-runs` | Recipes: one list of proven templates, and the way from a recipe to its code | `gateway`, later `rl` | [SPEC-ready-runs](SPEC-ready-runs.md) | part 1 approved |
| `movable-runs` | Several runs at once; a run carries on elsewhere when its Mac leaves | `connections` | [SPEC-movable-runs](SPEC-movable-runs.md) | approved 2026-12-30 |
| `parity` | The rest of the Tinker SDK, and the table of what works | `movable-runs`, `rl` | [SPEC-parity](SPEC-parity.md) | approved 2026-12-30 |
| `split-model` | One model across several Macs, each holding some of the layers | `movable-runs`, `models` | [SPEC-split-model](SPEC-split-model.md) | approved 2026-12-30 |
| `shared-batches` | One run made faster by Macs sharing each batch | `movable-runs` | [SPEC-shared-batches](SPEC-shared-batches.md) | approved 2026-12-30 |
| `planner` | For each Mac, which layers it holds: none, some or all. One choice for size and speed, by what's free now | `split-model`, `shared-batches`, `rl` | [SPEC-planner](SPEC-planner.md) | approved 2026-12-30 |

```
0.6: gateway + models ─▶ connections ─▶ after it: movable-runs ─▶ rl ─▶ shared-batches ─▶ split-model ─▶ parity ─▶ planner
   ├ ready-runs in two parts: recipes without RL with gateway, the others with rl
   ├ shared-models, full-training: after parity, each specified first
   ├ standing: once people wait for each other's Macs, specified first
   ├ dashboard: first pages with gateway, then grows with each module
   └ alongside: a rough 14B split between real Macs, which decides whether split-model goes ahead as written
```

## Many Macs, always

A person has up to 50 connections, each with one or more Macs, all different, coming and going. Nothing may be designed for two. There are four ways to use many, and people
never choose between them:

| Way | What each Mac does | Module |
|---|---|---|
| Many runs | One run each | `movable-runs` |
| Writing answers for RL | Some of the answers | `rl` |
| Sharing batches | Some of the examples of every step, for fine-tuning and RL alike | `shared-batches` |
| Splitting the model | Some of the layers | `split-model` |

**How PostLab divides them,** again whenever a Mac comes, goes or gets idle:
1. A run gets the Macs with which it ends soonest: often one, or several that share the batches, split the model, or both ([SPEC-planner](SPEC-planner.md)).
2. Runs that wait come before speeding up runs that already go.
3. Macs left over go where measured speeds say they save the most time. One that wouldn't help enough stays free.
4. They're given back as soon as somebody's run needs them.

Each person's PostLab decides this for their own runs, among their own connections' Macs, and each Mac decides whose turn it is on it. There's no central
planner that can fail. Macs of people who don't know each other work on one run only with a pass from the person whose run it is ([SPEC-connections](SPEC-connections.md)).

**Large data goes from Mac to Mac,** never all through one, so more Macs don't make the user's own connection the limit.

**Tested with many:** every module that uses several Macs has a test with 8 engines on one computer, of different speeds, coming and going. Real Macs
as many as we have.

After 0.6, each is a release of its own, and useful if we stop there. Each gets its plan only when the one before it works on
our real Macs, because what we measure there changes the next.

**One rule for all of them:** PostLab may change where and when the work runs, never the maths the script asked for.
Rounding between different chips is one exception, and the app says so. The loss `stable_reinforce` is the other: Tinker hasn't published
its whole formula, so we use an open version and name it.

Not planned: running people's own code on friends' Macs.

## Everything asked for, and where it is

| Asked for | Where |
|---|---|
| Use Tinker's own interface | `gateway`: `import postlab` for new code; `import tinker` scripts run too |
| Everything Tinker offers, RL included | `rl`, `parity` (its table names the few things that can't be done) |
| Recipes as templates for everyday training, battle-tested, in one list | `ready-runs` |
| The short shape of Modal's Dojo: model, data, recipe, launch | `ready-runs`; scripts written for it change only their import |
| ~~Tinker's nine cookbook recipes in the app~~ | Taken back by the user on 2026-12-28: they're examples. The methods behind them become our recipes; the scripts still run as own code |
| No other company's or product's name in PostLab | `ready-runs`, `gateway`, `dashboard`; a test looks for them |
| Start a run by asking a coding agent, as in Modal's introduction | `ready-runs` |
| Tinker's "Train at scale": futures, `forward_backward` and `optim_step` together, many calls at once, retries, save and resume | `gateway`; thousands of calls at once: `rl` |
| Tinker's "See every run": runs, live metrics, traces, controls, saved states, chat | `dashboard` for the pages, `parity` for the calls |
| Complete control like Modal's Spindle | `gateway`, `parity`; several runs on one loaded model: `shared-models`; all weights: `full-training` |
| More control: from a recipe on to its code, or straight to your own | `ready-runs` (`postlab recipes copy`), `gateway`; the start page offers both |
| PostLab does all the infrastructure and parallelism, unseen | "Many Macs, always", above |
| Many Macs, not two | The same; a test with 8 engines in every module that uses several |
| RL spread over many Macs, both halves | `rl` for writing answers, `shared-batches` for training |
| Models no single Mac can hold | `split-model` |
| Runs carry on when a Mac leaves | `movable-runs` |
| ~~Create a network, send one invite link, never mix~~ | Replaced by the user on 2026-12-29: connections instead of groups |
| Friends by link, and compute only from direct connections | `connections` |
| Your circles stay apart | `connections`: they never see each other, except Macs working on the same run |
| Macs find each other and who's idle by themselves, in real time and without a server of ours | `connections` |
| ~~Several networks at once~~ | Not needed any more: friends and a lab can both be connections |
| Encrypt it so the lender can't read it | Not possible on Macs; `connections` makes it hard: PostLab keeps examples in memory, never in a file on the lender's Mac |
| Log in with X or LinkedIn and bring connections over | Bringing them over: no, see `connections`. Login as a badge: later |
| Who lends more goes first, stars, a head start for newcomers | `standing` |
| The app as live telemetry, like an F1 dashboard | `dashboard` |
| Popular models from small up | `models` |
| Pre-training | `full-training`, for small models; useful general ones are out of reach |

**Not specified yet,** because they come after everything else: `shared-models`, `full-training`, `standing`. Each gets its spec before it's built.
