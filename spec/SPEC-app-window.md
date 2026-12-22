# Spec: app-window — one window, no modes (0.2.0)

Status: requested by the user 2026-12-22, after the first two-Mac test. It replaces the Host and
Rent *modes* of SPEC-app-shell, and where the controls of SPEC-app-host and SPEC-app-rent live.
What those controls do is unchanged unless this file says so.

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

**Sidebar** (the last page is remembered, `section`):
- *Fine-tune*: New fine-tune · Jobs (badge while one runs) · Hosts
- *This Mac*: Share this Mac (badge: On, Training or Paused) · Self-test

**First launch:** "Where do you want to start?" only picks the first page. Then runtime setup, then
that page. There's no "done" screen; Share this Mac has a Self-test row instead. Macs that chose
a mode before 0.2.0 skip the question: Host opens Share this Mac, Rent opens Hosts.

**Share this Mac**, top to bottom:
1. The state in words, what it means, and one switch. Errors, the lid advice (dismissable, MacBooks
   only) and "couldn't stop the job" show here, not in alerts.
2. **Current job**, only while there is one: model, step, how long ago the last step was, memory,
   **Stop job…** (asks first). It says what to do if the job looks finished.
3. **Connect a friend:** *Tailscale* or *This Wi-Fi network*, then **Copy pairing code**. The choice
   is the old "Allow LAN" (`host.allowLAN`), and now decides the address in the code: Wi-Fi uses the
   LAN address (Tailscale's if there's none). The Wi-Fi choice says the key travels unencrypted.
   If the chosen network isn't there, the page says so and what to do. Changed during a job, it says
   which network is still open until the job ends. **New key…** asks first.
4. **Limits:** memory for jobs, only on power adapter (with the 30%/40% rule when off).
5. **This Mac:** chip, memory, power, and the last Self-test.

While the page shows, the network is re-checked every 5 s. If the Tailscale address changed and no
job is running, the engine restarts to listen on it (it binds at start).

Turning sharing off during a job asks first.

**Menu bar item**, the same whatever page is open: the state; your own running job; **Share this
Mac**; **Copy pairing code** (or "Set up a connection…"); **Stop job…** during one; Open PostLab;
Quit. While training or paused the item shows that word beside the icon.

**Settings… (⌘,)** opens Share this Mac.

**Fine-tune side:**
- New fine-tune keeps what you filled in until PostLab quits, offers **Use sample** for the bundled
  dataset, says what's missing while Train is off, and lists paired hosts that can't take a job with
  the reason. **Add host…** works from here.
- A done job still holding its host says so in Jobs, in Hosts and in New fine-tune, with a way to it.
  The button is **Finish and free the host…**.
- **Save adapter…** copies the adapter where you like, so nobody drags it out of PostLab's storage.
  It can replace an earlier copy, but never a folder with anything else in it.
- A dataset that passed its check isn't checked again until the file or model changes; one with a
  problem is checked again when you choose it again or come back to the page.

## Success criteria

1. Fresh setup to a copied pairing code on one page, without the menu bar: 2 clicks with Tailscale, 3
   over Wi-Fi.
2. No control needs both the menu bar and the window.
3. Every state of sharing (off, starting, ready, training, paused, battery low, error) reads in words
   in the window and the menu.
4. The whole two-Mac test runs without typing a file path.
