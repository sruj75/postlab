# Spec: app-rent — V1

Status: **approved** 2026-12-20. Module id: `app-rent`. Depends on `app-shell`, and inherits its
Tech Stack, Commands, Structure, Code Style and Boundaries. Uses [Try it and Finish](SPEC-progress.md). Everything about runs is decided in
[Runs](SPEC-runs.md) and [Network](SPEC-network.md): the app says which Macs are there, and shows what comes back.
Jobs come from scripts, through the [gateway](SPEC-gateway.md); what a run's page shows is in
[SPEC-dashboard](SPEC-dashboard.md).

## Objective

The renter's side of the window ([SPEC-app-window](SPEC-app-window.md)). You watch your runs, get the adapter, and chat with the result next to the original model.

## Behavior

Where the pages are: [SPEC-app-window](SPEC-app-window.md).

**Other people's Macs** are on the Network page (0.6, [SPEC-connections](SPEC-connections.md)); nothing is added or asked for by hand.
- `LinkModel` runs `postlab.link` as long as PostLab is open, and gives each of their Macs a port on `127.0.0.1`, which jobs, Try it and Finish use. If the helper dies
  it's started again with the same ports, so a running job carries on.
- **Statuses:** Idle, "Idle (on battery)" (it takes jobs on battery), Training ("Your run" if it's ours, with **Open job** if a done one of ours still holds it), On battery (not taking jobs),
  "Battery low" (it takes jobs on battery, but is below 40%), and Offline. Only idle ones can take a new job.
- They're live: each Mac says how it's doing when that changes, also with the window closed. Everything
  about jobs goes through Python.

**Job view** (its parts: [SPEC-dashboard](SPEC-dashboard.md))
- **Stop** ends the run. The host is free right away, and the script gets an error that says so.
- **A job that failed or was cut off** (PostLab crashed, the Mac was turned off) leaves its
  session open on the host. PostLab closes the last one the job opened (`session`,
  [SPEC-progress](SPEC-progress.md)) as soon as that host is online and a page shows hosts. The host's 30-minute
  idle unload covers a renter who doesn't come back.
- **When done:** **Save adapter…** (copies the folder where you choose) and **Show in Finder**, and the final vs first loss.
- **Jobs of older versions** still open. Their adapter can be saved, tried and finished.

**Try it**
- Opens a side-by-side chat. Each message goes to `postlab.app.tryit`, a helper kept
  running while the pane is open, and the answers show in two columns: **Original** and
  **Fine-tuned**.
- A banner says the host keeps the job's data, and takes no other job, until you finish.
- **Finish and free the host…** runs `postlab.app.finish`.
- Notes (T23):
  - Each message is asked on its own; earlier turns aren't sent along.
  - The host is found by the endpoint ID in the job's `job.json` (`host_id`).
  - Finish asks first. Its time is saved as
    `finished_at` in the job's `job.json`, so the job shows Finished from then on.
  - The app remembers an open job's details, so Finish still works if the job's folder is
    moved out of PostLab's storage while it's open (the two-Mac test: Show in Finder, then a
    drag to the Desktop). After that the job is no longer listed: put the folder back in
    `rent/jobs/`.
  - If the host is offline, Finish fails after 60 seconds of retries, and it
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
low." (Those two show only on older jobs. Now the run goes on at another Mac, or says **Waiting** and why.)

**A host that can't be reached mid-job** (0.5): the job says **Waiting** and "Can't reach …" as soon as the app's own
question to that host gets no answer, 10 to 15 seconds after the drop. The gateway only hears of it when iroh gives the
connection up, after 30 seconds. Nothing is resumed: the job goes on where it was. If the host isn't back in 2 minutes, the run
goes on at another Mac ([SPEC-movable-runs](SPEC-movable-runs.md)).

## Testing strategy

- **Unit:**
  - the connection helper: killed, a port taken meanwhile, failing at start (a fake one);
  - the job view model fed a recorded `progress.jsonl` fixture gives the right chart
    points, ETA and final state;
  - every error code maps to a plain-language message;
  - the Try it model matches answers to requests by `id`.
- **By hand** ([two-mac.md](../docs/two-mac.md)): the full two-Mac flow in success criterion 1;
  turning Wi-Fi off for 30 seconds mid-job leaves the chart paused, then it continues;
  stopping mid-job and then running a new job works.

## Success criteria

1. **The two-Mac test:** `chat.py` trains on the friend's Mac with the pirate examples; the loss goes down, the adapter arrives, and only the Fine-tuned column of Try it talks like a
   pirate.
2. A 30-second network drop mid-job doesn't fail the job.
3. Finish deletes the session's files on the host, which can be checked in the host's
   `…/host/sessions/` folder.

## Out of scope (deferred)

- Writing training loops in the app (they're your scripts), notebooks.
- Merging the adapter into a full model, GGUF export, and uploading to the Hugging Face
  Hub.
- Cost estimates.
