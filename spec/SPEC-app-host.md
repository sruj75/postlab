# Spec: app-host — V1

Status: **approved** 2026-12-20. Module id: `app-host`. Depends on `app-shell`, and inherits its
Tech Stack, Commands, Structure, Code Style and Boundaries.

## Objective

Sharing is for the friend lending a Mac. It needs almost no attention: it's on from the start, for
the people they're connected with (0.6, [SPEC-connections](SPEC-connections.md)), as long as the Mac is plugged in. **Since 0.2.0 its controls are on the Share this Mac
page** ([SPEC-app-window](SPEC-app-window.md)), with a short version in the menu bar item. "Host
mode", "the toggle" and "the menu" below mean sharing, its switch, and that page.

## Behavior

**Menu bar icon states:** the current ones are in [SPEC-app-window](SPEC-app-window.md). Before them:
Off, Available, Training (animated), Done (0.5), Paused (on battery, or
battery low), and Error. The symbols: `cpu` (Off), `cpu.fill` (starting or Available), `powerplug` (Paused),
`exclamationmark.triangle` (Error), and Training alternates `bolt.horizontal.circle.fill`
and `bolt.horizontal.circle` once a second. Not `TimelineView`: inside a status item it
re-rendered without end (70% CPU, 8 GB, and the menu bar item vanished).

**Errors:** if the engine exits on its own, the toggle goes off and the menu shows "The
engine stopped (exit code N): <last stderr line>". The full stderr is in
`~/Library/Logs/PostLab/postlab.engine-<date>.log`. Turning the toggle on again retries.

**The key** lives in the Keychain (account `host-key`), is created the first time hosting
is turned on, and reaches the engine only as a `0600` key file, deleted when the engine
exits (and at quit). So does the Mac's **identity** (account `host-identity`), whose public half is
the endpoint ID others know it by. Since 0.6 the key is only for programs on this Mac.

**The controls:**
- **Share this Mac** (switch; "Available for jobs" before 0.2.0). On starts the engine through `ProcessRunner`:
  `python -m postlab.engine --key-file … --port 8790 --max-model-gb <cap>
  --identity-file … [--only-on-power] --parent-pid <pid>`. `--only-on-power` is passed when
  "Only on power adapter" is on. Off stops it, and any running session is ended.
- **Whether others can reach this Mac** (SPEC-network), from the engine's `network` lines: "Reachable from
  anywhere", "Connecting…", or, after 15 s without a relay, "No internet connection". Without
  a job that's also the page's title then, instead of "Ready for a job".
- **Current job:** base model, step count, tokens processed, time elapsed, and memory in
  use. These come from the engine's JSON log lines. **Stop job** sends
  `DELETE /sessions/{sid}`, and the renter sees an error.
  **Once it's trained** (0.5) it says "Done: waiting for your friend to finish" instead of "Working on a friend's job".
  The sign is `last` in the engine's `checkpoint_saved` line: weights to ask, saved as `final`. A script saves others all
  the time while it trains (0.7), and those say nothing. The Mac stays awake: the friend may still be downloading.
- **This Mac:** chip, memory, and power source (power source with T20).
- **Limits and connection** (Settings… before 0.2.0):
  - memory cap slider, 25–90%, default 75%;
  - "Only on power adapter" toggle, on by default. Off, it says "On battery, a job stops at
    30% and jobs start again from 40%.";
  - (0.3 removed "Allow LAN": see SPEC-network.)

**Guardrails:**
- **Keep awake:** while a session is active, the app holds an IOKit
  `kIOPMAssertionTypePreventUserIdleSystemSleep` assertion named "PostLab training". It
  releases it when the session ends or the engine stops.
- **Battery:** the app watches the power source with `IOPSNotificationCreateRunLoopSource`
  (common run loop modes, so it arrives with the menu open). On battery, with "Only on
  power adapter" on, the icon shows Paused and the engine refuses new sessions with
  `503 on_battery` (it checks the power source itself, per request). A running job is
  paused with `DELETE …?reason=on_battery` (0.4.1; it used to end): the engine runs it after the
  current step, frees the memory and keeps the job's saves. The renter gets `503 on_battery` on its
  next call, waits, and carries on from its last save once this Mac is plugged in. Until then the
  saves stay here, for 24 hours at most. Another friend's job may come first; the paused one waits. The request's timeout is 120 s, since a step on a big model can be long.
  A "Couldn't stop the job" notice goes away when that job ends.
  With "Only on power adapter" off, the Mac takes jobs on battery down to a fixed cutoff
  (added after G3, for owners who charge only when low): below 40% the menu says "Paused:
  battery low. Plug in to take jobs." and the engine refuses new sessions with
  `503 low_battery`; at 30% a running job is paused the same way with `DELETE …?reason=low_battery`.
  The 10-point gap keeps a job from starting only to be stopped minutes later. The
  percentage is the internal battery's Current of Max Capacity, read on each power source
  notification (they come with every change in charge). A battery stop is sent once per
  unplug or low battery; plugging in resets that. Plugging in lifts both at once.
  Plugging back in goes back to Available. A Mac that's unplugged while a job's model is still loading has no
  session to pause yet: that happens as soon as the session starts (0.5).
- **Its owner** (0.7, [SPEC-planner](SPEC-planner.md)): the app looks every 2 seconds. Away means 5 minutes without a touch of the keyboard, trackpad or mouse, no
  program that uses the microphone, and no window that fills the screen (unless the screen is off). Back means two touches within 8 seconds, so a bumped desk isn't
  somebody. None of it needs a permission. The app tells the engine what others can have: `PUT /v1/offer {available, room_gb}`, `room_gb` being the memory that no app
  uses, in steps of 0.5 GB and never more than the cap. Once it isn't available, somebody's run ends after the group of examples it's in, with
  `503 not_available`; an engine that still has it after 7 seconds is ended and started again. The owner's own runs stay, whatever they do. The page says "Ready once
  you're away".
- **What connections also hear** (0.7): the chance that this Mac stays another hour (`stays`, in steps of 10%), the hours it worked for others in the last 7 days
  (`helped_h`), and how many GB of each model on offer are on its disk (`has_gb`; other models aren't mentioned). When exactly it was free stays on this Mac, in
  `habits.json`, for 4 weeks.
- **Lid closed:** closing the lid sleeps a MacBook even with the assertion. When the
  toggle is turned on, the app shows a one-time notice: "Keep the lid open, or use an
  external display." It shows on the page, not as an alert, until dismissed. Only on Macs with an internal battery; remembered in
  UserDefaults (`host.lidNoticeShown`).
- **Settings take effect** by restarting the engine, since they're its start flags: at once
  when no job is running, otherwise when the job ends ("Changes apply when the current job
  ends."). Nothing restarts if the flags didn't actually change. The slider applies once it
  rests for a second, whether moved by mouse, keyboard or VoiceOver.
- **Memory cap:** passed to the engine as `--max-model-gb`; the engine enforces it.

## Testing strategy

- **Unit:**
  - reachable, connecting and offline each show from the engine's `network` lines;
  - the assertion is taken and released on session start and end events, using a fake
    power manager;
  - the battery state machine (plugged → battery → plugged);
  - the low-battery cutoff: 45% → 31% leaves the job running, 30% stops it once with
    `low_battery`, below 40% is Paused until plugged in, and a Mac without a battery is
    never low.
- **Manual** (`docs/manual-test.md`): pull the power cord during a job, and the job stops
  cleanly with the renter seeing `on_battery`; the Mac stays awake through a 20-minute job
  with the display sleep timer at 2 minutes (checked with `pmset -g assertions`).

## Success criteria

1. After setup the Mac is shared without a click.
2. The Mac doesn't sleep during a job, and the assertion is gone afterwards.
3. Pulling the power cord stops new jobs within 5 seconds.
4. A connected friend on any network reaches the engine, nobody else does, and no PostLab TCP port is open to
   the network.

## Out of scope (deferred)

- Pausing when the owner starts using the Mac (idle detection).
- Earnings display, scheduling ("available nights only"), and temperature-based
  throttling.
- Launch at login: since 0.5, [SPEC-auto-update](SPEC-auto-update.md).
