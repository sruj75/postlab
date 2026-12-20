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
  - the `postlab` wheel;
  - `requirements.lock`, with exact versions and hashes, exported from `uv.lock`.

## Behavior

**App structure:** a regular app with a `MenuBarExtra` (always present) plus windows for
Onboarding, Dashboard (Rent), Settings and Self-test. In Host-only mode the app hides its
Dock icon (`.accessory` activation policy). In Rent mode it shows it (`.regular`).

**Onboarding:** on first launch, "What do you want to do?" offers **Host my Mac** or
**Rent compute**. The choice is stored in `UserDefaults` and can be changed in Settings.
Picking one goes straight to runtime setup.

**Runtime setup** runs once per app version and is shown with a progress screen. It
takes about 400 MB and a few minutes:
1. `uv python install 3.11 --no-bin`, with `UV_PYTHON_INSTALL_DIR`, `UV_CACHE_DIR` and `UV_NO_CONFIG=1`, into
   `~/Library/Application Support/PostLab/runtime/python`. `--no-bin` is required: without it, uv
   writes a `python3.11` shortcut into the user's `~/.local/bin` (found by T1).
2. `uv venv` and `uv pip install --require-hashes -r requirements.lock postlab.whl` into
   `…/runtime/venv`.
3. Write `runtime/stamp.json` with `{app_version, wheel_sha256}`. If the stamp is missing
   or doesn't match, setup runs again.

If a step fails, the screen shows the step, the last 50 log lines and a **Retry**
button. The full log is saved to `~/Library/Logs/PostLab/setup.log`.

**Dev mode:** when `POSTLAB_DEV_PYTHON_PROJECT=<repo>/python` is set, setup is skipped
and every command runs as `uv run --project $POSTLAB_DEV_PYTHON_PROJECT python -m …`.
Python edits then take effect on the next run without rebuilding the app. That's the
main developer experience.

**`ProcessRunner`** is an actor:
- `run(module:args:) -> AsyncThrowingStream<ProgressEvent>` launches
  `<venv>/bin/python -I -m <module> …`. It starts from a clean environment and keeps
  only `HOME`, `PATH` and `HF_HOME`.
- Stdout is parsed line by line into `ProgressEvent`, a Codable enum matching the
  recipes progress protocol. A line that doesn't parse is logged, not dropped silently.
- Stderr goes to `~/Library/Logs/PostLab/<module>-<date>.log`.
- Blocking reads and `waitUntilExit()` run on one dedicated thread per child, never on the
  Swift concurrency pool, and pipe fds are close-on-exec. Both were needed: T7 caught one child's
  stream waiting 10 s behind another child's blocked read.
- On stop it sends SIGTERM, then SIGKILL after 5 seconds. Every child gets
  `--parent-pid` and exits on its own if the app dies.
- On app quit, all children are stopped.

**Secrets:**
- Host and renter keys live in the Keychain, as generic passwords under the service
  `com.srujan.postlab`.
- When a child needs a key, the app writes a `0600` key file in
  `…/PostLab/run/` just before launch and deletes it when the child exits.
- Keys never appear on the command line or in logs.

**Self-test** (Settings → "Run Self-test", and on the Onboarding done screen):
1. Generate a throwaway key.
2. Start the engine on `127.0.0.1` with a free port.
3. Run `sl_basic --close-at-end` with the bundled pirate dataset, 50 steps.
4. Show a live loss chart and a checklist of the recipes success criteria 1–3:
   - ✅/❌ Loss dropped by at least 40%
   - ✅/❌ Adapter saved
   - ✅/❌ Learned the behavior (4 or more of 5)
5. Show the 5 base-vs-fine-tuned answers below the checklist.
6. Stop the engine and save a `selftest-<date>.json` report.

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
  - key files are created with `0600` and deleted after the child exits.
- **Contract test:** the JSON schema for progress events in `python/` and the Swift
  decoder are checked against the same fixture file, `spec/fixtures/progress.jsonl`.
- **Manual checklist**, kept in `docs/manual-test.md`: onboarding, setup failure and
  retry with Wi-Fi off, Self-test passes, quitting the app leaves no Python processes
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
