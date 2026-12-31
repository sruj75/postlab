# Spec: app-window — one window, no modes (0.2.0)

Status: requested by the user 2026-12-22, after the first two-Mac test. It replaces the Host and
Rent *modes* of SPEC-app-shell, and where the controls of SPEC-app-host and SPEC-app-rent live.
What those controls do is unchanged unless this file says so. **Behavior** says what's there in 0.6; the pages for runs from code are in
[SPEC-dashboard](SPEC-dashboard.md), and the Network and welcome pages in [SPEC-connections](SPEC-connections.md).

## Why

Host mode was a menu with an empty window; Rent mode was a window with an unrelated menu.
Switching hid the Dock icon and turned hosting off. To host over Wi-Fi you opened the menu,
ticked a toggle (the menu closed), opened Settings, ticked another, and opened the menu again
for the code. In the test, the host couldn't tell what state their Mac was in, and the renter's
job was never finished because nothing said it was still holding the host.

## Design contract

- **One window does everything.** Any Mac can share itself and rent at the same time. No modes.
- **Each control has one home.** The menu bar item is a remote for it, never the only way in.
- **The next step is on the same page** as the thing that needs it, and says why it's blocked.
- **Nothing closes, hides or resets** because you looked at something else.
- **Rejected:** cards and hero panels, modal alerts for advice, a separate Settings window, colour
  as the only sign of state. Standard macOS sidebar, grouped forms, system colours and fonts.

## Behavior

**Always a normal app**, with a Dock icon and a menu bar item. Closing the window keeps PostLab
and sharing running. **Quit** asks first if a job would be lost: one running on this Mac for a
friend, or one of yours.

**Sidebar** (the last page is remembered): Start · Jobs (badge while one runs) · Network · Share (badge: On, Training or Paused) · Self-test. New fine-tune
is reached from Start. An update that's ready is one line above the page.

**First launch** (0.6): the welcome page installs by itself and asks nothing. It says that people you connect with can use this Mac, and where to turn that off.
Then Start, or Network after an invitation. There's no "done" screen; Share this Mac has a Self-test row instead.

**Share this Mac**, top to bottom:
1. The state in words, what it means, and one switch. Errors, the lid advice (dismissable, MacBooks
   only) and "couldn't stop the job" show here, not in alerts.
2. **Current job**, only while there is one: model, step, how long ago the last step was, memory,
   **Stop job…** (asks first). It says what to do if the job looks finished.
3. **Who can use this Mac** (0.6): the people you're connected with, what they can't do, whether others can reach this Mac, and a way to Network.
4. **Limits:** only on power adapter (with the 30%/40% rule when off), open at login, and in Advanced the memory for jobs.
5. **This Mac:** chip, memory, power, and the last Self-test.

Turning sharing off during a job asks first.

**Menu bar item**, the same whatever page is open: the state; your own running job; **Share this
Mac**; **Stop job…** during one; Open PostLab;
Quit. The icon shows the state without a word, with the mark's four corners: all bright while this Mac
takes jobs (also once a job is done), one bright corner going round while it trains or helps, all grey while it
takes none (off, starting, its owner is here, paused, no internet), and grey with a blinking ! after an error, until sharing
is turned on again. With Reduce Motion on, nothing moves. The words are in the menu and the tooltip.

**Settings… (⌘,)** opens Share this Mac.

**Fine-tune side:**
- New fine-tune keeps what you filled in until PostLab quits, offers **Use sample** for the bundled
  dataset, says what's missing while Train is off, and lists the Macs that can't take the job with the reason.
  **Train on** is "Any free Mac"; one can be picked in Advanced.
- A done job still holding its host says so in Jobs, in Network and in New fine-tune, with a way to it.
  The button is **Finish and free the host…**.
- **Save adapter…** copies the adapter where you like, so nobody drags it out of PostLab's storage.
  It can replace an earlier copy, but never a folder with anything else in it.
- A dataset that passed its check isn't checked again until the file or model changes; one with a
  problem is checked again when you choose it again or come back to the page.

## Success criteria

1. Fresh setup to a shared Mac: no click. To a friend who can use it: **Copy invite link**, and their **Connect** (0.6).
2. No control needs both the menu bar and the window.
3. Every state of sharing (off, starting, ready, training, paused, battery low, error) reads in words
   in the window and the menu.
4. The whole two-Mac test runs without typing a file path.
