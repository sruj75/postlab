# Spec: network

Status: **approved** 2026-12-29 and 2026-12-30, as it is now 2027-01-02. Module id: `network` ([map](capability-map.md)). It makes many Macs look like one computer: it picks them, shares and splits the work,
gets help, and moves a run when a Mac leaves. [SPEC-runs](SPEC-runs.md) uses it. It doesn't know what Tinker is. Whose Macs there are is in [SPEC-connections](SPEC-connections.md), and how they're reached in
[SPEC-tunnel](SPEC-tunnel.md).

## Objective

A run uses whatever the user's connections' Macs can spare right now, for size and speed at once. Nobody chooses between splitting a model and sharing batches, and nobody sees that there was a choice. When a
Mac leaves, the script only notices that a call takes longer.

**What a run sees** is a `Computer` that never goes away: it begins, learns from a batch, takes a step, writes answers, saves and ends. An error gets out of it only if the script has to hear it: no Mac can do
it, or somebody stopped it. What its page has to know, Network says as it happens.

**Only Network picks.** The app says over stdin which Macs there are, each with its localhost address and what it says about itself, and says all of it again whenever something changes.

## What a Mac offers

Each Mac works that out by itself, and has **the last word**, also in the middle of a run. It says what it can give now, not what it is:

| | How it's known |
|---|---|
| **Memory** | What no app uses, looked at every 2 seconds, and never more than its owner's limit |
| **Owner** | Away: no keyboard or mouse for 5 minutes, nothing full-screen, no call. Others only hear "not available" |
| **Power** | On power, or allowed on battery |
| **Staying** | How often in the last 4 weeks it stayed free another hour at this time of the week. Only the chance leaves that Mac. Until it's known: 80% |
| **Helping** | Hours that it worked for others in the last 7 days |
| **On disk** | How much of which models |
| **Speed** | Tokens a second for each model, from real steps, the newest counting most. The user's own Mac remembers it. For a model it hasn't trained: worked out from those it has. Before anything is known: by its memory, never by its chip's name |
| **Links** | Bytes a second to the other Macs of a run, from real transfers, and remembered. Until then: 10 MB/s, downloads too |

Not known: heat.

## Which Mac a run gets

- **The one where it's over first:** the download of what's missing, the training at that Mac's speed, and what it costs if the Mac leaves. If it's nearly even (5%), the one that helped least lately.
- A Mac that helps another run is taken only if no other can. It makes way at once.
- **If a Mac refuses, the next one is asked.** If none is left, the reason is said for each.
- **If one could later, the run waits,** up to 24 hours. Of several that wait, the one that needs the most memory asks first.
- **If no Mac ever could, several together may** (below), and if they'd need the user's own Mac too, the app asks: "It will be slow to use meanwhile." It's never chosen for a run that works without it.
- **A model that would fit one Mac,** if its owner's apps needed less, is split too. One that's only busy is waited for.
- **Between people who wait,** a Mac that gets free goes to whoever used it least in the last 7 days, all their Macs counted together. Each Mac decides that itself, so nobody runs a queue. A run that's going isn't
  interrupted for it.
- **A script with two runs and one Mac** would wait forever. So a run without a call for 10 seconds lends its Mac to another run of the same script, and gets one again, with the same numbers, when it's called.
  If a script's process can't be found, its runs lend too: it may be the same script. Using two runs in turn is slow, since the model is loaded each time.

**Several at once:** a run that needs four Macs must not hold two and wait forever while another run holds the other two. All are asked at once, and each holds itself for 20 seconds. All said yes: it starts.
Otherwise all are let go, and after a random few seconds it plans again with what's there. A yes runs out by itself, so a PostLab that crashed blocks nobody.

## One decision: who holds which layers

A model is a stack of layers. For each Mac, `plan.py` decides which consecutive layers it holds: none, some, or all.

| If… | it's called |
|---|---|
| one Mac holds all | an ordinary run |
| several each hold all | sharing batches |
| each holds a part, and no part is held twice | splitting the model |
| each holds a part, and parts overlap | both at once |

```
Qwen 3 14B in 8 blocks, on four Macs
block      1    2    3    4    5    6    7    8
 8 GB   [ A ─── A ]
16 GB        [ D ─── D ─── D ]
 8 GB                        [ C ─── C ]
16 GB                             [ B ─── B ─── B ]
```

**In this order:** the model has to fit; the script's batch size is never changed, because it affects how well a model learns; then the run should be finished as early as possible:

```
loading what's missing + steps left × time per step + what's lost if somebody leaves
```

- **When somebody leaves** that the run can't do without, it costs 7 minutes: 2 until that Mac is given up, and 5 on average since the last copy. How often follows from its chance to stay: 80% an hour is once in
  4½ hours.
- **If one Mac can hold the model,** more are used only if the run ends at least **1.25 times** as fast. Once several do it, 1.1 is enough. Each further Mac has to make it end at least **10%** sooner, and one that
  takes part already 2%, so that it doesn't come and go. With small steps, that often leaves one.
- **Between plans within 5%:** the one where fewer layers depend on a single Mac, then the one with Macs that helped least lately.
- **Never through a relay,** except a run on one Mac.
- **Macs that wouldn't help stay free** for other runs. The run's page says why: "Another Mac wouldn't make it end 10% sooner."

**Where it comes from:** SWARM (2023) and Agora (2026) train this way over the internet. They average their copies only now and then, which changes the result. We train LoRA, whose gradients are small, so we
add them up exactly at every step.

## A step on several Macs

```
gateway ──tokens──▶ Mac A: layers 1–9 ⇄ Mac B: 10–22 ⇄ Mac C: 23–31 ⇄ Mac D: 32–40, loss
   │                   numbers between layers go forward, gradients come back the same way
   └── order, saved copies, one decision for all
```

- **A batch is cut into small groups** that fit in memory. Each goes from the first layer to the last and back. Where several Macs hold the same layers, the one that would be done first takes it. So nobody sets
  shares: all are done at about the same moment, and one twice as fast does twice the work.
- **Several groups are under way at once,** so that one Mac works while another waits for the network. There's a limit, since each takes memory on every Mac it has passed through.
- **A fast Mac may be worth waiting for.** The groups after it count that in, so a slower one that's free gets the first for which the wait would be too long. Simulated with 6 to 10 different Macs, a step takes
  16–28% less time than if all waited, and 10–15% more than if nobody ever had to.
- **Gradients are added up in a ring** by the Macs that hold the same layers: each passes pieces to the next, all at the same time. So the time hardly grows with their number. Calculated for Qwen 3 4B, rank 32,
  full precision, 10 MB/s each way (8B takes about 1.5 times as long, rank 8 a quarter):

  | | 2 Macs | 5 Macs | 10 Macs | 20 Macs |
  |---|---|---|---|---|
  | In a ring | 25 s | 40 s | 45 s | 48 s |
  | Through one Mac, for comparison | 50 s | 200 s | 450 s | 950 s |

- **Numbers go directly from Mac to Mac,** never through the user's. Each downloads only the part of the model it holds.

**The same maths as one big Mac.** Nothing is averaged late or left out, and these are done for all at once:
1. **Gradient clipping** uses the size of the whole gradient: each Mac says its part, then all get the same factor.
2. **A number overflow** on one Mac makes every Mac redo that group at the same lower scale.
3. **Steps and saved states** happen on all of them for the same step, or on none.
4. **Weights that several hold** have a fingerprint. If chips rounded differently, all take the first Mac's.

What's saved is **one ordinary adapter** with the original layer numbers.

**Writing with a split model:** not yet. Only a Mac that holds all of it writes answers, and the script is told so; held-out checks work. Writing many at once should make it bearable: for 64 answers a 14B sends
about 0.7 MB between two Macs per word.

**What people who lend can see,** said plainly: the Macs with the first and last layers see the examples, and one in between sees numbers from which a determined owner could guess at them.

## Answers

In RL much of the time goes into writing answers, and each is separate work. So every idle Mac that can hold the model may write.

```
            ┌──────────────────── the new adapter ─────────────────────────────┐
            │                                                                  ▼
  TRAIN: Mac A (+ B, C …)                                  WRITE: every idle Mac, A B C D E …
            ▲                                                                  │
            └── examples ◀── the script gives the rewards ◀── gateway ◀────────┘ text and probabilities, a few KB each
```

- Questions that come within a moment go together, up to 64 answers in a group of at most about 90 seconds. Each Mac takes a new group when it's done with one. One that has nothing left to do writes again what
  the slowest still owes.
- **While answers are written, the Mac that trains writes too.** While it trains, the others can already write for the next step, if the script allows it, as the cookbook's asynchronous mode does.
- **A helper is used only if it saves time:** with one more, each would still write for 4 seconds, and that takes longer than bringing the adapter there. Its first download of the model goes on in the background,
  and it joins whenever it's ready. With several RL runs, idle Macs go where they save the most time.
- **A helper gives way at once** when anybody's run wants that Mac. Its unfinished answers are written by another one.
- **The adapter** comes to the user's Mac once and goes from there to each helper. **Approved, and not built yet:** each Mac hands it on while it's still receiving it, so ten have it in about the time one needs.
  As it is, a 4B's takes 2 to 5 minutes to get to ten, every step.
- **An answer depends on its seed and its number,** not on which Mac wrote it, apart from rounding between chips. With 16-bit numbers its probabilities differ by up to 0.12 in the logarithm depending on what's
  written next to it, so a long answer with the same seed can differ too. With 32 bits it's under 0.0001. The probabilities sent back are always from the Mac that wrote it, which is what the losses need.

**Measured** (2026-12-30, 8 GB M2, Qwen 3 0.6B in 4-bit, up to 64 answers to 4 questions), in tokens per second: one at a time 39, 16 at once 234 to 244, 32 at once 340, 64 at once 477. What `stable_reinforce`
needs recorded costs a tenth. Bigger models haven't been measured.

| Sending an adapter to a Mac, rank 32, 16-bit | Direct, 4.3–10 MB/s | Through the free relay |
|---|---|---|
| Qwen 3 0.6B, 40 MB | 4–9 s | 12 min |
| Qwen 3 4B, 125 MB | 13–29 s | 36 min |

## Every kind of training

All of it is made of four kinds of work, so Network plans the work and never knows the method. A new method needs nothing new here.

| Work | How it spreads | What limits it |
|---|---|---|
| **Writing** answers (`sample`) | Easily: every answer is on its own | Memory; getting the new adapter to each Mac |
| **Scoring** (`forward`, probabilities) | Easily: like writing | Memory |
| **Learning** (`forward_backward`, `optim_step`) | By layers, as above | Adding up gradients at every step |
| **The script's own code**: rewards, tools, tests | Not at all: it stays on the user's Mac | That Mac |

## When things change

| When | What happens |
|---|---|
| Every group | The next goes to whoever would be done first, by the speed just seen |
| After every step | It plans again, if something changed. A Mac goes, or gets fewer layers, only if another plan was better three steps in a row |
| Once a minute, and before one is let go | Would that Mac make the run end at least 10% sooner with layers it hasn't loaded, counting the time to get them twice? Then it leaves between two steps, while the others go on, and is asked again like any idle one. Only if the others can do without it meanwhile |
| A Mac's owner is back, or it doesn't answer | Within 10 seconds it gets nothing more, and the memory is free. Its unfinished groups are done again |

- **Estimates are corrected** by how long the last steps really took. If they're off by over 25% three steps in a row, it plans again and trusts itself less: a further Mac then has to bring 20%, until three good
  steps in a row.
- A new Mac whose speed is only guessed never replaces one that's measured. One that got nothing to do in a step is taken to be 25% faster in the next, so that it gets another try.
- "N× as fast as this Mac alone" on the run's page compares with what that Mac took for a step while it was alone. In a team its groups are smaller, and slower.
- Planning takes about 0.1 s with 8 different Macs, and 0.7 s with 20 (M2).

## When a Mac leaves

If the others can still hold the model, they do its groups again and go on. If not, the run moves. The user's Mac keeps two things for each run: **a copy of its state,** the adapter and the optimizer's memory at an
exact step, and **every call since that copy,** in order. Another Mac gets the copy, then the calls again. That gives the same weights, whatever the script was doing.

1. For 2 minutes, wait for the same Mac. A closed lid or a change of Wi-Fi is usually over by then. Skipped if its owner stopped the run.
2. Then take another free one, or several, from the newest copy.
3. With no copy, start from the beginning: the same result, only later.
4. With no other Mac, wait for any, up to 24 hours.

If the user's own Mac sleeps, its runs wait and then go on. One whose Mac gave up on it after 30 minutes is brought back from its copy.

**A copy is made** in the background while training goes on, every 10 minutes, and only right after a step. None is made with less than 5 GB free on the user's disk. If it would take over 30 minutes, the app says
"Can't move: slow connection", and step 3 applies. Our own relay would change that. It costs money, so it's a separate decision.

| Model, rank 32 (rank 8: a quarter) | One copy | Direct, 4.3 MB/s | Direct, 10 MB/s | Through the free relay |
|---|---|---|---|---|
| Qwen 3 0.6B | 0.24 GB | 1 min | 25 s | 1.2 h |
| Qwen 3 4B | 0.75 GB | 3 min | 1.3 min | 3.6 h |
| Qwen 3 8B | 1.1 GB | 4.3 min | 1.8 min | 5.3 h |

Saved states come to the user's Mac the same way. The calls contain the examples: they stay there, readable only by that account, and are deleted when the run ends.

## Who's in charge

Each Mac decides what it offers and whose turn it is. The user's PostLab decides the plan for their runs, and which group goes where. Nothing central can fail or see anything.

**The weak spot:** the user's own Mac is in charge of their runs. While it sleeps, they wait.

## What a Mac costs or brings

**Identical gradients:** the real Qwen 2.5 0.5B in 4-bit, cut in two on the M2's GPU, gave the same ones as the whole model. 1.84 MB crossed the cut for 512 tokens, forward and back. One 2,048-token group of a
14B moves about 42 MB.

**Calculated and simulated, not on real Macs** (2026-12-29): one speed is measured, an M2 does 97 tokens a second on Qwen 3 1.7B. Assumed: bigger models are slower in proportion to size, 16 GB Macs are twice as
fast, every link carries 10 MB/s. Minutes for a step of 128 examples of 400 tokens, rank 32:

| Macs: | 8 + 16 GB | + 8 GB | + 16 GB | + 8 + 16 GB |
|---|---|---|---|---|
| Qwen 3 4B | 7.1 | 5.4 | 3.8 | 3.0 |
| Qwen 3 8B | 14.4 | 11.1 | 7.5 | 5.1 |
| Qwen 3 14B | 26.1 | 19.9 | 13.4 | 9.1 |

- **Small batches gain much less.** At 7 MB/s, on 2 × 8 and 2 × 16 GB, against the better of one Mac and only splitting: with 8 examples a step 1.0 to 1.1 times as fast, with 32 2.2 (14B: 1.3), with 128 2.7
  (14B: 1.5). 4B with 1,000 tokens a step stays on one Mac, whatever is there.
- **Links:** 14B on 4 Macs takes 13.4 min at 10 MB/s, 13.5 at 4 and 17.1 at 1, but 149 through the relay. Big models compute long for each number they send.
- **With ups and downs as in past jobs,** steps took 21–53% longer than planned.
- **An owner who comes back** and leaves a fifth of the speed: 14B on 4 Macs goes from 13.4 to about 50 min if nobody reacts, and to 16–20 if that Mac goes. So stopping for the owner costs a run little.
- **RL,** 128 answers of 256 tokens with Qwen 3 0.6B on 8 Macs like the M2: 490 s a step on one, 355 if only writing is spread, 80 if training is too.

**Not known, and it can change this spec:** real links between homes, whether free memory can be judged well enough, speeds of 4B and up, and how many Macs are really idle at once.

**Before a 14B is called possible,** a try on the fewest real Macs that hold it. Its share fits in the 8 GB Mac with everything else open: 20 steps without swapping or a crash; else the smallest Mac for
splitting becomes 16 GB. At least half the time is spent computing. And the gradients are within 0.1% of the same split on one Mac.

## How it's built

```
python/src/postlab/network/
  network.py      → which Macs there are, whose turn it is, and finding some for a run
  computer.py     → all the Macs of one run: what it asks for a step and for answers
  pick.py         → the rules: which Mac can do it, and where the run is over first
  speeds.py       → how fast each Mac and its links really were
  plan.py         → who holds which layers. One function without a network
  ways.py         → which Macs a group goes through, and how long a step takes that way
  sharing.py      → plans again after every step, and how good the estimates were
  team.py         → the Macs that do one step together
  batches.py      → a batch, cut into groups and put together again
  helping.py      → a Mac that helps a run, and the search for one
  answers.py      → hands out the answers, and writes again what's late
  moving.py       → copies, moving a run, and its saved states' way here
  keep.py         → a run's copy and the calls since, in its folder
  state_files.py  → a saved state in parts, and one adapter from them
  place.py        → one engine on some Mac: calls, retries, downloads
```

What the Macs do with each other is in the engine ([SPEC-engine](SPEC-engine.md)). `runs` uses nothing but what `network/__init__.py` offers, and `test_borders.py` checks it.

## Testing

- **The plan alone:** never worse than the best single Mac; the best one for up to 4 Macs against trying all; under 1 second for 20.
- **Real engines on one computer,** a tiny model in float32, 1, 2, 3, 5 and 8 of them, slowed down, joining late, stopped mid-batch or mid-ring: the same weights within 1e-5, whatever the plan was. Split at every
  possible cut. Clipping, overflow and saved states each have a test that fails if a Mac acts alone. A wrong fingerprint is noticed and repaired.
- **Each kind of training** on 1 and on 8 engines: fine-tuning, preferences, a teacher, RL with a reward, RL with a slow tool, and a method PostLab has never seen. All eight work, and the first is busy at most 40
  points more than the last: closer can't be shown there, since they share one processor.
- **Moving:** for each kind of call, the Mac is stopped just before, during and just after it. A copy cut off halfway, a full disk, a damaged copy (the one before is used), a new Mac that also disappears.
- **Answers:** the same set for the same seed with 1, 3 and 8 engines, and never with older weights than the script was promised. Once it's built: handing the adapter along 8, with one in the middle leaving.
- **People:** an owner who comes back in every phase of a step. Two people who want the same four Macs at the same moment, 1,000 times: never stuck. A Mac with a game, a call or a full memory never says it's free.
- **By hand, on all the real Macs we have:** one put to sleep mid-run; 4B with batches of 4 and 128; 8B; 14B on the fewest that hold it, and on more; a GSM8K run.

## Success criteria

No real Mac but this one has shown any of them yet, unless it says so.

**Moving**
1. Unplugging the friend's Mac from the network for good at step 30 of 100: the run finishes on another Mac, held-out loss within 1% of an undisturbed run. On the same chip, that difference is zero.
2. Copying in the background makes a step at most 10% slower.

**Together**

3. With 4 different real Macs, an 8B step is at least 1.4 times as fast as on the best one alone.
4. A script with batches of 128 and Qwen 3 4B gets faster with each real Mac that PostLab adds, and is at least 1.25 times faster on two than on the faster one alone. With batches of 4, PostLab uses one by itself.
5. After 50 steps, held-out loss is within 1% of one Mac's.
6. `chat.py --model Qwen/Qwen3-14B` trains on the user's 8 GB and the friend's 16 GB Mac over a direct connection. After 50 steps, held-out loss is lower than before, and the adapter loads in stock `peft`. It
   reaches at least 50% of the Macs' combined computing speed.
7. The Macs of a run are busy within 10 points of each other, and a step's time is within 25% of the estimate after the first 5 steps.
8. A Mac leaving costs less than one step if the batches are shared, and less than 2 minutes if the others can still hold the model. One that leaves and comes back changes no loss by more than rounding.
9. No Mac that took part swaps because of us, and its owner has it back within 10 seconds.
10. Nobody is asked anything about parallelism, anywhere.

**Answers**

11. In batches they're written at least 6 times as fast as one at a time. Shown on the M2: 12 times.
12. Every further Mac on a direct connection counts: the time for writing is at most 1.3 times what perfect sharing by speed would give. Checked with 8 slowed-down engines on one computer, and with every real Mac
    we have.

## Boundaries

- **Always:** let a Mac decide what it gives; ask before using the user's own; add gradients up exactly, and wait for every group before a step; finish writing a copy before relying on it, and keep the one before
  until then; say on the run's page which Macs work and why.
- **Ask first:** any change to the maths to save traffic, such as rounding gradients, exchanging them every few steps, or fewer than 16 bits between layers; going on while an owner is there; running or paying for
  our own relay.
- **Never:** share or split a run when it's slower than one Mac, or over a relay; take a Mac that somebody's run waits for; show a split run as trained if one part missed a step; decide by a chip's name; tell
  anyone that somebody is at their Mac; send one Mac's data to another except to move that run, or for Macs that work on it together.

## Out of scope

- Writing with a split model, and so RL on one. To be tried once splitting works on real Macs.
- Windows and Linux: offers for GPUs with their own memory, and the same result across kinds.
- Several runs on one loaded model (`shared-models`). All weights (`full-training`): with 0.6B, two Macs would exchange 2.4 GB a step, 4 minutes at 10 MB/s.
- One Mac that writes for several people at once. Gradients in half the size: it changes the last digits. Splitting one layer across Macs. Moving a healthy run to a faster Mac.
