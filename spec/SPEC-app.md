# Spec: app

Status: **approved** 2026-12-20 to 2026-12-31, as it is now 2027-01-02. Module id: `app` ([map](capability-map.md)). What the Mac app does and how it looks: setup, one window, lending this Mac, watching your runs. How
it's built is in [SPEC-desktop](SPEC-desktop.md). Inviting, the Network page and the welcome page are in [SPEC-connections](SPEC-connections.md).

## Objective

You start training from code. The app connects your Macs, and shows each run live, the way race engineers watch a car they aren't driving: what's happening, on which Mac, and what's wrong. Nothing here is needed to
train. Whoever lends a Mac gives it almost no attention, and is told what's done with it.

## The window

- **One window does everything.** Any Mac can share itself and rent at the same time. There are no modes, and nothing closes, hides or resets because you looked at something else.
- **Each control has one home.** The menu bar item is a remote for it, never the only way in.
- **The next step is on the same page** as the thing that needs it, and says why it's blocked.
- **A normal app,** with a Dock icon and a menu bar item. Closing the window keeps PostLab and sharing running. **Quit** asks first if a job would be lost: one on this Mac for a friend, or one of yours. Afterwards
  no child process is left.
- **Sidebar** (the last page is remembered): Start · Jobs (badge while one runs) · Network · Share (badge: On, Training or Paused). An update that's ready is one line above the page. **Settings… (⌘,)** opens Share.
- **Menu bar item:** the state; your own running job; **Share this Mac**; **Stop job…** during one; Open PostLab; Quit. The icon shows the state without a word, with the mark's four corners: all bright while this Mac
  takes jobs, one bright corner going round while it trains or helps, all grey while it takes none, and grey with a blinking ! after an error, until sharing is turned on again. With Reduce Motion on, nothing moves.
- **Help menu:** *If something goes wrong* opens [the help page](../docs/help.md). *Copy report…* and *Licences*.

## Setup

The welcome page installs Python and PostLab by itself, about 200 MB in a few minutes, once per version of the app. It says that people you connect with can use this Mac, and where to turn that off.

1. Remove any old `runtime/stamp.json` and `runtime/venv`, so nothing stale survives an upgrade.
2. `uv python install 3.11 --no-bin` into `~/Library/Application Support/PostLab/runtime/python`. Without `--no-bin`, uv writes a shortcut into the user's `~/.local/bin`. Its cache is `~/Library/Caches/PostLab/uv`, so
   **Retry** doesn't download everything again. uv's environment is only `HOME`, `PATH=/usr/bin:/bin` and its own three variables.
3. `uv venv runtime/venv --python 3.11 --managed-python --clear`.
4. `uv pip install --require-hashes` of `requirements.lock`, and of the bundled wheel, pinned by its hash too. `build-app.sh` fails unless every line is an exact `==` pin with a SHA-256.
5. `runtime/stamp.json` is written last, so quitting mid-setup always means it runs again next time.

If a step fails: which one, the last 50 lines, the cause in plain words when it's the internet or a full disk, and **Retry**. Everything is in `~/Library/Logs/PostLab/setup.log`.

**Dev mode:** with `POSTLAB_DEV_PYTHON_PROJECT=<repo>/python`, setup is skipped and every command runs from that folder, so a Python edit counts on the next run without rebuilding the app.

## Programs it starts

- `<venv>/bin/python -I -m <module> …`, in a clean environment with only `HOME`, `PATH` and `HF_HOME`. Stdout is read line by line; a line that doesn't parse is logged, not dropped silently. Each has one thread of its
  own for reading, and its pipes are close-on-exec: one child once waited 10 s behind another's blocked read.
- To stop: SIGTERM, then SIGKILL after 5 seconds. Every child gets `--parent-pid` and exits by itself if the app dies.
- **Secrets** are in the Keychain under `com.srujan.postlab`: `person`, `link-identity`, `host-identity` and `host-key`. A child that needs one gets a file in `…/PostLab/run/` (folder `0700`), created `0600` so that it's
  never readable by anyone else, and deleted once that child has exited, however it ended. At launch the app sweeps what a crash left.
- **Logs** are in `~/Library/Logs/PostLab/<module>-<date>.log`, deleted after 14 days. The app has one too.
- **Copy report** is for whoever helps with a problem: version, macOS, chip and memory, sharing and connections, what's wrong now, the open run or else the newest, and the last 40 lines of each log. Taken out: this
  user's folder and name, the names of all Macs, anything of 32 characters or more without a break, IP and email addresses, and what a failed check quotes of somebody's data. Examples and answers are never looked at.
  PostLab sends it nowhere: people see the whole text, and copy it themselves.

## Share this Mac

On from the start, for the people you're connected with. The page, top to bottom:

1. **The state in words,** what it means, and one switch. Errors, the lid advice and "Couldn't stop the job" are here, not in alerts. Whether others can reach this Mac: "Reachable from anywhere", "Connecting…", or
   after 15 s "No internet connection".
2. **Current job,** only while there is one: model, step, tokens, how long ago the last step was, memory, whose run it is, and **Stop job…**, which asks first. Once it's trained it says "Done: waiting for your friend
   to finish". The Mac stays awake: they may still be downloading.
3. **Who can use this Mac,** what they can't do, and a way to Network.
4. **Limits:** only on power adapter (on by default), open at login, and the memory for jobs, 25–90%, by default 75%.
5. **This Mac:** chip, memory and power.

Turning sharing off ends a job here, and asks first. Limits are the engine's start flags, so they apply at once, or when the current job ends.

**Guardrails**
- **Keep awake:** while a session is active, the app holds macOS's "PostLab training" assertion, and releases it when the session ends or the engine stops.
- **Battery:** unplugged with "Only on power adapter" on, it takes no new job, and a running one is paused. With it off, it takes jobs down to 40%, and pauses a running one at 30%: the gap keeps a job from starting only
  to be stopped minutes later. A paused run's saves stay for 24 hours, and it goes on elsewhere, or here once it's plugged in.
- **Its owner:** the app looks every 2 seconds. Away means 5 minutes without a touch of the keyboard, trackpad or mouse, no program that uses the microphone, and no window that fills the screen (unless the screen is
  off). Back means two touches within 8 seconds, so a bumped desk isn't somebody. None of it needs a permission. Then somebody's run ends after the group of examples it's in, and an engine that still has it after
  7 seconds is ended and started again. The owner's own runs stay. The page says "Ready once you're away".
- **What connections hear:** the memory that no app uses, in steps of 0.5 GB and never more than the limit; the chance that this Mac stays another hour, in steps of 10%; the hours it worked for others in the last 7 days;
  and how many GB of each model on offer are on its disk. When exactly it was free stays here, in `habits.json`, for 4 weeks.
- **Lid closed:** that sleeps a MacBook even so. Said once: "Keep the lid open, or use an external display."
- If the engine exits on its own, the switch goes off and the page shows its last line.

## Your runs

**Four rules**
1. **No extra code.** Everything comes from the calls a script makes anyway.
2. **No invented numbers.** Only the script knows how many steps there will be. Without that there's no "time left" and no percentage.
3. **No method is special.** Loss, reward or anything else are the same kind of line.
4. **Within a second** of the script knowing it.

**Start** has the two scripts in [examples/](../examples), whole, with **Copy**: one learns from chats, one from right answers. For each: what your file looks like, and the command that starts it. What's shown is what's
tested. Also the install command, a sentence for your coding agent and `postlab skills install`, which teaches it PostLab, and for your own script `postlab start my_script.py`, with **New key…** beside it. It says that
the Macs belong to other people, who could read your examples.

**Jobs** has every run, newest first, the running ones on top: state, name, model, Mac, step, loss, a small curve, when. **Delete** removes its folder. A done one that still holds its Mac says so here and in Network.

**A run's page,** from top to bottom:

| Part | Shows |
|---|---|
| Heading | The run's name, model ("4-bit version"), "From your code", state, time, **Stop** |
| Curve | Loss per trained token, or the reward if the script logs one; held-out ones as a second line; marks where it saved, was cut off, moved, or carried on |
| Now | Step, loss, tokens per second, time per step, learning rate, examples per step |
| Where the time went | For each step: writing, training on the Macs, sending, waiting for your script. And one sentence, such as "Half of each step is waiting for your script" |
| The Macs | Chip, memory, connection. With several: each one's share or layers, speed, and which one the others wait for |
| Answers | For RL: some of each step's, with how strongly they were rewarded or discouraged |
| All numbers | Every number the run has, one small chart each, grouped, with a search |
| Saved states | Name, step, size, when it's deleted, **Copy path** |
| Result | **Try it**, **Save adapter…**, **Show in Finder**, **Finish** |
| Details | Settings, the run's ID, notes from the script, the log |

- **States, each with its own words:** waiting for its first step, for a Mac and why, training, no connection, your Mac was asleep, stopped by the host, stopped by you, ended, failed with the reason.
- **A Mac that can't be reached:** the page says "Can't reach …" as soon as the app's own question to it gets no answer. The run goes on where it was, or moves.
- **Try it** is a side-by-side chat, **Original** and **Fine-tuned**. Each message is asked on its own; earlier turns aren't sent along. A banner says the Mac keeps the run's data, and takes no other job, until you finish.
- **Finish and free the host…** asks first, and deletes the run's data there. If that Mac is offline it fails after 60 seconds of retries, and can be tried again.
- **Save adapter…** copies it where you like. It can replace an earlier copy, but never a folder with anything else in it.
- **Errors** are in plain language, with the code in small text. A job that was cut off (PostLab crashed) leaves its session on the other Mac; PostLab closes it as soon as that one is online.
- Jobs of older versions still open. What a page shows is read from the run's folder ([SPEC-runs](SPEC-runs.md)). The text of examples isn't in it, but for the answers in `answers.jsonl`, on your Mac.

## The look

A drone controller's screen: three images from the user. Black window, charcoal panels with very round corners, a slim icon rail. The live curve is the biggest thing on screen, with the state and elapsed time like a
recording pill, the Mac like the drone's card, small caps labels over bold numbers, and a dial for the steps. **Not taken:** controls that look like hardware but do nothing here, and text as faint and small.

- **Colors:** window `#000`, panel `#1C1C1E`, raised `#2C2C2E`, text `#F5F5F7`, secondary `#A1A1A6`, yellow `#FFD84D` for the one number to watch, blue `#5AA9DC`, green `#4CC38A`, red `#FF5A4F` only for danger. Dark only.
- **Shape:** panels 22 px round, controls 10 px, 16 px gaps. **Type:** Archivo Expanded (open license), bundled, with fixed-width digits. Nothing under 12 px.
- **Window:** 1120 × 720 by default, usable at 900 × 600, where the right column moves below.
- **Accessible:** color is never the only signal, every state is also in words; WCAG 2.2 AA contrast; everything works by keyboard with visible focus, and with VoiceOver; every chart has its numbers as a table;
  `prefers-reduced-motion` stops animation.
- **One view for everybody.** Every page shows everything it has, with nothing to turn on first. What matters comes first: the curve and its state, then the numbers, then IDs and the log. Always in sight: an error, a
  warning, a stop button, and that a host is still being held.
- **A number is explained in plain words** where it's shown. "Learning well" comes from a fixed rule on the loss. If the rule can't tell, it says "Too early to tell". It never claims the model is good.

## Testing

- Every state from recorded data, also of older jobs. With no total: no percentage and no time left anywhere. The parts of a step's time add up to its length.
- The battery's states, among them: 45% → 31% leaves a job running, 30% stops it once, below 40% is Paused until plugged in, a Mac without a battery is never low. The helper killed, or its port taken meanwhile.
- **By hand, before a release:** setup, also with Wi-Fi off; `chat.py` on this Mac; after quitting, `pgrep -f postlab` is empty. And [the sheet for real Macs](../docs/two-mac.md): the cord pulled during a job, and the Mac
  awake through a 20-minute job with the display sleep timer at 2 minutes.

## Success criteria

**Setup and the window**
1. On a Mac that has never run PostLab, setup passes with no terminal used, and the Mac is shared without a click.
2. Quitting at any point, including during setup or training, leaves no child processes running.
3. No control needs both the menu bar and the window. Every state of sharing reads in words in both.
4. The whole two-Mac test runs without typing a file path: `chat.py` trains on the friend's Mac with the pirate examples; the loss goes down, the adapter arrives, and only the Fine-tuned column of Try it talks like a
   pirate.

**Lending**

5. The Mac doesn't sleep during a job, and the assertion is gone afterwards.
6. Pulling the power cord stops new jobs within 5 seconds.
7. Finish deletes the session's files on the host.

**Watching**

8. An unchanged script appears within 2 seconds, and each step within 1. 10,000 steps open within a second.
9. Made slow on purpose in the script, on the network or on the Mac, the page names the right one of the three.
10. The user can tell from across the room whether it's going well.
11. Someone new to fine-tuning finds on the start page what to copy, and in which order.
12. An automated accessibility check finds no serious problems on any page.
13. Every number and option is on its page without turning anything on.

## Boundaries

- **Always:** say what a number means in plain words; keep all Python behind the process runner.
- **Ask first:** sending any of this off this Mac; turning on App Sandbox; changing the runtime location.
- **Never:** guess a total; show a number as live when the connection is gone; pass keys as arguments or environment variables; run Python without `-I`; ship an unpinned or unhashed requirement.

## Out of scope

Writing training loops in the app, notebooks. Merging the adapter into a full model, GGUF, uploading to Hugging Face. Comparing runs in one chart, alerts by mail, watching from a phone, sharing a page, your own
arrangement of charts. A light theme. Earnings, and scheduling when a Mac is shared. A fully offline install. Other languages.
