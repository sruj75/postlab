# Plan: four parts

Spec: [SPEC-four-parts](../../spec/SPEC-four-parts.md). Tasks: [todo.md](todo.md). Status: **approved** 2027-01-01.

Gateway → Runs → Network → Engine. Each task leaves PostLab working and is one commit, or a few.

## How it's done

1. **Take out first.** About 1,000 lines fewer to rename, move and test.
2. **Move files before changing them.** A commit either moves or changes, never both, so that each can be checked at a glance.
3. **A test guards the borders from the day the folders exist.** It has a list of what still crosses them. Each task makes the list shorter, and at the end it's empty.
4. **Network grows out of `team.py`,** which already makes several Macs look like one for a step. Nothing is written anew that works.
5. **Picking is written in Python next to the Rust one,** with the same cases, before the app lets go of it.
6. **The riskiest code comes last:** what happens when a Mac leaves. By then everything around it is in its place.
7. **The documents are cleaned up after the code,** so they're written once, about what's there. Until then each task only puts right what it makes wrong.
   Each old spec is gone through with a list: every decision, rule, measured number and open criterion, and its new place. Only then is it deleted.

```
take out ─▶ names ─▶ folders ─▶ picking ─▶ helpers ─▶ moving ─▶ documents
            └ A                └ B        └ C                  └ D       └ E       checkpoints
```

Almost nothing can be done side by side: most tasks change what was `runs.py`.

## Checkpoints

At each: all tests, the Mac job too, and a pull request with what changed in plain words. The user says whether it goes on.

| | After | Also |
|---|---|---|
| **A** | Names | The cookbook's `chat` and `maths`: nothing was taken out that a script needs |
| **B** | Folders | – |
| **C** | Picking | The reference run for one seed. `scripts/cloud/ask.sh here`: three PostLabs on this Mac |
| **D** | Moving | The same as A and C again. Two Macs of GitHub's, if the user says yes |
| **E** | Documents | The list of what went where. Nothing in the code but comments and `check-docs.py` has changed since D |

## Risks

| Risk | How bad | What we do |
|---|---|---|
| A rare case of moving gets lost | High | Last, in two tasks. `test_moving`, `test_trouble` and `test_together` as they are, each 10 times in a row |
| The Python picking chooses another Mac than the Rust one | Medium | The same cases with the same answers in both, before the Rust one goes |
| The app's list of Macs is old when Network picks | Medium | The Mac itself has the last word, as today: it says no, and the next one is asked |
| PostLab has only just started, and no Mac has been heard from | Medium | Network waits as long as the app does today: 20 seconds |
| A test that depends on time fails on GitHub | Low | `--stuck-after` says what it waited for |
| A decision or an open criterion gets lost when specs are put together | Medium | The list above, in the pull request, and the old specs in git |
| Something in the cookbook needs what we take out | Low | Checked on 2027-01-01 by reading it. Checkpoint A runs it |

## Open questions

None.
