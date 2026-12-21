# Spec: app-shell — V1

Status: **approved** 2026-12-20. Module id: `app-shell`. Launches `engine` and `recipes` as child
processes. This spec defines the Swift conventions that `app-host`, `app-rent` and
`release` inherit.

## Objective

`app-shell` is the container of the PostLab macOS app. It handles everything that isn't
Host- or Rent-specific:
- onboarding (Host or Rent);
- first-launch setup of the Python runtime;
- a process runner that starts, watches and stops the Python commands;
- keeping keys in the Keychain;
- the **Self-test**, the V1 gate.

## Tech stack

- Swift 6.2 (strict concurrency), SwiftUI, Observation (`@Observable`) and Swift Charts.
  macOS 14+ on Apple Silicon. Xcode 26.2 toolchain (already installed).
- **No third-party Swift dependencies.**
- The project is a **SwiftPM package** (`app/Package.swift`), not a committed
  `.xcodeproj`. `scripts/build-app.sh` assembles the `.app` bundle: Info.plist,
  entitlements, resources and signing. You can open `Package.swift` in Xcode to edit and
  preview. Builds are fully scriptable, and there are no project-file merge conflicts.
- Bundled resources:
  - a pinned `uv` binary (0.14.0, SHA-256 `9f29a3f2…6b63fb1`) at `Contents/Helpers/uv`, checked by SHA-256 when the build downloads it;
  - the `postlab` wheel, at `Contents/Resources/python/`;
  - `requirements.lock` next to it: `uv export --frozen --no-dev --extra engine
    --no-emit-project`. `build-app.sh` fails unless every line is an exact `==` pin (environment
    markers allowed) with at least one SHA-256 hash;
  - `pirate_toy.jsonl`, the Self-test dataset, at `Contents/Resources/`.

## Behavior

**App structure:** a regular app with a `MenuBarExtra` (always present: mode, **Switch to
Rent/Host mode**, Open PostLab, Run Self-test…, Settings…, Quit). Every item that opens a window
also orders it to the front on the active Space: in Host mode a plain `openWindow`/`openSettings`
opens behind the current app (Checkpoint C). plus a main window (onboarding, then the mode's home), a
Self-test window and Settings. Closing the last window doesn't quit; Quit is in the menu bar
item. In Host-only mode the app hides its Dock icon (`.accessory` activation policy). In Rent
mode, and before a mode is chosen, it shows it (`.regular`).

**Onboarding:** on first launch, "What do you want to do?" offers **Host my Mac** or
**Rent compute**. The choice is stored in `UserDefaults` (`mode`) and can be changed in
Settings. Picking one goes straight to runtime setup, then to a done screen offering **Run
Self-test** or **Skip for now**; either sets `onboarded`. The main window shows, in order: the
mode choice (no mode), setup (runtime not ready, which includes after an upgrade), the done
screen (not onboarded), then the mode's home.

**Runtime setup** runs once per app version and is shown with a progress screen. It
takes about 400 MB and a few minutes (1.5 minutes on the 8 GB dev Mac with a cold cache):
0. Remove any old `runtime/stamp.json` and `runtime/venv`, so nothing stale survives an upgrade.
1. `uv python install 3.11 --no-bin`, with `UV_PYTHON_INSTALL_DIR`, `UV_CACHE_DIR` and `UV_NO_CONFIG=1`, into
   `~/Library/Application Support/PostLab/runtime/python`. `--no-bin` is required: without it, uv
   writes a `python3.11` shortcut into the user's `~/.local/bin` (found by T1). The uv cache is
   `~/Library/Caches/PostLab/uv`, so Retry doesn't download everything again. uv's environment
   is only `HOME`, `PATH=/usr/bin:/bin` and those three variables; every uv call adds `--no-progress`.
2. `uv venv runtime/venv --python 3.11 --managed-python --clear`.
3. Write `runtime/requirements.txt`: the bundled `requirements.lock` plus
   `postlab @ file:///…/postlab-<v>-py3-none-any.whl --hash=sha256:<wheel sha>`, so the wheel is
   pinned by hash too. Then `uv pip install --python runtime/venv/bin/python --require-hashes
   -r runtime/requirements.txt`.
4. Write `runtime/stamp.json` with `{app_version, wheel_sha256}`. Setup runs again if the stamp
   is missing or doesn't match, or `venv/bin/python` is missing. The stamp is written last, so
   quitting mid-setup always means setup runs again next launch. The wheel builds
   reproducibly, so rebuilding the same source keeps the stamp valid.

If a step fails, the screen shows the step, the last 50 lines of uv output (stdout and stderr
together), a hint to check the connection, and a **Retry** button. Every attempt is appended to
`~/Library/Logs/PostLab/setup.log`.

**Dev mode:** when `POSTLAB_DEV_PYTHON_PROJECT=<repo>/python` is set, setup is skipped
and every command runs as `uv run --project $POSTLAB_DEV_PYTHON_PROJECT python -m …`.
Python edits then take effect on the next run without rebuilding the app. That's the
main developer experience.

**`ProcessRunner`** is an actor:
- `run(module:args:) -> AsyncThrowingStream<ProgressEvent>` launches
  `<venv>/bin/python -I -m <module> …`. It starts from a clean environment and keeps
  only `HOME`, `PATH` and `HF_HOME`, plus `TRANSFORMERS_NO_ADVISORY_WARNINGS=1` (it silences
  "PyTorch was not found", which is noise because we use MLX on purpose).
- Stdout is parsed line by line into `ProgressEvent`, a Codable enum matching the
  recipes progress protocol. A line that doesn't parse is logged, not dropped silently.
- Stderr goes to `~/Library/Logs/PostLab/<module>-<date>.log`.
- Blocking reads and `waitUntilExit()` run on one dedicated thread per child, never on the
  Swift concurrency pool, and pipe fds are close-on-exec. Both were needed: T7 caught one child's
  stream waiting 10 s behind another child's blocked read.
- On stop it sends SIGTERM, then SIGKILL after 5 seconds. Every child gets
  `--parent-pid` and exits on its own if the app dies.
- On app quit, all children are stopped and their key files deleted before the app exits
  (the reader threads that normally delete them may not get to run).

**Secrets:**
- Host and renter keys live in the Keychain, as generic passwords under the service
  `com.srujan.postlab`.
- When a child needs a key, the app writes a key file in `…/PostLab/run/` (folder `0700`)
  just before launch. Each child gets its own file, created `0600` by `open(O_CREAT|O_EXCL)` so
  it is never readable by anyone else, even briefly. `Command.deleteAfterExit` makes
  `ProcessRunner` delete it once that child has exited, however it ended (exit, failure, stop
  or failed launch). At launch the app sweeps any `*.key` left by a crash.
- Keys never appear on the command line or in logs.

**Self-test** (Settings → "Run Self-test", and on the Onboarding done screen):
1. Generate a throwaway key.
2. Start the engine on `127.0.0.1` with a free port.
3. Run `sl_basic --close-at-end` with the bundled pirate dataset, 50 steps.
4. Show a live loss chart and a checklist of the recipes success criteria 1–3:
   - ✅/❌ Loss dropped by at least 40% (`final_loss < first_loss × 0.6`)
   - ✅/❌ Adapter saved (`adapters.safetensors` and `adapter_config.json`, both regular files)
   - ✅/❌ Learned the behavior (4 or more of 5): exactly 5 answers, at least 4 fine-tuned and at
     most 1 base answers are pirate. The pirate rule is the recipes one (2 distinct markers on
     word boundaries); Swift and Python both pass `spec/fixtures/pirate_cases.json`.
5. Show the 5 base-vs-fine-tuned answers below the checklist, flagging pirate answers.
6. Stop the engine and save `~/Library/Application Support/PostLab/selftest-<date>.json`:
   `date`, `app_version`, `phase`, `passed` (finished and all 3 checks), `steps`,
   `elapsed_s`, `host {chip, memory_gb}`, `checks`, `first_loss`, `final_loss`, `losses` and
   `answers [{prompt, base, finetuned, base_pirate, finetuned_pirate}]`.

## Commands

```
swift build --package-path app                         # compile
swift test  --package-path app                         # Swift unit tests
scripts/build-app.sh                                   # → build/PostLab.app, Developer ID signed, not notarized
open --env POSTLAB_DEV_PYTHON_PROJECT=$PWD/python build/PostLab.app   # dev mode (plain VAR=… open does not pass env)
```

## Project structure

```
app/
  Package.swift
  Sources/PostLabCore/        → logic, no SwiftUI; everything unit-tested lives here
    Shell/                    → ProgressEvent, ProcessRunner, PythonLauncher, RuntimeSetup, Keychain
    Host/, Rent/              → models for app-host and app-rent
  Sources/PostLab/            → SwiftUI shell: @main, scenes, views (Self-test, Onboarding, Host, Rent)
  Resources/                  → Info.plist template, entitlements, icons
  Tests/PostLabTests/         → Swift Testing
scripts/
  build-app.sh, release.sh    → see SPEC-release
```

## Code style

`@Observable` models, `async`/`await`, actors for process and IO state, views without
logic, and no force-unwraps outside tests.

```swift
@MainActor @Observable final class SelfTestModel {
    private(set) var losses: [Double] = []
    private(set) var checks = SelfTestChecks()
    private let runner: ProcessRunner

    func run() async {
        do {
            for try await event in runner.run(module: "postlab.recipes.sl_basic", args: selfTestArgs) {
                switch event {
                case .step(let s): losses.append(s.loss)
                case .done(let d): checks.lossDropped = d.finalLoss < d.firstLoss * 0.6
                default: break
                }
            }
        } catch { checks.failure = error.localizedDescription }
    }
}
```

## Testing strategy

- **Swift Testing**, run with `swift test`:
  - `ProgressEvent` decodes every example line in the recipes spec, and rejects bad lines
    without crashing;
  - `ProcessRunner` against a fake script in `Tests/Fixtures` streams events in order,
    SIGTERMs on cancel, and exits cleanly when the script exits non-zero;
  - the stamp comparison triggers setup again;
  - a failing step stops setup, keeps the last 50 lines and writes no stamp; Retry starts over;
  - key files are created with `0600` and deleted after the child exits;
  - the Keychain wrapper stores, replaces and deletes a secret (a throwaway service per test).
- **Contract test:** the JSON schema for progress events in `python/` and the Swift
  decoder are checked against the same fixture file, `spec/fixtures/progress.jsonl`.
- **Manual checklist**, kept in `docs/manual-test.md`: onboarding, setup failure and
  retry with Wi-Fi off (simulated by running the app under `sandbox-exec` with outbound network denied), Self-test passes, quitting the app leaves no Python processes
  (`pgrep -f postlab` is empty).

## Boundaries

- **Always:** keep all Python work behind `ProcessRunner`; keep UI state on
  `@MainActor`; run `swift test` and the Python fast tests before committing.
- **Ask first:** any third-party Swift package; turning on App Sandbox; changing the
  runtime location.
- **Never:** pass keys as command-line arguments or environment variables; run Python
  without `-I`; ship an unpinned or unhashed requirement.

## Success criteria

1. On a Mac that has never run PostLab: onboarding, then runtime setup, then Self-test
   all pass, with no terminal used.
2. Self-test passes on the 8GB dev Mac, and its report is saved.
3. Quitting the app at any point, including during setup or training, leaves no child
   processes running.
4. In dev mode, editing a Python file and rerunning Self-test picks up the change without
   rebuilding the app.

## Out of scope (deferred)

- Auto-update (Sparkle) and launch at login.
- Fully offline install, with Python bundled in the `.app`.
- Localization.

## Resolved questions

1. SwiftPM plus `scripts/build-app.sh` is approved, instead of a committed `.xcodeproj`.
