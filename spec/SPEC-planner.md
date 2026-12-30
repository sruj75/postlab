# Spec: planner — V1

Status: **approved** 2026-12-30 ("i approve them for the same 0.7"), tasks E1–E6 of [todo-0.7](../tasks/todo-0.7.md). Written 2026-12-29. Module id: `planner` ([map](capability-map-0.6.md)). Builds on
[SPEC-connections](SPEC-connections.md) and [SPEC-movable-runs](SPEC-movable-runs.md). It would replace the choice of Macs in
[SPEC-shared-batches](SPEC-shared-batches.md) and [SPEC-split-model](SPEC-split-model.md); how those two move numbers between Macs stays.

## Objective

A run uses whatever your connections' laptops can spare right now, for size and speed at once. Nobody chooses between "split the model" and "share the batches", and nobody
sees that there was a choice. "Laptop" here means Mac now, Windows and Linux later.

## The idea: one decision

A model is a stack of layers. **For each laptop, PostLab decides which consecutive layers it holds: none, some, or all.** That covers everything:

| If… | it's what we called |
|---|---|
| one laptop holds all | an ordinary run |
| several each hold all | sharing batches |
| each holds a part, and no part is held twice | splitting the model |
| each holds a part, and parts overlap | both at once |

```
Qwen 3 14B in 8 blocks, on four laptops (from the trial below)
block      1    2    3    4    5    6    7    8
 8 GB   [ A ─── A ]
16 GB        [ D ─── D ─── D ]
 8 GB                        [ C ─── C ]
16 GB                             [ B ─── B ─── B ]
```

Every small group of examples goes from the first block to the last and back. Where two laptops hold the same block, the one that would be done first takes it. After each step, the
laptops that hold the same block add up their gradients, in a ring for that block. The sum is the same as on one big machine, apart from rounding.

**Where it comes from:** SWARM (2023) and Agora (2026) train this way over the internet, with several machines for each part of the model. We differ in one thing: they average their copies
only now and then, which changes the result. We train LoRA, whose gradients are small, so we can add them up exactly at every step.

## What it has to know

Speed and size are what we want. These decide what's possible:

| | Why it matters | Today |
|---|---|---|
| 1. Memory that's free now | A Mac that swaps is many times slower | 75% of all memory, whatever is open |
| 2. Whether its owner is using it | One slow laptop holds up all the others | Not looked at |
| 3. Its speed on this model, lately | The same chip varies widely with heat and other apps | Measured, not used for choosing |
| 4. Upload speed, and direct or not | Home uploads are the narrowest part; the free relay (0.06 MB/s) is about 160 times slower than a direct 10 MB/s | Shown, not used |
| 5. How long it tends to stay | A lid closes; everyone's evenings are at the same time | Not known |
| 6. Work in one step | With small steps, more laptops make it slower | Not used |
| 7. Whether it has the model already | A 14B is a 9 GB download | Not known |
| 8. Power, battery, heat | It's somebody's laptop | Power and battery yes, heat no |
| 9. Who else is waiting | One person must not take everything | First come, first served |
| 10. Kind of GPU | A Windows laptop's GPU has its own, smaller memory | Mac only |

## 1. What a laptop offers

Each laptop works out its own offer, and only it can. It answers with what it can give **now**, not with what it is:

- **Memory:** what's free without pushing its owner's apps out, and never more than their limit. On a GPU with its own memory, that memory.
- **Owner:** *away* (no keyboard or mouse for 5 minutes, nothing full-screen, no call), or *here*.
- **Speed:** tokens per second for each model it has trained, from real steps, newest counting most. For a model it hasn't: worked out from those. For a new laptop: a
  20-second test.
- **Links:** speed up and down to each laptop of the run, and direct or not. Measured on real transfers.
- **Staying:** how often in the last 4 weeks it stayed another hour at this time of the week. It stays on that laptop; only the resulting chance is sent.
- **On disk:** which layers of which models.

"Idle" then means: lent out, owner away, on power or allowed on battery, cool, memory to spare. **The laptop has the last word**, also in the middle of a run.

## 2. Choosing

For every way to share out the layers, PostLab estimates when the run would be **finished**:

```
loading what's missing + steps left × time per step + what's lost if somebody leaves
```

Time per step = work ÷ what the laptops do together with their links + adding up the gradients. The first part is a small linear program, as in Modal's own planner for machines.

It takes the earliest finish, under these rules:
1. Every block is held by somebody, within each laptop's offer.
2. Another laptop joins only if the run ends at least 10% sooner. With small steps, that often leaves one.
3. Between plans within 5%: the one where fewer blocks depend on a single laptop, then the one with laptops that helped least lately.
4. Never through a relay, except a run on one laptop.
5. Runs that wait come before speeding up runs that already go.

**Every kind of training uses this same choice;** see the next section.

**A plan can always be explained** in one line on the run's page: "4 laptops. Two alone couldn't hold it; the other two save 40%."

## 3. Every kind of training, not only fine-tuning

The scope is what Modal calls Spindle (your own code with the Tinker interface) and Dojo (recipes). All of it is made of **four kinds of work**, so PostLab plans the work and
never needs to know the method. A new method needs no new planner.

| Work | How it spreads | What limits it |
|---|---|---|
| **Writing** answers (`sample`) | Easily: every answer is on its own | Memory; getting the new adapter to each laptop |
| **Scoring** (`forward`, probabilities) | Easily: like writing | Memory |
| **Learning** (`forward_backward`, `optim_step`) | By blocks, as above | Adding up gradients at every step |
| **Your own code**: rewards, tools, tests | Not at all: it stays on your computer | Your computer |

| Training | Made of | So the planner… |
|---|---|---|
| Fine-tuning (Chat) | learning | shares it if the steps are big |
| Preferences (DPO) | scoring once, then learning | as above |
| Learning from a teacher | writing or scoring by the teacher, then learning | puts teacher and student on different laptops if both don't fit one |
| RL with a reward (GRPO, PPO and the others) | much writing, then learning | lets each laptop write, learn, or take turns, whichever ends the step sooner |
| RL with tools, many turns | writing in short pieces, with waits for your code | fills the waits with other answers, or another of your runs on the same model |
| Checks during a run | writing or scoring | gives them to laptops that aren't learning just then |
| Trying many settings | many runs | one each; small ones on the same model share a laptop |
| All weights, not only LoRA | learning, with gradients as big as the model | doesn't hold a block twice: 0.6B would exchange 2.4 GB a step, 4 minutes at 10 MB/s |

**PostLab learns what a run is made of by watching its first steps:** how many answers, how long, how many tokens are learned from, how long your code takes. It plans again when that changes, as
in RL, where answers get longer or shorter as the model learns.

**What Spindle and Dojo have and we don't, yet:**

| | Where |
|---|---|
| RL: its losses, many answers at once, rewards, tools | `rl`, and RL recipes in `ready-runs` |
| Several runs on one loaded model | `shared-models` |
| All weights | `full-training`, small models only |
| Images and sound | `parity`, "later"; no plan yet |
| Long examples (Modal: up to 256k tokens; we: 2,048) | `parity`, as far as memory allows |
| Mixtures of experts, and models of 100 billion and more | Not on laptops |

## 4. Fair, on laptops that are all different

| Between | Rule |
|---|---|
| The laptops of a run | Not equal shares: **all are done at the same moment.** One twice as fast does twice the work. Nobody sets shares; each takes the next group when it's ready |
| Small and big ones | A laptop too small for the whole model holds a part, instead of being left out |
| A laptop and its owner | The owner comes first, always. Back at the keyboard: PostLab stops within 10 seconds and gives the memory back |
| Lenders | Between equal plans, the one that helped least lately isn't left idle, and the same one isn't always taken |
| People who wait | A freed laptop goes to who used it least in 7 days (`movable-runs`). Extra laptops go back as soon as somebody's run needs one |

## 5. Taking several at once

A run that needs four laptops must not hold two and wait forever, while another person's run holds the other two.
- PostLab asks all of a plan's laptops at once. Each **holds itself for 20 seconds**.
- All said yes: it starts. Otherwise it lets all go, waits a random few seconds and plans again with what's there.
- A laptop's yes runs out by itself, so a PostLab that crashed blocks nobody.

## 6. When things change

| How fast | What | Who |
|---|---|---|
| Every group | The next goes to whoever would be done first, by the speed just seen | run |
| 10 seconds | A laptop whose owner is back, or that doesn't answer, gets nothing more; its unfinished groups are done again | laptop, run |
| 1 minute | If that leaves a gap or a slow spot: **move one laptop** to other layers | planner |
| When laptops come or go, else every 10 minutes | Plan anew. Change only if it saves twice what the move costs | planner |

After each step it compares its estimate with what happened, and corrects speeds and links by it. If it's off by over 25% three steps in a row, it plans again, and trusts itself less: it
then wants 20% instead of 10% before adding a laptop.

## Who's in charge

Modal has a control plane of its own that's always on. We have three small ones, so that nothing central can fail or see anything:

| | Decides | Modal's counterpart |
|---|---|---|
| Each laptop | What it offers, and whose turn it is | Rented machines, chosen by price |
| Your PostLab | The plan for your runs | The solver; for training, settings the user writes |
| The run's gateway | Which group goes where, in which order | Spindle's control plane |

Numbers between layers and gradients go directly from laptop to laptop, never through the one in charge.

**The weak spot:** your own laptop is in charge of your runs. While it sleeps, they wait. On Modal you can close yours. For recipes this could change, since they need none of your code; see the open questions.

## Tried so far (2026-12-29, calculated and simulated, not on real Macs)

Throwaway code in `.context/planner/`. One speed is measured: an M2 does 97 tokens a second on Qwen 3 1.7B. The rest is assumed: bigger models are slower in proportion to size, 16 GB Macs
are twice as fast, every link carries 10 MB/s each way. One step has 51,200 tokens (128 examples of 400), rank 32.

| Laptops: | 8 + 16 GB | + 8 GB | + 16 GB | + 8 + 16 GB |
|---|---|---|---|---|
| **Qwen 3 4B**, only split / only shared | 10.3 / 7.3 min | 10.3 / 5.8 | 10.3 / 4.1 | 10.3 / 3.0 |
| planner | **7.1** | **5.4** | **3.8** | **3.0** |
| **Qwen 3 8B**, only split / only shared | 21.2 / 21.2 | 21.2 / 21.2 | 21.2 / 11.2 | 21.2 / 7.8 |
| planner | **14.4** | **11.1** | **7.5** | **5.1** |
| **Qwen 3 14B**, only split / only shared | 29.3 / can't | 29.3 / can't | 19.5 / can't | 19.5 / can't |
| planner | **26.1** | **19.9** | **13.4** | **9.1** |

- "Only split" is the fewest laptops that hold the model, as in our draft. 8B gains most: it fits a 16 GB Mac, so the draft never splits it and 8 GB Macs stay unused.
- **Small steps:** 4B with 1,000 tokens a step stays on one laptop, whatever is there.
- **Simulated group by group,** these plans took 0–15% longer than estimated, and 30% in the worst case (4B on 6). There, all laptops were busy within 5 points of each other.
- **Links:** the best plan for 14B on 4 laptops takes 13.4 min at 10 MB/s, 13.5 at 4 and 17.1 at 1, but 149 through the relay. Big models compute long for each number they send.
- **With ups and downs as in our past jobs,** steps took 21–53% longer than planned.
- **One owner comes back** and leaves a fifth of the speed: 14B on 4 laptops goes from 13.4 to about 50 min if nobody reacts. Moving one other laptop brings it to 16–20 min, about the same as
  letting that laptop go. So stopping for the owner costs a run little.
- **RL,** 128 answers of 256 tokens with Qwen 3 0.6B, 8 Macs like the M2: 490 s a step on one, 355 if only writing is spread, 80 if training is too.

**Not known, and it can change this spec:** real links between homes, whether free memory can be judged well enough, speeds of 4B and up, and how many laptops are really idle at once. The trial's search is also
too slow for 8 laptops; it has to take under a second.

## Order of building

Each is useful if we stop there.

| | What | Then you have |
|---|---|---|
| 1 | **Offers**: truly idle, memory that's free, measured speeds and links, stopping for the owner | Runs pick the right Mac and don't annoy its owner |
| 2 | **RL on one Mac**: the losses, many answers at once, the first RL recipes | Every method works, with small models |
| 3 | `movable-runs` | Nothing is lost when a laptop leaves |
| 4 | The planner with whole models: writing, scoring and learning spread | All methods get faster with more laptops |
| 5 | Parts of a model | Bigger models, and small laptops help on all of them |
| 6 | Windows and Linux: offers for NVIDIA GPUs, and the same result across kinds | More laptops |

Before 5, the rough try in SPEC-split-model on two real Macs still decides.

## Testing

- The planner alone, as a function without a network: never worse than the best single laptop; the best plan for up to 4 laptops against trying all; under 1 second for 20 laptops.
- 8 real engines on one computer, slowed down differently, coming and going: the same weights as on one within 1e-5 (float32), whatever the plan was.
- Each kind of training above, on 1 and on 8 engines: fine-tuning, preferences, teacher, RL with a reward, RL with a slow tool. A method PostLab has never seen, made of the same calls, is planned as well.
- An owner coming back in every phase of a step. Two people who want the same four laptops at the same moment, 1,000 times: never stuck.
- Offers against the truth: a laptop with a game, a video call or a full memory never says it's free.
- **By hand:** all real Macs we have, for 4B, 8B and 14B.

## Success criteria

1. With 4 different real Macs, an 8B step is at least 1.4 times as fast as on the best one alone.
2. No Mac that took part swaps because of us, and its owner has it back within 10 seconds.
3. The laptops of a run are busy within 10 points of each other.
4. The time a step takes is within 25% of the estimate, after the first 5 steps.
5. A Mac leaving costs less than 2 minutes, if the others can still hold the model.
6. Nobody is asked anything about parallelism, anywhere.

## Boundaries

- **Always:** let the laptop decide what it gives; add gradients up exactly; say on the run's page which laptops work and why.
- **Ask first:** any change to the maths to save traffic; keeping going while the owner is there.
- **Never:** decide by a chip's name; share a run when it's slower than one laptop; send when somebody is at their laptop to anyone, only "not available".

## What it changes in other drafts

- SPEC-split-model: "only used when the model fits no single free Mac" and criterion 5, "a model that fits one Mac is never split", go. "Splitting and sharing at once" isn't deferred any more.
- SPEC-shared-batches: a ring per block instead of one for the whole adapter.
- SPEC-movable-runs: holding several laptops at once, above.
- capability-map: "How PostLab divides them" points here, and RL on one Mac comes before `movable-runs`.

## Open questions, answered as suggested when the spec was approved

1. **When the owner is back at their laptop: stop, or go on slowly?** Suggested: stop. Going on could be a setting later.
2. **May a recipe go on while your own laptop sleeps?** Another laptop would then be in charge and hold your whole dataset for that time. Suggested: not in the first version; later, as a choice for each run.
