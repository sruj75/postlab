# Working on PostLab

People train models with a Python script on their own Mac, and the work happens on the idle Macs of people they're connected with. The Mac app connects them and shows each run live.
Start with the [README](README.md), then the [capability map](spec/capability-map.md): its decisions hold until the user changes one.

## Where things are

- `python/src/postlab/engine` trains on the Mac that lends. `gateway` runs on yours: scripts talk to it. `net` is the way between Macs, and the only place that may import iroh.
- `desktop/crates/core` has all of the app's logic, without a window. `desktop/src-tauri` is only windows and menus, `desktop/ui` only draws what the core sends.
- `spec/` says what each part does and why, `tasks/todo.md` what's open, `docs/backlog.md` what's for later. What's done is in git.

## Tests

```sh
(cd python && uv run --all-extras pytest tests -q)       # about 10 minutes in 6 parts at once: --shard 1/6 …
(cd python && uv run ruff check . ../examples ../scripts && uv run ruff format --check . ../examples ../scripts)
(cd desktop && cargo fmt --all --check && cargo test --workspace)
npm --prefix desktop run build && npm --prefix desktop test
npm --prefix page test
python3 scripts/check-docs.py                            # do links and names in documents lead somewhere?
```

- `desktop/ui/src/core.ts` is written by the Rust tests. Never by hand.
- A new command for the page needs its name in `src-tauri/build.rs` and in `src-tauri/capabilities/default.json`.
- Tests with real models or GitHub's Macs: `docs/cloud-macs.md`. Nothing heavy beside them: some tests have clocks.
- A copy of the app beside the installed one: `POSTLAB_BUNDLE_ID=com.srujan.postlab.check scripts/build-app.sh`, and open it with an empty folder as its home (top of that script).

## How we write

- Plain, short words, in the app, the documents, comments and commits. A comment says why, not what.
- The smallest change that does it. Nothing left behind from what it replaces: no old names, no unused code, no "used to".
- No names of other companies or products in the app, except where people need one to find something. `tests/test_names.py` checks.
- Design for many Macs, never for two. Whoever lends is told what's done with their Mac, and gets it back at once.
- No examples, answers, names, keys or links in a log.

## Commits

- One tested step is one commit: a line that says what's different now, then why. `main` changes only through a pull request with green **Checks**.
- The repository is public. Nothing personal, no keys, nothing from `.env.release`.

## Ask the user first

Each needs its own yes, each time: publishing a version, building a `.dmg`, putting the invite page online, anything on Cloudflare, starting GitHub's two lending Macs, and code for a plan that has no yes yet.
