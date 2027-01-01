# Spec: four parts — V1

Status: **approved** 2027-01-01, with its [plan](../tasks/four-parts/plan.md), to be done before 0.7 is published. It changes how the code is laid out in
[SPEC-gateway](SPEC-gateway.md), [SPEC-movable-runs](SPEC-movable-runs.md), [SPEC-planner](SPEC-planner.md) and [SPEC-network](SPEC-network.md), takes three things out, and leaves fewer and shorter specs.

## Objective

Somebody who opens the code finds out in a minute which part does what, and can change one without reading the others. For people who use PostLab, nothing changes but the three things below.

```
your script ─▶ GATEWAY ─▶ RUNS ─▶ NETWORK ═══ tunnel ═══▶ ENGINE
                            │        ▲                    on each Mac
                 what to show        │ which Macs are there
                            └▶ the app
```

| Part | Its one job | It doesn't know |
|---|---|---|
| **Gateway** | Turns Tinker's calls into ours, and our answers into Tinker's | Which Macs there are |
| **Runs** | Keeps each run's calls in order, its saved states and its page | That there's more than one computer |
| **Network** | Makes many Macs look like one: picks, shares, splits, moves, gets help | What Tinker is |
| **Engine** | Does the maths on one Mac | Who decided what it does, and why |

The **tunnel** carries the calls from Mac to Mac, and knows nothing about training.

Gateway, Runs and Network are one program on the user's Mac, `python -m postlab.gateway`, as today. They're parts of the code, not new processes.

**We say Tinker-compatible:** a training script written for Tinker runs here. Something is built because a script needs it to train, not because Tinker has it.

## What's taken out

No training script of Tinker's cookbook needs any of it. A script that asks for it is told at once that PostLab doesn't support it.

| Out | What's still there |
|---|---|
| **Chat for other programs:** `/v1/chat/completions`, `/v1/messages`, `/v1/models` | **Try it** in the app, and `sample` in a script, also without training |
| **Copying and uploading:** `copy_weights`, and bringing in an adapter from elsewhere | Saving, going on from a state, and downloading an adapter |
| **Sessions and timelines:** listing, searching and sorting sessions into projects, and the timeline of a script | The app shows every run and where its time goes. Runs and states can still be listed, searched, deleted and given an end |

A script may still name a project, as it may on Tinker. It changes nothing here, and the page for users says so.

## How it is today

- **`gateway/runs.py` has two jobs** in 1,494 lines: the runs, and, in about a third of it, their Macs.
- **Five places pick Macs together:** `pick.rs` in the app, and `__main__.py`, `runs.py`, `sharing.py` and `plan.py` in the gateway.
- **When a Mac leaves, the run itself** asks for another, brings its state there and does its calls again.
- **A circle:** `runs.py` and `shelf.py` need each other.

What's good stays: `team.py` already makes several Macs look like one for a step, and Tinker's format is read in few files. Network grows out of `team.py`.

## How it will be

```
python/src/postlab/
  gateway/   __main__ · api · wire · shelf_api · recordings · proto/
  runs/      run (one) · runs (all of them, and their scripts) · shelf · journal · shown
  network/   network (what a run sees) · pick · moving · team · plan · ways · sharing · helping ·
             answers · batches · place · keep · state_files · speeds
  engine/    as it is
  tunnel/    what `net/` is today
```

**What a run sees of Network** is one computer that never goes away. Names may still change while building; that there's nothing else may not:

```python
class Computer:
    """All the Macs of one run. A call takes longer when one leaves, and that's all its run notices."""

    async def begin(self, start: Start) -> None: ...  # a new adapter, or a saved state
    async def forward_backward(self, ask, forward_only) -> ForwardBackwardOutput: ...
    async def optim_step(self, params) -> OptimStepResponse: ...
    async def sample(self, weights, ask) -> SampleResponse: ...
    async def save(self, kind, name) -> Kept: ...  # comes to this Mac by itself
    async def end(self) -> None: ...
```

- **Errors:** it raises only what the script has to hear: no Mac can do it, or the user stopped it. "That Mac is gone" never gets out of Network.
- **The run's page** still says where it trains and why it waits. Network reports that as it happens, and Runs writes it down.
- **A quiet run lends its Mac** to another run of the same script, as today. Runs says which runs belong together and when one was last asked. Network decides.

**The app only says which Macs are there.** Whenever that changes, it sends the whole list: each Mac's name, address and key, and what it said about itself.
Network picks. So `pick.rs` and `speeds.rs` leave the app, and their rules and words move to `pick.py` and `speeds.py` unchanged. The app no longer answers
`need_mac`, `need_helper` and `room`; whether a run may use the user's own Mac is still asked in the app.

**Names:**

| Today | Then |
|---|---|
| The word "parity", in 14 files | Gone. The page for users says what's Tinker-compatible, and the module's spec becomes part of `gateway` |
| `net/`, and the module `network` | `tunnel/`, and the module `tunnel` |
| – | The module `network` is the new part |
| The app's page "Network" | The same: it shows the people whose Macs make up the network |

## The documents

There are 21 specs with 2,800 lines, one for each thing as it was built. To learn how a run finds its Macs, you read six of them, and some say what's no longer so: "one run at a time", or files that
don't exist. Afterwards there are ten, and each says how it is now:

| Spec | Made from |
|---|---|
| Gateway | `gateway`, `parity`, the calls of `rl` |
| Runs | `movable-runs` without the moving, `progress`, the runs in `gateway` |
| Network | `planner`, `shared-batches`, `split-model`, the moving in `movable-runs`, the spreading in `rl`, "which Mac" and "many Macs" in `connections` |
| Tunnel | Today's `network`, and how Macs reach each other in `connections` |
| Engine, Models, Connections | Themselves, shorter |
| App: what it does, and its look | `app-shell`, `app-window`, `app-host`, `app-rent`, `dashboard`, `design` |
| Desktop: how the app is built | Itself |
| Release | `release`, `auto-update` |

- **Goes:** how it came to be, plans that were carried out, questions that are answered, trials that a real measurement replaced, and what's said twice. Git has all of it.
- **Stays:** every decision and its reason, every rule and limit, measured numbers with the computer they're from, and every criterion, above all those that no real Mac has shown yet.
- **The pages for users** in `docs/` and the README are read line by line against the code. What's wrong is put right.
- **`check-docs.py` also looks for code files** that a document names. So a spec can't go on naming a file that's gone.
- **This spec and its plan go at the very end.** What holds is then in the ten and in the [map](capability-map.md).

## Order

Each step works by itself, is tested and can be the last one. The riskiest code comes last, and the documents after it.

1. **Taking out.** First, so that nothing is moved only to be deleted.
2. **Names.** Only renaming.
3. **Folders.** `runs/` and `network/` begin, and the circle is gone.
4. **Picking.** All five places become one.
5. **Helpers.** Who else writes answers or trains along.
6. **Moving.** What happens when a Mac leaves.
7. **Documents.** Last, so that they're written once, about what's there. Until then each step puts right what it makes wrong.

## Commands

Those in [CLAUDE.md](../CLAUDE.md). For a step at least:

```sh
(cd python && uv run --all-extras pytest tests -q)
(cd python && uv run ruff check . ../examples ../scripts && uv run ruff format --check . ../examples ../scripts)
(cd desktop && cargo fmt --all --check && cargo test --workspace)
python3 scripts/check-docs.py
```

## Testing

- **The tests we have are the proof,** without those of what's taken out. They go through the real `tinker` library, with Macs that come and go. What a test expects doesn't change. Where it finds
  things may: imports, and how a test hands out its Macs.
- **Picking is moved with its tests:** each case in `pick.rs`'s tests becomes one in Python, with the same Macs and the same answer, before the Rust one goes.
- **One new test reads the imports** and fails if a part uses one that it shouldn't (success criterion 1).
- **With a real model on this Mac,** after steps 4 and 6: the [reference run](../reference/README.md) for one seed, and the cookbook's `chat` and `maths`.

## Success criteria

1. Imports go one way only: `gateway` → `runs` → `network`. `runs` uses nothing of `network` but what `network/__init__.py` offers. Nothing but `tunnel` imports iroh.
2. Every test of today passes, with the same expectations, apart from those of what's taken out.
3. The reference run has the same loss at every step as before, to the 4 digits that it keeps, on the same Mac.
4. Only `network/` decides which Mac does what. The app has no code for it.
5. The Python and Rust code together has no more lines than before, tests aside.
6. Nobody finds the word "parity" in the repository, only in `git log`. Until the end, this file and its plan may have it.
7. There are ten specs, and about half as many lines. Nothing that still holds is lost: the pull request lists each decision, measured number and open criterion, and where it is now.
8. Every command, sentence and limit in the pages for users is so in the code.

## Boundaries

- **Always:** one step, one tested commit or several; the smallest move that does it; the checks for names and for iroh cover the new folders too.
- **Ask first:** taking anything else out; starting GitHub's Macs to test step 6 on several; anything that a user would notice.
- **Never:** change a number, a rule for picking or the engine on the way; leave an old name that points to the new one; loosen a test to get through; change a decision or a criterion
  while shortening a spec.

## Out of scope (deferred)

- **The engine:** `engine/app.py` is 1,115 lines and could be clearer. Later, if at all.
- **New abilities:** Windows and Linux, `shared-models`, `full-training`.

## Open questions

None.
