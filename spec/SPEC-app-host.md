# Spec: app-host — V1

Status: **approved** 2026-12-20. Module id: `app-host`. Depends on `app-shell`, and inherits its
Tech Stack, Commands, Structure, Code Style and Boundaries.

## Objective

Host mode is for the friend renting out a Mac. It lives in the menu bar and needs almost
no attention: turn it on, share the pairing code, and leave the Mac plugged in.

## Behavior

**Menu bar icon states:** Off, Available, Training (animated), Paused (on battery, or
battery low), and Error. The symbols: `cpu` (Off), `cpu.fill` (starting or Available), `powerplug` (Paused),
`exclamationmark.triangle` (Error), and Training alternates `bolt.horizontal.circle.fill`
and `bolt.horizontal.circle` once a second. Not `TimelineView`: inside a status item it
re-rendered without end (70% CPU, 8 GB, and the menu bar item vanished).

**Errors:** if the engine exits on its own, the toggle goes off and the menu shows "The
engine stopped (exit code N): <last stderr line>". The full stderr is in
`~/Library/Logs/PostLab/postlab.engine-<date>.log`. Turning the toggle on again retries.

**The key** lives in the Keychain (account `host-key`), is created the first time hosting
is turned on, and reaches the engine only as a `0600` key file, deleted when the engine
exits (and at quit).

**The menu shows:**
- **Available for jobs** (toggle). On starts the engine through `ProcessRunner`:
  `python -m postlab.engine --key-file … --port 8790 --max-model-gb <cap>
  [--only-on-power] [--bind-lan] --parent-pid <pid>`. `--only-on-power` is passed when
  "Only on power adapter" is on. Off stops it, and any running session is ended.
- **Pairing**, which shows:
  - the address, either `http://<tailscale-ip>:8790` or "Tailscale not found → Get
    Tailscale" (a link) when there's no address in `100.64.0.0/10`;
  - the **Copy pairing code** button, which copies
    `postlab://pair?h=<ip>:8790&k=<key>`;
  - with "Allow LAN" on and no Tailscale address, the code uses this Mac's private
    Wi-Fi/Ethernet address (`en*`; 10/8, 172.16/12 or 192.168/16), under "On the LAN: the
    key travels unencrypted". (Added at T24: before this, Allow LAN opened the port but gave
    the renter no way to pair.) Tailscale's address wins when there is one;
  - **New key**, which rotates the key in the Keychain and restarts the engine. Existing
    renters must pair again.
- **Current job:** base model, step count, tokens processed, time elapsed, and memory in
  use. These come from the engine's JSON log lines. **Stop job** sends
  `DELETE /sessions/{sid}`, and the renter sees an error.
- **This Mac:** chip, memory, and power source (power source with T20).
- **Switching to Rent mode** turns hosting off.
- **Settings…**:
  - memory cap slider, 25–90%, default 75%;
  - "Only on power adapter" toggle, on by default. Off, it says "On battery, a job stops at
    30% and new ones start again from 40%.";
  - "Allow LAN" toggle, off by default, with a warning that the key travels unencrypted.

**Guardrails:**
- **Keep awake:** while a session is active, the app holds an IOKit
  `kIOPMAssertionTypePreventUserIdleSystemSleep` assertion named "PostLab training". It
  releases it when the session ends or the engine stops.
- **Battery:** the app watches the power source with `IOPSNotificationCreateRunLoopSource`
  (common run loop modes, so it arrives with the menu open). On battery, with "Only on
  power adapter" on, the icon shows Paused and the engine refuses new sessions with
  `503 on_battery` (it checks the power source itself, per request). A running job is
  stopped with `DELETE …?reason=on_battery`: the engine runs it after the current step, and
  the renter gets `503 on_battery` on its next call (no retries), so the job ends one step
  after the unplug. The request's timeout is 120 s, since a step on a big model can be long.
  A "Couldn't stop the job" notice goes away when that job ends.
  With "Only on power adapter" off, the Mac takes jobs on battery down to a fixed cutoff
  (added after G3, for owners who charge only when low): below 40% the menu says "Paused:
  battery low. Plug in to take jobs." and the engine refuses new sessions with
  `503 low_battery`; at 30% a running job is stopped with `DELETE …?reason=low_battery`.
  The 10-point gap keeps a job from starting only to be stopped minutes later. The
  percentage is the internal battery's Current of Max Capacity, read on each power source
  notification (they come with every change in charge). A battery stop is sent once per
  unplug or low battery; plugging in resets that. Plugging in lifts both at once.
  Plugging back in goes back to Available.
- **Lid closed:** closing the lid sleeps a MacBook even with the assertion. When the
  toggle is turned on, the app shows a one-time notice: "Keep the lid open, or use an
  external display, while hosting." Only on Macs with an internal battery; remembered in
  UserDefaults (`host.lidNoticeShown`).
- **Settings take effect** by restarting the engine, since they're its start flags: at once
  when no job is running, otherwise when the job ends ("Changes apply when the current job
  ends."). Nothing restarts if the flags didn't actually change. The slider applies once it
  rests for a second, whether moved by mouse, keyboard or VoiceOver.
- **Memory cap:** passed to the engine as `--max-model-gb`; the engine enforces it.

## Testing strategy

- **Unit:**
  - Tailscale address detection from fake interface lists: `100.64.0.1` yes, `100.128.0.1`
    no, `192.168.1.5` no;
  - pairing code encodes and decodes (a code made by Host parses in Rent);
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

1. Starting from a fresh install, the friend can get from "Host my Mac" to a pairing code
   copied in 3 clicks after setup.
2. The Mac doesn't sleep during a job, and the assertion is gone afterwards.
3. Pulling the power cord stops new jobs within 5 seconds.
4. With Tailscale installed, the engine is reachable from another Mac on the tailnet and
   not from the plain LAN, unless "Allow LAN" is on.

## Out of scope (deferred)

- Pausing when the owner starts using the Mac (idle detection).
- Earnings display, scheduling ("available nights only"), and temperature-based
  throttling.
- Launch at login.
