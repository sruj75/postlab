# Tasks: 0.6 (plan: [plan-0.6.md](plan-0.6.md))

Approved 2026-12-28, recipes (Phase 4, K1–K7) on 2026-12-29.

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
- [ ] **Use a recipe**, one list with **Open the code**, and **Use your own code**, everything with **Copy**, **New key…** in Advanced; today's form one click away
- [ ] Jobs with state, name, Mac, step, loss and small curve
- Files: `ui/src/pages/{Start,NewJob,Jobs}.tsx`, tests. Needs: P0, T7. Size: M
### T9: A run's page
- [ ] Every part and state in SPEC-dashboard, Basic and Advanced; held-out loss as a second line; no invented total or time left
- [ ] "Where the time went" names the right cause when script, network or Mac is slowed on purpose
- [ ] 10,000 steps open within a second; charts readable as tables
- Files: `engine/app.py`, `gateway/runs.py`, `core/src/{jobs,events}.rs`, `ui/src/pages/Job.tsx`, `ui/src/Curve.tsx`, tests. Needs: P0, T7. Size: L

### Checkpoint B: All together on this Mac
- [ ] App, gateway, iroh and a real engine: a recipe and an unchanged `import tinker` script start, are seen live, survive a cut, end, and their adapters are here
- [ ] Looked at in the real app, in light and dark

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
- [ ] Installs into a fresh Python with the command the start page shows
  - Done with pip and the wheel, 2026-12-28. Open: the start page that shows the command (T8)
- Files: `dojo/{run,train_sft}.py`, tests. Needs: R1, Checkpoint A. Size: M
### R3: Stopping and carrying on
- [x] `resume_from_checkpoint` starts a new run with a fresh optimizer, schedule and count
- [ ] An interrupted run carries on with everything kept, by itself after sleep, or with **Continue** and `postlab run resume`; same weights as one never stopped
  - Done: by itself after a lost Mac or a restarted PostLab, and `postlab run resume` after a kill. Open: **Continue** (T9), and a real sleep, by hand
- [ ] `launch()` and the page say that the run needs this Mac; a state that's gone gives a clear message
  - Done: `launch()` and the messages. Open: the page (T9)
- Files: `dojo/{run,train_sft}.py`, tests. Needs: R2, T5. Size: M
### R4: Afterwards
- [ ] `checkpoints`, `Endpoint.launch(...).chat(...)`; `postlab run list · get · recipe · logs`; `postlab skills install`, tried with a real coding agent and one sentence
  - Done, except the try with a real coding agent
- [ ] The fine-tuning guide's samples run with only the import changed
- Files: `dojo/{endpoint,cli}.py`, tests. Needs: R3, T7. Size: M

### K1: Our names
- [x] `postlab/dojo` is `postlab/training`; everything is imported from `postlab`; errors and messages have our names
- [ ] A test finds outside brands in public names, messages, the command's output, the agent's instructions and the app's texts
  - Done for names, messages, the command and the agent's instructions. Open: the app's texts (T8)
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
- [ ] `scripts/prove-recipe.py` does the three runs of the spec's rule and writes the result to `docs/recipes.md`
- [ ] Chat, Preferences and Teacher pass on Qwen 3 0.6B, or stay "later"; other models one run each, as far as they fit this Mac
- Files: `scripts/prove-recipe.py`, `docs/recipes.md`. Needs: K4–K6. Size: M

## Phase 5: Real Macs

### D1: Docs
- [ ] README and a page on running your own code; how to test it on real Macs, step by step
- Needs: T9, M2, K7. Size: S
### D2: On our real Macs
- [ ] SPEC-gateway's success criteria 1–6, on every Mac in the group; an 8B on the 16 GB one
- [ ] Before this: ask to build and to publish. Needs: the friend's Macs

### Checkpoint C: Done
- [ ] All criteria met or listed as open here. Then: the plan for `connections`
