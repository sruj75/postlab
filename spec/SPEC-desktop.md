# Spec: desktop

Status: **approved** 2026-12-22, as it is now 2027-01-02. Module id: `desktop` ([map](capability-map.md)). How the app is built. What it does and how it looks is in [SPEC-app](SPEC-app.md).

## Objective

One codebase that can later build for Windows and Linux.

## Tech stack

- **Tauri 2.13,** Rust 1.95 or later. **Interface:** TypeScript, React, Vite. The curve and the dial are SVG drawn by hand, without a chart library.
- **Rust crates:** `tauri` with its single-instance, dialog, clipboard, deep-link and updater plugins, `tokio`, `serde`, `keyring`, `ed25519-dalek` and `crypto_box`, and a small HTTP client for this Mac. Notifications
  use Apple's own framework: Tauri's plugin uses one that Apple gave up.
- macOS 15 or later, Apple Silicon.

## Structure

```
desktop/
  ui/                  pages, components; no logic beyond display
  crates/core/         all the logic; doesn't know Tauri exists; most tests live here
    src/platform/      the only OS-specific code: secrets, power, sleep, paths, the owner
  src-tauri/           window, menus, commands, updates
```

## How the parts talk

- **Core ⇄ Python:** child processes, JSON lines, `0600` key files, `--parent-pid`. The same fixtures in `spec/fixtures/` test Rust and Python.
- **Page ⇄ core:** one view, `view`, and an event whenever it changes; one command, `act`, for everything people do; and a few for what only a desktop can, such as saving a file. The core owns all state: the page can
  reload mid-job and lose nothing. `ui/src/core.ts` is written from the Rust types.

## Security

A web page sits next to code that starts processes, so:
- **Model answers, examples and messages from other Macs are untrusted.** They're drawn as text, or by a Markdown renderer that never emits HTML, links or images.
- Strict content policy: bundled files only, no remote content, no inline scripts.
- Only our own commands, each listed in the capability file. No shell or general file access for the page.
- Keys never reach the page. An invite link does: it's there to be copied.

## Testing

- **Core:** Python and other Macs are played by fakes, and the slow tests use the real ones.
- **Interface:** each page, for every state, from recorded data; plus the accessibility check.
- **Real app:** GitHub's Mac builds and starts it for every pull request. `chat.py` trains on this Mac, and quitting mid-job leaves no processes.

## Success criteria

1. The two-Mac test passes on notarized builds with no terminal.
2. `chat.py` trains on the 8 GB dev Mac alone. The idle app, including its web view, uses less than 300 MB (Python not counted).
3. A dataset or model answer containing HTML and script is shown as plain text.
4. `cargo check` of `crates/core` passes for Windows and Linux with stub `platform/` files.
5. In dev mode, a changed Python file counts on the next run without rebuilding the app.

## Boundaries

- **Always:** OS-specific code only in `platform/`; a test for every state the interface can show.
- **Ask first:** new Rust or npm dependencies; changing the bundle ID or data folder.
- **Never:** send a key to the page; draw untrusted text as HTML.

## Out of scope

Windows and Linux builds. The App Store.
