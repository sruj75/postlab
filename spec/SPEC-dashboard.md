# Spec: dashboard — V1

Status: **approved** 2026-12-28. Module id: `dashboard` ([map](capability-map.md)). Changes the pages of
[SPEC-desktop](SPEC-desktop.md); its look and technology stay. The lines behind the page are in
[SPEC-progress](SPEC-progress.md), and [Runs](SPEC-runs.md) writes them.

## Objective

You start training from code. The app shows it live, the way race engineers watch a car they aren't driving: what's happening, on which Mac,
and what's wrong. Nothing here is needed to train.

**References:** Tinker's console for what's shown, today's cockpit pages for how it looks. Its name doesn't appear in the app.

## Four rules

1. **No extra code.** Everything comes from the calls a script makes anyway.
2. **No invented numbers.** Only the script knows how many steps there will be. Without that there's no "time left" and no percentage. A script that passes `steps` along does know,
   and so do the two examples.
3. **No method is special.** A run shows the numbers it has. Loss, reward or anything else are the same kind of line.
4. **Within a second** of the script knowing it.

## Pages in the first release

**Start.**

- **Start from a script:** the two in [examples/](../examples), whole, with **Copy**: one learns from chats, one from right answers. For each: what your file looks like, and the command that starts
  it. What's shown is what's tested.
- **First time:** the install command.
- **Ask your coding agent:** a sentence to copy, and `postlab skills install`, which teaches it PostLab and gives it both scripts.
- **Your own script:** `postlab start my_script.py`. **New key…** is beside it.

It also says that the Macs belong to other people, who could read your examples.

**Jobs.** Every run, newest first: state, name, model, Mac, step, loss, a small curve, when. The running one is on top.

**A run's page,** from top to bottom:

| Part | Shows |
|---|---|
| Heading | The run's name, model ("4-bit version"), "From your code", state, time, **Stop** |
| Curve | Loss per trained token, or the reward if the script logs one; held-out loss as a second line; marks where it saved, was cut off, or carried on |
| Now | Step, loss, tokens per second, time per step, learning rate, examples per step |
| Where the time went | For each step: writing answers, training on the Macs, sending, waiting for your script |
| All numbers | Every number the run has, one small chart each, grouped, with a search |
| The Mac | Today's card: chip, memory, connection, whose it is |
| Saved states | Name, step, size, when it's deleted, **Copy path** |
| Result | Today's: **Try it**, **Save adapter…**, **Finish** |
| Details | Settings, the run's ID, notes from the script, the log |

**"Where the time went" answers the first question of anyone whose run is slow:** is it the Mac, the network, or my own code? It says so in one sentence too,
such as "Half of each step is waiting for your script".

**States, each with its own words:** waiting for its first step, waiting for a Mac and why, training, moving to another Mac, no connection, your Mac was asleep, stopped by the host, stopped by you, ended, failed with
the reason.

## What came with other modules

| With | The app also shows |
|---|---|
| `movable-runs` | Several runs, why one waits, where one moved |
| `rl` | Any number from `postlab.log`, some of each step's answers with how strongly they were rewarded or discouraged, tokens per second by Mac |
| `shared-batches`, `split-model` | Each Mac's share or layers, the speed against one Mac alone, and which one the others wait for |
| `gateway` | Saved states on this Mac |

Not built: chosen runs over each other in one chart.

## How it's built

- The same way as today: `progress.jsonl` in the run's folder, read by `core/src/jobs.rs`, drawn by hand in SVG. New fields and events are optional, so old jobs open.
- `runs/journal.py` measures sending and waiting itself. The engine adds how long it computed to each answer, in a header older apps ignore.
- A run of 10,000 steps stays smooth: the file keeps every step, the chart draws as many points as it has pixels.
- **Not in the file or on the page:** the text of examples, and keys. What a model writes while it learns from its own answers is on the page, a few questions per step, and
  only in a file of its own on your Mac (`answers.jsonl`).

## Testing

- Every state from recorded data, as today; a job from 0.4 and 0.5.
- With no total: no percentage and no time left anywhere.
- The three parts of a step's time add up to its length.
- Keyboard and VoiceOver reach everything; every chart has its numbers as a table.
- 10,000 steps: opens within a second.

## Success criteria

1. An unchanged script appears within 2 seconds, and each step within 1.
2. Made slow on purpose in the script, on the network or on the Mac, the page names the right one of the three.
3. The user can tell from across the room whether it's going well.

## Boundaries

- **Always:** say what a number means in plain words.
- **Ask first:** sending any of this off this Mac.
- **Never:** guess a total; show a number as live when the connection is gone.

## Out of scope (deferred)

Watching from a phone, sharing a page with others, alerts by mail, setting up your own arrangement of charts.
