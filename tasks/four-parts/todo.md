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
- [ ] **Checkpoint B**
- [ ] **8. Picking in Python.** `pick.py` and `speeds.py`, with every case of the Rust tests and the same answers
- [ ] **9. The app says which Macs are there.** It sends the whole list whenever it changes, and answers as before too
- [ ] **10. Network picks.** From that list: a Mac, a helper, or several together. `need_mac`, `need_helper`, `room`, `pick.rs` and `speeds.rs` go. Scripts and the app say the same words when there's no Mac
- [ ] **11. Waiting and lending.** Whose turn it is, and a quiet run that lends its Mac, are Network's. Runs only says which runs belong together
- [ ] **Checkpoint C**
- [ ] **12. Helpers.** Who else writes or trains is Network's. A run asks for answers and a step, and doesn't know who did them
- [ ] **13. A run's way back.** The copies of its state and the calls since are kept by Network
- [ ] **14. Moving.** A Mac leaves, and the run's call only takes longer. The list of what crosses a border is empty
- [ ] **Checkpoint D**
- [ ] **15. Specs of Gateway and Runs.** From `gateway`, `movable-runs`, `progress` and `rl`, as they are now: several runs at once, and RL is there
- [ ] **16. The spec of Network.** From `planner`, `shared-batches`, `split-model`, and their parts of the others. It names the files that exist, and says Network picks. Trials that were only calculated go where a measurement replaced them
- [ ] **17. Tunnel, Engine, Models, Connections.** Shorter. What's in two of them is in one
- [ ] **18. The app and releases.** Six specs of what the app does become one, `release` and `auto-update` become one, `desktop` is shorter
- [ ] **19. The pages for users.** README, `training-from-code`, `help`, the Tinker-compatible page, `models`, `vision`, `two-mac`, `cloud-macs` and the backlog, line by line against the code. Known to be wrong: top-k logprobs do work
- [ ] **20. The map and the rest.** The map and `CLAUDE.md` have the four parts and ten specs. `check-docs.py` also finds code files that don't exist. In [the other list](../todo.md) only the names of specs change. Fewer lines of code than at 0. SPEC-four-parts and this folder go
- [ ] **Checkpoint E**
