# Spec: runs

Status: **approved** 2027-01-01 as one of the [four parts](SPEC-four-parts.md), built. Module id: `runs` ([map](capability-map.md)). It gets calls from the [Gateway](SPEC-gateway.md), and
[Network](SPEC-network.md) does them.

## Objective

Keep each run: its calls in order, its saved states and its page. Runs doesn't know that there's more than one computer.

Somebody starts several runs, say one per learning rate, from one script or several. Each goes its own way, and each has a page that says live how it goes and why it waits.

| What | Where it's specified |
|---|---|
| The lines a run writes, Try it and Finish | [SPEC-progress](SPEC-progress.md) |
| What its page shows | [SPEC-dashboard](SPEC-dashboard.md) |
| Several runs, waiting, and what you see when one moves | [SPEC-movable-runs](SPEC-movable-runs.md) |
| How a run ends, and what a script hears | [SPEC-gateway](SPEC-gateway.md): When something goes wrong |

## A run

- **Each `create_lora_training_client` is a run.** Its calls are done one after another, in the script's order. What the SDK sends twice counts once: calls are told apart by their number. The newest 1,000 answers
  are kept, so a call that comes again gets the same one.
- **For a step or for answers, it asks its `Computer`.** That's all of Network that a run sees. It never goes away: when a Mac leaves, the call only takes longer.
- **Which runs belong together,** because one script made them, is known here. Whether one lends its Mac to another is Network's decision.
- **When a run ends,** its newest named sampler weights come to the user's Mac as an adapter, and the Macs' memory is freed.
- **Asking a saved model without training:** the first question gets one of the connections' idle Macs. It's given back after 5 minutes without a question, and sooner if a run of the user's needs it.

## Saved states

- `save_state` and named sampler weights are brought to the user's Mac in the background and stay there, so a script goes on from one on any Mac, after any time.
- One SQLite file, `shelf.sqlite`, has every run and state with its labels. Finding, labelling and deleting them needs no Mac to be online.
- **Expiry:** an hour to 10 years with `ttl_seconds`. Then it's deleted here and on every Mac that has it. Without it, a state is kept.

## How it's built

```
python/src/postlab/runs/
  runs.py      → all runs: which script each belongs to, its answers, and how it ends
  run.py       → one run: what Network asks of it, and what its page shows
  script.py    → a script, and when it's over
  saved.py     → a saved state, and who samples from one
  shelf.py     → saved states and their labels, in one SQLite file
  journal.py   → a run's folder, its numbers, and where each step's time goes
  shown.py     → the answers that its page shows
```

It uses nothing of Network but what `network/__init__.py` offers, and nothing of the gateway. `test_borders.py` checks it.

## Testing

- Everything goes through the real `tinker` library (`python/tests/gateway`), on real engines with a tiny model.
- Every way for a run to end, and every event, has a test.
- The criteria are in the specs above: each belongs to what it's about.

## Boundaries

- **Never:** lose or repeat a step without saying so; send a Mac anything except tokens, weights and settings; put a key into a run's folder, or examples other than the few answers that its page shows.

## Out of scope

Runs that survive quitting PostLab.
