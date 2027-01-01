# To do: four parts

Only for this change: [plan](plan.md), [spec](../../spec/SPEC-four-parts.md). Everything else that's open is in [the other list](../todo.md).
In this order, before 0.7 is published. For every task: the tests, ruff, and `scripts/check-docs.py`.

- [x] **0. How it is now.** All tests, and the reference run for seed 0, on this Mac and this commit: what later ones are compared with
- [x] **1. No chat for other programs.** `chat.py` and its docs go, and `openai` and `anthropic` from the tests. Still tested: a script samples without training, its Mac is given back after 5 minutes, and a run gets it sooner
- [x] **2. No copying and uploading.** `copy_weights` and both upload calls are refused. Still tested: an adapter is downloaded and loads in PEFT
- [x] **3. No sessions and timelines.** `trace.py` and the calls for sessions go, and projects change nothing. Still tested: `tinker run list`, and `tinker checkpoint list`, `info`, `download`, `set-ttl` and `delete`
- [x] **4. "Tinker-compatible".** The word "parity" is gone from every file but the spec. The page and its test have new names, its spec is part of SPEC-gateway, and every link leads there
- [x] **5. `net/` is `tunnel/`.** Folder, tests, spec and module. Nothing else imports iroh, and a test checks it
- [x] **Checkpoint A**
- [x] **6. `runs/` begins.** `runs.py`, `shelf.py`, `journal.py` and `shown.py` move there. `Script` and `Saved` get a file that needs neither, so the circle is gone
- [x] **7. `network/` begins.** `team`, `plan`, `ways`, `sharing`, `helping`, `answers`, `batches`, `place`, `keep` and `state_files` move there. A test reads the imports, with a list of what still crosses a border
- [x] **Checkpoint B**
- [x] **8. Picking in Python.** `pick.py` and `speeds.py`, with every case of the Rust tests and the same answers
- [x] **9. The app says which Macs are there.** It sends the whole list whenever it changes, and answers as before too
- [x] **10. Network picks.** From that list: a Mac, a helper, or several together. `need_mac`, `need_helper`, `room`, `pick.rs` and `speeds.rs` go. Scripts and the app say the same words when there's no Mac
- [x] **11. Waiting and lending.** Whose turn it is, and a quiet run that lends its Mac, are Network's. Runs only says which runs belong together
- [x] **Checkpoint C**
- [x] **12. Helpers.** Who else writes or trains is Network's. A run asks for answers and a step, and doesn't know who did them
- [x] **13. A run's way back.** The copies of its state and the calls since are kept by Network
- [x] **14. Moving.** A Mac leaves, and the run's call only takes longer. The list of what crosses a border is empty
- [x] **Checkpoint D**
- [x] **15. Gateway and Runs.** `gateway`, `movable-runs`, `progress`, `dashboard` and `rl` say how it is now: several runs at once, and RL is there. Runs has a short spec of its own
- [x] **16. Network.** `planner`, `shared-batches` and `split-model` name the files that exist, and say that Network picks. It has a short spec of its own
- [x] **17. Tunnel, Engine, Connections.** What the redesign made untrue is put right. `models` was right
- [x] **18. The app.** `app-host`, `app-rent`, `app-shell` and `desktop`: a run moves instead of ending, and the app picks no Mac. `app-window`, `design`, `release` and `auto-update` were right
- [x] **19. The pages for users.** README, `training-from-code`, `help` and the others in `docs/`, line by line against the code. Top-k logprobs do work
- [x] **20. The map and the rest.** The map begins with the four parts. `check-docs.py` also finds code files that don't exist. Fewer lines of code than at 0
- [ ] **Checkpoint E**
