# Tasks: 0.6 (plan: [plan-0.6.md](plan-0.6.md))

Approved 2026-12-28, recipes (Phase 4, K1–K7) and connections (Phase 5) on 2026-12-29.

Each task ends with its tests passing, the whole fast test suite passing, and the app still building.
Python: `(cd python && uv run --all-extras pytest tests -q)`. App: `cargo test --manifest-path desktop/Cargo.toml --workspace` and `npm --prefix desktop test`.

## Phase 1: A Tinker script trains

### E1: The same numbers as on Tinker
- [x] A session can be made with `lora_alpha`. Without it the scale stays 20, so the app's jobs train as before (not digit for digit: the starting weights are drawn in a new way)
- [x] Starting weights depend only on the seed and each layer's name: the same with other layers left out, or in another order
- Files: `engine/session.py`, `types.py`, `tests/engine/test_session.py`. Needs: nothing. Size: S
### E2: Probabilities of a given text, and ending without forgetting
- [x] The engine gives each token's probability for a text, with the base model or a named saved adapter; training is untouched by it
- [x] A session can end and keep its saved states; `from_state` continues from them
- Files: `engine/sampling.py`, `engine/app.py`, `types.py`, tests. Needs: nothing. Size: M
### T1: A script trains through the gateway
- [x] `tinker` 0.43.0 creates a client, trains 20 steps on the tiny model, and gets the same losses as the engine used directly (within 1e-6)
- [x] Calls sent without waiting run in the order they were made
- [x] Refused: a wrong key, another `Host`, a request from a web page
- Files: `gateway/{__main__,api,wire,runs}.py`, `gateway/proto/`, `tests/gateway/`. Needs: E1. Size: M
### T2: Big batches and custom losses
- [x] 128 examples go out in groups, and gradients match one uncut batch within 1e-5 (float32)
- [x] The group size is chosen from memory measured on the M2 with 0.6B, 1.7B and 4B; the numbers are written down here

  Measured 2026-12-28, M2 with 8 GB, rank 32. "Kept" is what each trained token holds until its gradients are done; a batch that would
  fill over half of the room is trained the lean way, which works layers out a second time instead of keeping them.

  | Model (4-bit) | Loaded | Kept per token | Kept, lean | Assumed by the code (full, lean) | Tokens at once |
  |---|---|---|---|---|---|
  | Qwen 3 0.6B | 0.5 GB | ~2.5 MB before, 1.8 MB now | 0.061 MB | 2.30, 0.27 MB | 2,048 |
  | Qwen 3 1.7B | 1.4 GB | 4.1 MB | 0.12 MB | 4.59, 0.55 MB | 2,048 |
  | Qwen 3 4B | 2.7 GB | not measured | 0.19 MB | 8.37, 0.82 MB | 1,588 |

  Speed: 0.6B about 190 tokens per second in full and 157 lean; 1.7B 95 and 97. **4B: no fair number.** With other apps open the Mac
  was swapping (64 tokens took 38 s), so I stopped it. It needs a run on this Mac with everything else closed (M2, Checkpoint B).
- [x] A connection cut inside a batch counts no group twice; `forward_backward_custom` matches plain autograd
- Files: `gateway/runs.py`, `tests/gateway/`. Needs: T1. Size: M
### T3: Save, resume, sample
- [x] `save_state` and both ways to resume, `save_weights_for_sampler`, `sample`, `compute_logprobs` for the state it names
- [x] Every public method of the SDK either works or is refused with its reason. The test fails if a method is on neither list
- Files: `gateway/api.py`, `gateway/runs.py`, `tests/gateway/`. Needs: E2, T2. Size: M

### Checkpoint A: Tinker's own code, unchanged
- [x] The cookbook's supervised loop with the real Qwen 3 0.6B on the M2: held-out loss lower after 50 steps, at the learning rate it advises
- [x] The adapter loads in stock `peft` with the same tokens at temperature 0

  2026-12-28: 50 steps in 150 s, batch 8, learning rate 7.5e-4 (the cookbook's for Qwen 3 8B; it has none for 0.6B). Held-out loss 2.33 → 0.44,
  measured a second time with stock `peft`. Lowest at step 10 (0.40): a small dataset, so it then learned it by heart. Engine and gateway on one Mac, no network.

## Phase 2: In the app

### T4: Asks for a Mac
- [x] The gateway asks on stdout and gets a Mac on stdin; one that refuses before the first step is replaced by the next
- [x] With none, the script gets the reason for each. A second run is told which one is going
- Files: `gateway/__main__.py`, `gateway/runs.py`, tests. Needs: T3. Size: S
### T5: When things go wrong
- [x] A test for every row of the spec's table: a cut changes no loss (three of 0.4 s; the real 30 s one is in Checkpoint B); unplugged; stopped by the host; a script that vanished; the user's Mac asleep for a long time; a call sent twice
- [ ] The user's Mac really asleep for a few minutes: only by hand (Checkpoint B)
- [x] The run writes `job.json` and `progress.jsonl` as jobs do. No examples and no keys are in them, or in the log
- [x] At the end the newest named adapter is on this Mac and the host is free
- Files: `gateway/runs.py`, `gateway/api.py`, tests. Needs: T4. Size: M
### T6: The app runs the gateway
- [x] Runs while PostLab is open, comes back by itself if it stops, and says so if port 8791 is taken
- [x] The key is in the Keychain; **New key…** ends the old one (its button comes with T8)
- [x] A Mac is picked by the same rules as for a job, and forms and scripts never both take one
- Files: `core/src/{gateway,app,lib}.rs`, `core/tests/gateway.rs`. Needs: T4. Size: M
### T7: A run in Jobs
- [x] It appears within 2 s, each step within 1 s; **Stop** gives the script an error that says so
- [x] Try it and Finish work as for a job; jobs from before 0.6 still open
- Files: `core/src/{jobs,events,view}.rs`, `core/tests/jobs.rs`. Needs: T5, T6. Size: M
### P0: Mockup
- [ ] The start page and a run's page with recorded numbers, clickable, as SPEC-dashboard lists them. The user has seen it and said yes
- Files: an artifact, no app code. Needs: nothing. Size: S
### T8: The start page and Jobs
- [x] **Use a recipe**, one list with **Open the code**, and **Use your own code**, everything with **Copy**, **New key…** in Advanced; today's form one click away
- [x] Jobs with state, name, Mac, step, loss and small curve
  - Built from the mockup's version 3. The user wants to change the look later, so P0 stays open
- Files: `ui/src/pages/{Start,NewJob,Jobs}.tsx`, tests. Needs: P0, T7. Size: M
### T9: A run's page
- [x] Every part and state in SPEC-dashboard, Basic and Advanced; held-out loss as a second line; no invented total or time left
- [x] "Where the time went" names the right cause when script, network or Mac is slowed on purpose
- [x] 10,000 steps open within a second; charts readable as tables
  - Checked with recorded numbers, not yet with a live run (Checkpoint B). The look is provisional, like the start page's
- Files: `engine/app.py`, `gateway/runs.py`, `core/src/{jobs,events}.rs`, `ui/src/pages/Job.tsx`, `ui/src/Curve.tsx`, tests. Needs: P0, T7. Size: L

### Checkpoint B: All together on this Mac
- [x] App, gateway, iroh and a real engine: a recipe and an unchanged `import tinker` script start, are seen live, survive a cut, end, and their adapters are here
  - `cargo test -p postlab-core --test scripts_real -- --ignored`, 2026-12-29, Qwen 3 0.6B: the recipe lost the network for 35 s, was killed and continued, and ended with the same 12 losses. The script ran calmly; only the recipe was cut
  - It found: a killed or failed recipe said "Done". Fixed
  - A recipe was in the app 3.6–4.2 s after it was started. Since 2026-12-30 `launch()` tells PostLab at once, so it's 1.2 s, and a run that
    ends before it has a Mac says why
- [ ] Looked at in the real app (it has one look, dark)
  - The start page, Jobs and a finished run's page, 2026-12-29. Open: watching a live run in the window

## Phase 3: Models

### M1: Tinker's names
- [x] Every name in SPEC-models works from a script; the engine gets its 4-bit version (the run's page says so with T9)
- [x] Known but impossible ones say why; one that's too big names the nearest that fits; only models that fit an online Mac are listed
- Files: `postlab/models.py`, `gateway/api.py`, `core/src/words.rs`, tests. Needs: T1. Size: M
### M2: Each model checked
- [x] `scripts/check-model.py` does the three checks of SPEC-models; results in `docs/models.md`
- [x] Run on the M2 for each one that fits it. The others say "Not tested by us" until a bigger Mac has run them
- Files: `scripts/check-model.py`, `docs/models.md`. Needs: T3, M1. Size: S

## Phase 4: Recipes

### R1: The same interface
- [x] Models, datasets, `TrainConfig` and recipe settings for our models. A test compares names, arguments and settings with `modal-dojo` 0.1.3
- [x] Each setting works, is said to be PostLab's to decide, or is refused by name. Dataset rows equal Dojo's
- Files: `dojo/{config,data,models,recipes}.py`, `tests/dojo/`. Needs: M1. Size: M
### R2: A fine-tuning recipe trains
- [x] `launch()` returns at once and the run goes on by itself; `done`, `wait`, `result`, `from_id` from another script
- [x] Only the assistant's words count, checked for each chat format; the loss is averaged Dojo's way
- [x] `eval_dataset` works: held-out loss before, after and every `eval_interval` steps, without changing the training
- [x] Installs into a fresh Python with the command the start page shows
  - Tried with pip and the wheel, 2026-12-28. Again with the real app: Checkpoint B
- Files: `dojo/{run,train_sft}.py`, tests. Needs: R1, Checkpoint A. Size: M
### R3: Stopping and carrying on
- [x] `resume_from_checkpoint` starts a new run with a fresh optimizer, schedule and count
- [ ] An interrupted run carries on with everything kept, by itself after sleep, or with **Continue** and `postlab run resume`; same weights as one never stopped
  - Done: by itself after a lost Mac or a restarted PostLab, and `postlab run resume` and **Continue** after a kill, with the same losses (Checkpoint B). Open: a real sleep, by hand
- [ ] `launch()` and the page say that the run needs this Mac; a state that's gone gives a clear message
  - Done, except a look at the page with a real run (Checkpoint B)
- Files: `dojo/{run,train_sft}.py`, tests. Needs: R2, T5. Size: M
### R4: Afterwards
- [x] `checkpoints`, `Endpoint.launch(...).chat(...)`; `postlab run list · get · recipe · logs`; `postlab skills install`, tried with a real coding agent and one sentence
  - 2026-12-30: an agent with only the skill and the start page's sentence turned the user's file into the right form, trained Qwen 3 0.6B, compared one pass with five by held-out
    loss, and asked the result a question that wasn't in the data. What it stumbled over is fixed: empty `<think>` tags in answers (also in **Try it**), a loss shown as `0.000`,
    little or repeated data that nobody mentioned, and three gaps in the skill
- [x] The fine-tuning guide's samples run with only the import changed
  - `scripts/guide-samples.py` on Qwen 3 0.6B, 2026-12-30: a run watched for checkpoints, an endpoint asked two at a time, a run from a checkpoint. What the guide says
    about Modal's own servers (`CustomDeployment`, volumes) isn't PostLab's
- Files: `dojo/{endpoint,cli}.py`, tests. Needs: R3, T7. Size: M

### K1: Our names
- [x] `postlab/dojo` is `postlab/training`; everything is imported from `postlab`; errors and messages have our names
- [x] A test finds outside brands in public names, messages, the command's output, the agent's instructions and the app's texts
- [x] A `modal-dojo` script still runs with only its import changed
- Files: `training/`, `postlab/__init__.py`, `tests/training/`. Needs: R4. Size: L, mostly moving
### K2: Own code
- [x] `import postlab` has the same classes as `tinker` 0.43.0. Our older client is inside, for the form only
  - `Checkpoint`, `CheckpointType` and `TrainingRun` are the recipes' own; the SDK's are in `postlab.types`
- [x] Address and key are found by themselves, from a file only this user can read; `TINKER_…` comes first if set
- [x] `postlab start my_script.py` runs an unchanged `import tinker` script, passes on its arguments and its exit code
- Files: `postlab/__init__.py`, `training/{connect,cli}.py`, `core/src/{gateway,app}.rs`, tests. Needs: K1. Size: M
### K3: Your data
- [x] `dataset="file.jsonl"`: the same examples as the form makes of it; a bad line is named by number before anything starts
- [x] A tenth is held back, at most 100, unless `eval_dataset` or `hold_back=0`; same weights as with those rows left out by hand
- Files: `training/{data,config}.py`, tests. Needs: K1. Size: M
### K4: Chat, and from a recipe to code
- [x] `recipes.Chat()` with settings for each model; `postlab recipes list` and `copy`
- [x] The copied file is under 150 lines, and unchanged gives the same weights, carried on included
- Files: `postlab/recipes/__init__.py`, `training/recipes/chat.py`, `training/cli.py`, tests. Needs: K2, K3. Size: L
### K5: Preferences
- [x] Trains on pairs; the loss matches the published formula worked out on its own; the share of held-back pairs ranked right is shown
- Files: `training/recipes/preferences.py`, tests. Needs: K4. Size: M
### K6: Teacher
- [x] The teacher answers each question once, with a long prompt or as another model; then it trains as Chat does; a break doesn't ask again
- Files: `training/recipes/teacher.py`, tests. Needs: K4. Size: M
### K7: Proven
- [x] `scripts/prove-recipe.py` does the three runs of the spec's rule and writes the result to `docs/recipes.md`
- [ ] Chat, Preferences and Teacher pass on Qwen 3 0.6B, or stay "later"; other models one run each, as far as they fit this Mac
  - Proven: Chat and Teacher, 3 of 3 each. **Preferences stays "later":** with 180 pairs and a learning rate of 3e-4 the share ranked right stayed at 55%, and held-out loss rose from 0.69 to 1.08. It needs more pairs or gentler settings, and a Mac with more room
  - Open: every other model
- Files: `scripts/prove-recipe.py`, `docs/recipes.md`. Needs: K4–K6. Size: M

## Phase 5: Connections

Approved 2026-12-29, with [SPEC-connections](../spec/SPEC-connections.md). The pages (N8) wait for a yes to the mockup (N7).

### N0: Tries
- [x] Throwaway code: a card signed in Rust is checked in Python, and its Mac IDs are the ones iroh reports. Sealing works with the ID alone; Python never has to open one
- [x] The engine is told who each connection belongs to, with 8 callers at once and none mixed up
- Files: `.context/tmp/` only; the result goes into the spec. Needs: the user's yes. Size: S
### N1: Who's calling
- [x] The borrowing side keeps its ID over restarts; both of a Mac's IDs are in the Keychain
- [x] A host closes a stranger's connection before the first request, and one that has just been removed within 5 seconds, without a restart
- Files: `net/{accept,dial,endpoint,host}.py`, `postlab/link.py`, `tests/net/`. Needs: N0, Checkpoint B. Size: M
### N2: Whose run it is
- [x] Every session and saved state belongs to a person. For another person it doesn't exist, also with the right ID, for every call the engine has
- [x] Ending a connection stops that person's run and deletes its data; nobody else's is touched
- [x] After a run with a marked example, the mark is in no file or log of PostLab's on the host
- [x] `/v1/info` gives PostLab's version
- Files: `engine/{app,checkpoints}.py`, `_types.py`, `net/accept.py`, `tests/engine/`. Needs: N1, T9. Size: M
### N3: IDs, cards and the list
- [x] A person's ID, cards and connections are kept over restarts. Refused: a forged card, an older one, one with somebody else's Mac
- Files: `core/src/{identity,card,connections}.rs`, `core/tests/connections.rs`. Needs: N0. Size: M
### N4: Mailboxes
- [x] Requests need the current link, the rest a stamp; only the owner can fetch; gone once fetched or after 30 days; limits kept
- [x] The page behind the link opens PostLab or offers the download, and sends the ID nowhere
- Runs locally. Deploying is asked for in D2
- Files: `service/src/{index,page}.ts`, `service/test/`, `service/wrangler.jsonc`. Needs: N3. Size: M
### N5: Ask, accept, disconnect
- [x] Two PostLabs connect through a local service with either one off at each step; two who ask each other are connected at once
- [x] Never connected without an Accept: tested with a service that swaps, repeats, holds back and makes up messages
- [x] Decline, New link and Disconnect do what the spec says, also with the other Mac off
- Files: `core/src/{connections,mailbox}.rs`, `core/tests/{connections,mailbox}.rs`, `core/tests/people/`. Needs: N2, N3, N4. Size: L
### N6: Instead of the list
- [x] Jobs, scripts and recipes go to connections' Macs only, by the same rules for picking; a Mac that's off stays on the page
- [x] The old list, pairing codes, **Add host** and the key between people are gone from app and engine; jobs from before 0.6 still open
- Files: `core/src/{app,hosts,pick,sharing}.rs`, removes `core/src/{group,pairing}.rs` and `net/code.py`, tests. Needs: N5. Size: L
### N7: Mockup
- [x] Clickable: setup with name and link, a request with its number, the Connections page empty and with people, Share this Mac. The user has seen it and said yes (2026-12-29: good enough for now; the look will change later)
- Files: an artifact, no app code. Needs: the user's yes. Size: S
### N8: The pages
- [x] Connections instead of Hosts; a notification for a request; opening or pasting a link; name and link in setup; the new words on Share this Mac
- [x] It says that a Mac's owner could read your examples, and never shows whose run keeps a Mac busy unless it's yours or on your Mac
  - Looked at with two real apps on this Mac. macOS asks for permission in a signed build; the notification itself is still to be seen (D2)
- Files: `ui/src/pages/{Connections,Setup,Share}.tsx`, `src-tauri/src/main.rs`, `src-tauri/tauri.conf.json`, tests. Needs: N6, N7. Size: L
### N9: Your other Macs
- [x] A second Mac is added with a link that works once, and removed again; everybody connected has it, or loses it, without a new request
- Files: `core/src/connections.rs`, `core/src/connections/own.rs`, `ui/src/pages/Connections.tsx`, `service/src/page.ts`, tests. Needs: N8. Size: M

### Checkpoint N: Connections on this Mac
- [x] You, Rahul and Priya, with real engines, iroh and a local service: your run goes to either; nothing of Rahul's reaches Priya or the other way round (`three_real`)
- [x] 50 connections with 2 Macs each, 20 coming and going, simulated. It sets the new limit in `accept.py`: 320
- [x] The service down: everything works but connecting with someone new (also in `three_real`)
- [x] Looked at in the real app (it's always dark)

## Phase 5b: Peer to peer, invite links and the welcome page

Spec: [SPEC-connections](../spec/SPEC-connections.md). Approved 2026-12-29. `core/` is `desktop/crates/core/`.

### L1: Always listening
- [x] The helper runs and listens as long as PostLab does, also with sharing off and nobody connected; it's started again if it dies
- [x] Known Macs keep one connection, also when both start at once. A stranger can hand over one message of 4 KB and nothing else; many or slow ones never keep a known Mac out
- Verify: `pytest tests/net`, `cargo test`. Files: `net/{peers,dial,endpoint}.py`, `link.py`, `core/src/{link,app}.rs`, tests. Size: L, as two commits: known Macs, strangers
### L2: Who's online, at once
- [x] Changes are told at once; Offline after 3 s without a beat; sharing off looks Offline; `yours` only to whose run it is
- [x] The app no longer asks anybody every 5 seconds; picking a Mac, scripts and jobs go by the live state, also with the window closed
- [x] Measured: battery and CPU with 1, 50 and 300 Macs, and nobody goes Offline during real training or in 10 minutes in the background
- Verify: `pytest tests/net`, `cargo test`, the measurements written down in the spec. Files: `net/peers.py`, `core/src/{hosts,sharing,app,pick,view}.rs`, tests. Needs: L1. Size: L, as two commits: telling, using
### L3: Sleep, wake and Wi-Fi
- [x] Goodbye before sleep and on quitting; after waking or a new network it contacts everybody again by itself
- [x] Killed, or frozen for 8 and 38 s (iroh itself gives up after 30): Offline within 5 s, back within 5 s
- Verify: tests with real iroh. Real sleep at Checkpoint L. Files: `core/src/platform/macos_power.rs`, `core/src/power.rs`, `net/peers.py`, tests. Needs: L2. Size: M
### L4: Messages that arrive
- [x] Every message goes from Mac to Mac, to the main Mac, and is kept until the app there has saved it: with either off, the wrong Mac on, a crash before saving, months later
- Verify: `cargo test`, `three_real`. Files: `core/src/{connections,mailbox,link}.rs`, `core/src/connections/own.rs`, `core/tests/people/`, tests. Needs: L1. Size: M
### L5: Press, and connected
- [x] The link names the Mac to reach. Connect on an open invitation connects both without another yes; it works once, for 7 days, at most 20 open; Offline until both are on
- [x] Two at once, used, ended, cancelled, your own, both inviting each other: each does what the spec's table says
- [x] Another Mac of yours joins the same way, without a number
- Verify: `cargo test`, `three_real`. Files: `core/src/connections.rs`, `core/src/connections/own.rs`, tests. Needs: L4. Size: M

### Checkpoint L-a: The core
- [x] Three people with real engines connect by invitation, with no service running (`three_real`); a security review of what strangers reach; all fast tests pass
  - Found on the way: a recipe that tried again after a failed call showed **Stopped by you** meanwhile, and **Stop** between two tries was lost. Both fixed

### L6: The page behind the link
- [x] One plain file. With PostLab: **Open PostLab**. Without: **Download for Mac** starts the download itself (a release then also has a file whose name doesn't change)
- [x] On a phone: **Send to my Mac** and **Copy link**, and the invitation stays unused. The page contacts nothing
- Verify: `npm test` in `page/`; looked at in Safari, Chrome and at a phone's size. Files: `page/`, `scripts/{release,publish}.sh`. Needs: L5. Size: M
### L7: The invitation survives the install
- [x] The page keeps it in the browser until it's handed over or 7 days old. PostLab opens that page at its first start ever, and never again
- [x] Tried from nothing in Safari and Chrome, with and without an invitation
  - With a real check build that installs itself, in Safari and in a browser built on Chrome (Dia): the invitation was there 5 s after the first start
- Verify: tests, then by hand with a check build. Files: `page/`, `core/src/{app,settings}.rs`, `src-tauri/src/main.rs`, tests. Needs: L6. Size: M
### L8: The Network page
- [x] **Network** in the sidebar and on the page. **Copy invite link**, the open links with **Copy again** and **Cancel**, your name with **Change**; "Connect with …?" with one button
- [x] People are there at once, **Offline** until connected. A notification says who is connected. Every message in the spec's table can be seen
- [x] **Add another Mac…** needs no number; the main Mac says which Mac was added
- Verify: `npm test`, `cargo test`, accessibility check. Files: `ui/src/pages/Network.tsx`, `ui/src/App.tsx`, `core/src/{app,view,action}.rs`, `src-tauri/src/{notify,menus}.rs`, tests. Needs: L2, L5. Size: L, as two commits: people, then your own Macs
### L9: The welcome page
- [x] A new Mac installs by itself and gets to **Start** with no question; an invitation can be answered meanwhile. After an update it says "Setting up PostLab"
- [x] The name comes from the Mac's account, or "My Mac" if that can't be used. Sharing is on
- Verify: `cargo test`, `npm test`, and by hand from an empty folder. Files: `ui/src/pages/Setup.tsx`, `core/src/{app,window,action}.rs`, `core/src/platform/macos.rs`, tests. Needs: L5. Size: M
### L10: The old ways go
- [x] `service/`, mailboxes, "Your link", requests, Accept, Decline, pasting, the 6 digits, asking every 5 seconds and the engine's `/v1/letters`, with their tests
- [x] What was only there for 0.5: carried-over settings, old hosts and keys, fallbacks for older versions
- Verify: all tests; a search for the old words finds nothing. Needs: L6–L9. Size: L, as two commits: the service and requests, then 0.5

### Checkpoint L: You try it
- [x] Two real apps on this Mac with no service: invited, connected, disconnected; a second person with the same link is refused
  - After a crash the other one said Offline within 2.6 s, and everything was back a few seconds after opening it again
- [x] Screenshots of every page for the user, and their yes before L11: "good for now" on 2026-12-30, so the look may still change
- [x] A second Mac loses its network, freezes, quits and crashes, and we see how fast it shows. In a virtual Mac, as the user suggested; the numbers are in the spec
  - A virtual Mac can't sleep, and it stands still when this Mac does. So closing the lid is tried in D2, on two real Macs

### L11: Docs
- [x] SPEC-app-window, SPEC-app-shell, SPEC-network, SPEC-engine, SPEC-group, the map, README and `docs/two-mac-0.6.md` say what's there now
- Needs: Checkpoint L. Size: S

## Phase 6: Real Macs

### D1: Docs
- [x] README and a page on running your own code; how to test it on real Macs, step by step
  - `docs/training-from-code.md` (its code is what the real test runs), `docs/two-mac-0.6.md`, README
- Needs: T9, M2, K7, Checkpoint N. Size: S
### D2: On our real Macs
- [ ] SPEC-gateway's success criteria 1–6, on every connected Mac; an 8B on the 16 GB one
- [ ] SPEC-connections' success criteria 1–10, between real homes, everyone connecting by link
- [ ] A lid closed and opened again: Offline within 2 s, back within 5 s of having internet
- [ ] Before this: ask to put the page online, to build and to publish. Needs: the friend's Mac
- [ ] Ask to delete the old list in Cloudflare (`postlab-list`)

### Checkpoint C: Done
- [ ] All criteria met or listed as open here. SPEC-group, SPEC-network, SPEC-app-window and SPEC-gateway say what's there now. Then: the plan for `movable-runs`
