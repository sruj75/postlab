# Spec: desktop — the Tauri app (0.4)

Status: **approved** 2026-12-22. Module id: `desktop`. Depends on `network` (built for 0.3, which ships inside 0.4) and
`design`. It replaces the SwiftUI app. Behavior in SPEC-app-shell, -host, -rent and -window carries
over unless this file or SPEC-design changes it.

## Objective

The app does everything 0.3 does, from a codebase that can later build for Windows and Linux. Someone
updating from 0.3 keeps their hosts, keys, jobs and settings, and doesn't pair again.

## Tech stack

- **Tauri 2.13** (2.13.1 is current), Rust stable (Tauri needs 1.95 or later). Rust isn't on the dev Mac yet.
- **Interface:** TypeScript, React, Vite. Hand-drawn SVG for the curve and dial, no chart library.
- **Rust crates:** `tauri` (tray icon), its single-instance, dialog and clipboard plugins, `tokio`,
  `serde`, `keyring`, and a small HTTP client for loopback. Anything more: ask first.
- macOS 15 or later, Apple Silicon.

## Structure

```
desktop/
  ui/                  pages, components; no logic beyond display
  crates/core/         port of PostLabCore; doesn't know Tauri exists; most tests live here
    src/platform/      the only OS-specific code: secrets, power, sleep, paths; macos.rs only, for now
  src-tauri/           window, tray, commands, capabilities
python/                unchanged
app/                   Swift; deleted once 0.4 passes its gate
```

## How the parts talk

- **Core ⇄ Python:** as today. Child processes, JSON lines, `0600` key files, `--parent-pid`, SIGTERM
  then SIGKILL after 5 s. The same fixtures in `spec/fixtures/` test Swift, Rust and Python.
- **Interface ⇄ core:** about 25 typed commands, plus one `state` event per model. The core owns all
  state; the page can reload mid-job and lose nothing. TypeScript types are generated from Rust.

```rust
#[tauri::command]
async fn start_job(core: State<'_, Core>, draft: JobDraft) -> Result<JobId, UserError> {
    core.jobs.start(draft.validate()?).await   // UserError: a stable code plus words to act on
}
```

## Security

A web page now sits next to code that starts processes, so:
- **Model answers, dataset text and host messages are untrusted.** They are drawn as text or by a
  Markdown renderer that never emits HTML, links or images.
- Strict content policy: bundled files only, no remote content, no inline scripts.
- Only our own commands, each listed in the capability file. No shell or general file access for the page.
- Pairing keys never reach the page. **Copy pairing code** happens in Rust.

## Carrying over from 0.3

- Same bundle ID (`com.srujan.postlab`), signing team, data folder, and Keychain service.
- On first launch, settings and hosts are read once from the old preferences into `settings.json`.
  The old ones are left alone, so going back to 0.3 works.
- **To check early:** whether macOS lets the new app read the old Keychain items without a prompt.

## Mac behavior to keep

Menu bar item with state, Share, Copy code and Stop job; closing the window keeps sharing on; Quit asks
if a job would be lost; the Mac stays awake during a job; battery rules (30% and 40%); one instance;
no Python left after quit, including a crash.

## Release

`tauri build` makes the unsigned `.app`, with `uv` placed at `Contents/Helpers/uv` by Tauri's
`bundle.macOS.files`. Then today's `scripts/release.sh` signs, notarizes, staples and checks. We keep
our script because it uses the existing notary profile in the Keychain, which Tauri's docs don't
list as an option.

## Commands

```
npm --prefix desktop run tauri dev      # dev mode, with POSTLAB_DEV_PYTHON_PROJECT as today
cargo test --manifest-path desktop/Cargo.toml --workspace
npm --prefix desktop test               # interface tests (Vitest)
npm --prefix desktop run e2e            # drives the real app (WebdriverIO's Tauri service)
scripts/build-app.sh && scripts/release.sh
```

## Testing

- **Core:** every Swift test (2,700 lines) is ported or listed as dropped, with the reason. Same fake
  engine, recipe and chat scripts.
- **Interface:** each page in Basic and Advanced, for every state, from recorded data; plus the
  accessibility check.
- **Real app:** Self-test, and quitting mid-job leaves no processes.
- **Gate:** the two-Mac sheet, with 0.4 on both.

## Success criteria

1. The two-Mac test passes on notarized builds with no terminal.
2. Updating from 0.2.1 or a 0.3 build keeps hosts, keys, jobs and settings. A 0.2.1 host says "Pair again".
3. *(Dropped 2026-12-22: 0.3 isn't released on its own, so there are no 0.3 Macs to work with.)*
4. Self-test passes on the 8 GB dev Mac. The idle app, including its web view, uses less than 300 MB (Python not counted).
5. A dataset or model answer containing HTML and script is shown as plain text.
6. `cargo check` of `crates/core` passes for Windows and Linux with stub `platform/` files.
7. `app/` is gone, and no script or document refers to it.

## Boundaries

- **Always:** OS-specific code only in `platform/`; a test for every state the interface can show.
- **Ask first:** new Rust or npm dependencies beyond the list; changing the bundle ID or data folder.
- **Never:** send a key to the page; draw untrusted text as HTML; delete `app/` before the gate passes.

## Out of scope (deferred)

Windows and Linux builds; auto-update; launch at login; App Store.
