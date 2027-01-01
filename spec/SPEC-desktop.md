# Spec: desktop — the Tauri app

Status: **approved** 2026-12-22, built for 0.4, where it replaced the Swift app. Module id: `desktop` ([map](capability-map.md)). How the app is built. What it does is in SPEC-app-shell, -host, -rent and -window,
and how it looks in SPEC-design.

## Objective

One codebase that can later build for Windows and Linux.

## Tech stack

- **Tauri 2.13** (2.13.1 is current), Rust stable (Tauri needs 1.95 or later).
- **Interface:** TypeScript, React, Vite. Hand-drawn SVG for the curve and dial, no chart library.
- **Rust crates:** `tauri` (tray icon), its single-instance, dialog and clipboard plugins, `tokio`,
  `serde`, `keyring`, and a small HTTP client for loopback. Anything more: ask first.
- macOS 15 or later, Apple Silicon.

## Structure

```
desktop/
  ui/                  pages, components; no logic beyond display
  crates/core/         all the logic; doesn't know Tauri exists; most tests live here
    src/platform/      the only OS-specific code: secrets, power, sleep, paths; macos.rs only, for now
  src-tauri/           window, tray, commands, capabilities
```

The core has nothing that picks a Mac or divides work: it tells the gateway which Macs are there (`gateway.rs`), and [Network](SPEC-network.md) decides.

## How the parts talk

- **Core ⇄ Python:** child processes, JSON lines, `0600` key files, `--parent-pid`, SIGTERM
  then SIGKILL after 5 s. The same fixtures in `spec/fixtures/` test Rust and Python.
- **Interface ⇄ core:** ten commands, plus one event for each part of what's shown. Everything that a button does is one command, `act`, with a typed action. The core owns all
  state; the page can reload mid-job and lose nothing. TypeScript types are generated from Rust.

```rust
#[tauri::command(async)]
pub fn act(core: Core, action: Action) -> Result<(), String> {
    core.act(action)   // the error is in words to act on
}
```

## Security

A web page now sits next to code that starts processes, so:
- **Model answers, dataset text and host messages are untrusted.** They are drawn as text or by a
  Markdown renderer that never emits HTML, links or images.
- Strict content policy: bundled files only, no remote content, no inline scripts.
- Only our own commands, each listed in the capability file. No shell or general file access for the page.
- Keys never reach the page. An invite link does: it's there to be copied.

## Mac behavior

Menu bar item with state, Share and Stop job; closing the window keeps sharing on; Quit asks
if a job would be lost; the Mac stays awake during a job; battery rules (30% and 40%); one instance;
no Python left after quit, including a crash.

## Release

`tauri build` makes the unsigned `.app`, with `uv` placed at `Contents/Helpers/uv` by Tauri's
`bundle.macOS.files`. Then `scripts/release.sh` signs, notarizes, staples and checks. We keep
our script because it uses the existing notary profile in the Keychain, which Tauri's docs don't
list as an option.

## Commands

```
npm --prefix desktop run tauri dev      # dev mode, with POSTLAB_DEV_PYTHON_PROJECT as today
cargo test --manifest-path desktop/Cargo.toml --workspace
npm --prefix desktop test               # interface tests (Vitest)
scripts/build-app.sh && scripts/release.sh
```

## Testing

- **Core:** most tests live here; Python and other Macs are played by fakes, and the slow ones use the real ones.
- **Interface:** each page, for every state, from recorded data; plus the
  accessibility check.
- **Real app:** `chat.py` trains on this Mac, and quitting mid-job leaves no processes.
- **Real Macs:** [two-mac.md](../docs/two-mac.md).

## Success criteria

1. The two-Mac test passes on notarized builds with no terminal.
2. `chat.py` trains on the 8 GB dev Mac alone. The idle app, including its web view, uses less than 300 MB (Python not counted).
3. A dataset or model answer containing HTML and script is shown as plain text.
4. `cargo check` of `crates/core` passes for Windows and Linux with stub `platform/` files.

## Boundaries

- **Always:** OS-specific code only in `platform/`; a test for every state the interface can show.
- **Ask first:** new Rust or npm dependencies beyond the list; changing the bundle ID or data folder.
- **Never:** send a key to the page; draw untrusted text as HTML.

## Out of scope (deferred)

Windows and Linux builds; App Store.
