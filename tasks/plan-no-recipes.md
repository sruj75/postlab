# Plan: PostLab without recipes

Status: **draft, waiting for a yes.** Direction agreed 2026-12-30: no recipes, no form, no public inference for now.
No code is changed before the yes to this plan.

## What PostLab is afterwards

You write the training script, your connections' Macs do the work, the app shows it live. The same scope as
[Tinker Training](https://tinker-docs.thinkingmachines.ai/tinker/training/overview/): `sample`, `forward_backward`, `optim_step`, `save_state`, and everything else is
your own code. Not Tinker Serving.

## What goes, what stays

| Goes | Stays |
|---|---|
| The five recipes, `TrainConfig`, `launch()`, the dataset, metrics and model classes, `Endpoint` | `import postlab`, `import tinker`, `postlab.log` |
| Names kept for scripts written for Modal's Dojo | Every loss, custom losses, sampling, saved states |
| `postlab recipes …`, `postlab run …`, `postlab cleanup` (they only know recipe runs) | `postlab start`, `postlab open`, `postlab skills install` |
| The recipe shelf and the "No code" form, with its sample data | Start page: one starter script, install command, the sentence for a coding agent |
| **Continue** on a recipe's run | A run that moves to another Mac by itself when its Mac leaves |
| `proven.json`, `prove-recipe.py`, `guide-samples.py`, `read-dojo.py`, `docs/recipes.md` | `check-model.py` and `docs/models.md` |
| | Try it, Finish, and chatting with a saved model on this Mac: they test a checkpoint, they don't serve it |
| | The self-test, which trains the small pirate sample on your own Mac |

**Runs already on somebody's Mac** (0.5's form made some) still open, and their adapter can still be saved. One that isn't finished can't be carried on.

## Order

The 0.7 branch (`sruj75/cloud-macs`) has the newest code, and another chat is working there, also in recipe files. This starts there once its current step (D4, long
examples) is committed. It comes before the planner (E), so that nothing new is built for recipes.

### R1. Shared code moves out of the recipe files
Log files, the chat template, turning a chat into an example, Try it, Finish and the self-test's training are used by the gateway or the app, but sit in
`postlab/recipes/`. They get a place of their own. Nothing else changes.
- [ ] Neither the gateway, the engine nor the app imports or starts anything in `postlab.recipes` or `postlab.training`, except for the form and recipe runs
- [ ] Python, Rust and interface tests pass

### R2. Two scripts take over what the tests need
`examples/chat.py` (learn from a file of examples) and `examples/maths.py` (learn from right answers). Plain loops, short enough to read at once. `chat.py` is the starter
script on the start page. It saves its state as it goes, and goes on from there when started again.
- [ ] The cloud test's `short_run` and `answers` parts and the documentation test use them, no recipe
- [ ] `chat.py` on the real 0.6B beats the untrained model on held-back examples; stopped halfway and started again, it finishes
- [ ] `maths.py` takes over 0.7's open GSM8K check (B6)

### Checkpoint: the replacement works before anything is deleted

### R3. The app
Start page, the form, its draft and sample, Continue, "From a recipe".
- [ ] Start shows the starter script, how to start it, the install command and the agent's sentence
- [ ] An old job from the form still opens and its adapter can be saved
- [ ] Rust and interface tests pass, and a look at the real window

### R4. The Python package
`postlab/recipes`, the recipe part of `postlab/training`, their tests and scripts. The three commands that stay move to `postlab/cli.py`.
- [ ] A name that's gone, such as `TrainConfig`, says that it's gone and where the starter script is
- [ ] Nothing copied from modal-dojo is left, and only then its licence notice goes too
- [ ] All tests pass; the wheel installs in a clean Python and `postlab start` runs `chat.py`

### R5. Words
README, training from code, the coding agent's instructions, the capability map, and the specs that mention recipes. `SPEC-ready-runs` stays as a record, marked as withdrawn with the date and
the reason.
- [ ] A search for "recipe" finds only history, the cookbook as a test of compatibility, and the self-test's old spec
- [ ] A coding agent given only our instructions and the sentence from Start trains a model

### R6. All of it, for real
- [ ] The whole test suite, and `scripts/cloud/ask.sh here` on this Mac
- [ ] The cloud Macs, together with 0.7's own last try

Each step is its own local commit. Pushing and publishing are asked for separately.

## What could go wrong

| Risk | What we do |
|---|---|
| Two chats change the same files | Start only when the other one's step is committed; one works there at a time |
| Tests lose coverage with the recipes: saving, resuming, held-back checks | Before a test file goes, what it checks about the gateway moves to the gateway's tests |
| Starting is harder for somebody who doesn't write code | The starter script needs only a file name changed, and a coding agent can do the rest |
