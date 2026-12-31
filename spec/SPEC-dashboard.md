# Spec: dashboard — V1

Status: **approved** 2026-12-28 with [plan-0.6](../tasks/plan-0.6.md). Module id: `dashboard` ([map](capability-map-0.6.md)). Changes the pages of
[SPEC-desktop](SPEC-desktop.md); its look, technology and Basic/Advanced switch stay.
**Changed, approved 2026-12-29:** the start page, for [recipes as templates](SPEC-ready-runs.md).

## Objective

You start training from code. The app shows it live, the way race engineers watch a car they aren't driving: what's happening, on which Mac,
and what's wrong. Nothing here is needed to train.

**References:** Dojo's dashboard and Tinker's console for what's shown, today's cockpit pages for how it looks. Neither name appears in the app.

## Four rules

1. **No extra code.** Everything comes from the calls a script makes anyway.
2. **No invented numbers.** Only the script knows how many steps there will be. Without that there's no "time left" and no percentage; a recipe does know.
3. **No method is special.** A run shows the numbers it has. Loss, reward or anything else are the same kind of line.
4. **Within a second** of the script knowing it.

## Pages in the first release

**Start.** Two panels:

- **Use a recipe:** one list of templates. For the chosen one: what it does, what you bring, the models it was proven on, the code to copy, and **Open the code**, in Basic too. Your own
  data is the default; **Try a sample** is there for a first look. Recipes that aren't ready say "later".
- **Use your own code:** a short script to copy, and `postlab start my_script.py` for one you already have. **New key…** is in Advanced.

The sentence for a coding agent and the install command are below both. Today's form stays, one click away.

**Jobs.** Every run, newest first: state, name, model, Mac, step, loss, a small curve, when. The running one is on top.

**A run's page,** from top to bottom:

| Part | Shows | Basic |
|---|---|---|
| Heading | The run's name, model ("4-bit version"), "From your code" or the recipe, state, time, **Stop** or **Continue** | Yes |
| Curve | Loss per trained token; held-out loss as a second line; marks where it saved, was cut off, or carried on | Yes |
| Now | Step, loss, tokens per second, time per step, learning rate, examples per step | Step, loss |
| Where the time went | For each step: training on the Mac, sending, waiting for your script | — |
| All numbers | Every number the run has, one small chart each, grouped, with a search | — |
| The Mac | Today's card: chip, memory, connection, whose it is | Yes |
| Saved states | Name, step, size, when it's deleted, **Copy path** | — |
| Result | Today's: **Try it**, **Save adapter…**, **Finish** | Yes |
| Details | Settings, the run's ID, notes from the script, the log | — |

**"Where the time went" answers the first question of anyone whose run is slow:** is it the Mac, the network, or my own code? It says so in one sentence too,
such as "Half of each step is waiting for your script".

**States, each with its own words:** waiting for its first step, training, no connection, your Mac was asleep, stopped by the host, stopped by you, ended, failed with
the reason, "can't carry on: its saved state is gone".

## What later releases add

| With | The app also shows |
|---|---|
| `movable-runs` | Several runs, why one waits, where one moved; chosen runs over each other in one chart |
| `rl` | Any number from `postlab.log`, reward and its spread, advantages, each answer with its trace, answers per second by Mac |
| `shared-batches`, `split-model` | Each Mac's share, and which one the others wait for |
| `parity` | Every call with its duration, saved states on this Mac and their room, chat with any of them |

The parts above are made to take these: a chart takes any number of lines, and "where the time went" any number of Macs.

## How it's built

- The same way as today: `progress.jsonl` in the run's folder, read by `core/src/jobs.rs`, drawn by hand in SVG. New fields and events are optional, so old jobs open.
- The gateway measures sending and waiting itself. The engine adds how long it computed to each answer, in a header older apps ignore.
- A run of 10,000 steps stays smooth: the file keeps every step, the chart draws as many points as it has pixels.
- **Not in the file or on the page:** the text of examples, and keys. What a model writes while it learns from its own answers is on the page, a few questions per step, and
  only in a file of its own on your Mac (`answers.jsonl`).

## Before building

**A clickable mockup with recorded numbers, for the user to see first:** the start page and a run's page, in Basic and Advanced, running, cut off and done. The newest is
`one-recipe-list`, version 2. It still needs: a file as data, **Open the code** in Basic, `postlab start`, and what each recipe was proven on.

## Testing

- Every state in Basic and Advanced from recorded data, as today; a job from 0.4 and 0.5.
- With no total: no percentage and no time left anywhere.
- The three parts of a step's time add up to its length.
- Keyboard and VoiceOver reach everything; every chart has its numbers as a table.
- 10,000 steps: opens within a second.

## Success criteria

1. An unchanged script appears within 2 seconds, and each step within 1.
2. Made slow on purpose in the script, on the network or on the Mac, the page names the right one of the three.
3. The user can tell from across the room whether it's going well.

## Boundaries

- **Always:** say what a number means in Basic's words.
- **Ask first:** removing today's form; sending any of this off this Mac.
- **Never:** guess a total; show a number as live when the connection is gone.

## Out of scope (deferred)

Watching from a phone, sharing a page with others, alerts by mail, setting up your own arrangement of charts.
