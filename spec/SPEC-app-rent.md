# Spec: app-rent — V1

Status: **approved** 2026-12-20. Module id: `app-rent`. Depends on `app-shell`, and inherits its
Tech Stack, Commands, Structure, Code Style and Boundaries. Uses recipes Amendment A1
(`chat`, `close`, `--validate-only`).

## Objective

The Fine-tune pages are the renter's side of the window ([SPEC-app-window](SPEC-app-window.md)). You pair with a host, start a fine-tune without
writing code, watch it train, get the adapter, and chat with the result next to the
original model.

## Behavior

**Sidebar, under Fine-tune:** New fine-tune · Jobs · Hosts.

**Hosts**
- **Add host:** paste a pairing code, and give the host a name if you like. Left empty, the name
  becomes its chip and memory once it answers. The pencil renames it later; names never leave this Mac.
  The app calls `GET /health`, then `GET /info`, and shows chip, memory, online or offline, busy, and
  on-battery status. The endpoint ID and name are saved in `UserDefaults` (`rent.hosts`) and the key in
  the Keychain (account `rent-host-<id>`). Pairing again with the same Mac replaces the key (after New
  key on the host). A bad code says what's wrong (`spec/fixtures/pairing_codes.json`) and how to fix it.
- **How it connects** (0.3, SPEC-network): `LinkModel` runs `postlab.link` while any host is paired and
  gives each host a port on `127.0.0.1`, which status, jobs, Try it and Finish use. If the helper dies
  it's started again with the same ports, so a running job carries on. Online hosts say **Direct** or
  **Through a relay (slower)**.
- **Paired in 0.2:** listed as "Pair again" with **Pair again…**. The new code takes its place.
- **Statuses:** Available, "Available (on battery)" (the host allows jobs on battery), "Busy with a job" ("Waiting for you to finish" if it's our own done one, with a button that opens it), On battery (not taking jobs: the host has "only on power" on, or is an older engine), "Battery low: not taking jobs" (`battery_low`: it takes jobs on battery, but is below 40%),
  Offline (with the reason), and "Key not accepted: pair again" for a `401`. Only Available
  hosts can take a new job.
- Status is refreshed every 5 seconds, and at once when a connection drops, while Hosts or New fine-tune is showing, so a host
  that frees up appears in the form without leaving it.
- **Remove** a host.
- The app calls only `/health` and `/info` directly. Everything
  else goes through Python.

**New fine-tune**
- **Form:**
  - Host (online hosts only);
  - Base model: a text field with suggestions, each showing about how much memory it
    needs: `mlx-community/Qwen2.5-0.5B-Instruct-4bit` (~1 GB),
    `…Qwen2.5-1.5B-Instruct-4bit` (~2 GB), `…Qwen2.5-7B-Instruct-4bit` (~6 GB). Models
    that won't fit in the host's memory cap are greyed out;
  - Dataset (a `.jsonl` file picker, or **Use sample**: the bundled pirate examples);
  - Steps (default 100).
  - Advanced: batch size 4, learning rate 1e-4, rank 32.
- Choosing a dataset runs `sl_basic --validate-only` and shows "120 examples · 31k tokens
  · 0 truncated", or the first error with its line number.
- **Train** launches `sl_basic` through `ProcessRunner`.

**Job view**
- A live loss chart (`step.loss` by step), plus step N/M, tokens per
  second, and an ETA.
- Checkpoint markers on the chart, and a "Resumed from step N" banner when it happens.
- A log pane (collapsed by default) and a **Cancel** button. Cancel sends SIGTERM and keeps
  reading: the recipe closes its host session and says `cancelled` (SPEC-recipes A2), and
  the view says "Cancelling…" until then (SIGKILL after 30 s). The host is free right
  away. Quitting the app mid-job gives the recipe only 2 seconds.
- **A job that failed or was cut off** (PostLab crashed, the Mac was turned off) leaves its
  session open on the host. PostLab closes the last one the job opened (`session`,
  SPEC-recipes) as soon as that host is online and a page shows hosts. The host's 30-minute
  idle unload covers a renter who doesn't come back.
- After `done` the host stays Busy until **Finish** (T23) or its idle unload, because
  Try it samples from the open session (SPEC-recipes A1).
- **When done:** **Save adapter…** (copies the folder where you choose) and **Show in Finder**, the final vs first loss, and
  the compare results, if eval prompts were given.

**Try it**
- Opens a side-by-side chat. Each message goes to `postlab.recipes.chat`, a helper kept
  running while the pane is open, and the answers show in two columns: **Original** and
  **Fine-tuned**.
- A banner says the host keeps the job's data, and takes no other job, until you finish.
- **Finish and free the host…** runs `postlab.recipes.close`.
- Notes (T23):
  - Each message is asked on its own; earlier turns aren't sent along.
  - The host comes from Hosts, by the endpoint ID in the job's `job.json` (`host_id`). If that host was removed, the
    job says to pair again.
  - Finish asks first. Its time is saved as
    `finished_at` in the job's `job.json`, so the job shows Finished from then on.
  - The app remembers an open job's details, so Finish still works if the job's folder is
    moved out of PostLab's storage while it's open (the two-Mac test: Show in Finder, then a
    drag to the Desktop). After that the job is no longer listed: put the folder back in
    `rent/jobs/`.
  - If the host is offline, Finish fails after the SDK's 60-second retry budget, and it
    can be tried again.

**Jobs**
- A list of past jobs with date, host, model, status, and final loss. Clicking one opens
  its job view, read back from `<out>/progress.jsonl`, which the app saves as the job
  runs.
- A done job that wasn't finished says its data is still on the host.
- **Delete** removes the local job folder.

**Errors:** every `error` event is shown in plain language, with the code in small text.
Examples: `insufficient_memory` → "The host doesn't have enough memory for this model.
Try a smaller one." `on_battery` → "The host Mac was unplugged." `low_battery` → "The host Mac's battery got
low." (From 0.4.1 those two show only with a 0.4.0 host. Otherwise the job says **Waiting**, why, and which
step it will carry on from.)

**A host that can't be reached mid-job** (0.5): the job says **Waiting** and "Can't reach …" as soon as the app's own
question to that host gets no answer, 10 to 15 seconds after the drop. The recipe only hears of it when iroh gives the
connection up, after 30 seconds. Nothing is resumed: the job goes on where it was. It fails with `unavailable` when
the SDK's 60 seconds of retries are over (SPEC-sdk).

## Testing strategy

- **Unit:**
  - parsing pairing codes (the fixture shared with Python), names, and hosts saved by 0.2;
  - the connection helper: killed, a port taken meanwhile, failing at start (a fake one);
  - the "fits in memory" rule for model suggestions;
  - the job view model fed a recorded `progress.jsonl` fixture gives the right chart
    points, ETA and final state;
  - every error code maps to a plain-language message;
  - the Try it model matches answers to requests by `id`.
- **Manual** (`docs/manual-test.md`): the full two-Mac flow in success criterion 1;
  turning Wi-Fi off for 30 seconds mid-job leaves the chart paused, then it continues;
  cancelling mid-job and then running a new job works.

## Success criteria

1. **The V1 two-Mac test:** pair with the friend's Mac, then train the pirate dataset for
   50 steps, watch the loss go down, download the adapter, and see pirate answers only in
   the Fine-tuned column of Try it. No terminal is used on either Mac.
2. A 30-second network drop mid-job doesn't fail the job.
3. Finish deletes the session's files on the host, which can be checked in the host's
   `…/host/sessions/` folder.

## Out of scope (deferred)

- Writing custom training loops in the app (that's what the SDK is for), notebooks.
- Merging the adapter into a full model, GGUF export, and uploading to the Hugging Face
  Hub.
- Several hosts per job, queues, and cost estimates.
