# Plan: 0.4, the Tauri app

Source specs: [SPEC-desktop](../spec/SPEC-desktop.md), [SPEC-design](../spec/SPEC-design.md).
Tasks: [todo-0.4.md](todo-0.4.md). Started 2026-12-22.

**0.3 isn't released on its own** (user, 2026-12-22). Its network code is done, and its two-network test
(N11) becomes part of 0.4's gate. So the update that has to work is **0.2.1 → 0.4**, where old hosts say
"Pair again".

## Order, and why

```
D1 signed shell: window, tray, Python, old keys   ← anything that fails here changes the plan
D2 processes ─┬─ D3 formats ─┬─ D4 hosts, link ─ D5 jobs, Try it ─┐
              │              └─ D6 sharing, power ────────────────┼─ D8 commands ─ D9..D12 interface ─ D13 release ─ D14 gate
              └─ D7 setup, Self-test, carry over ─────────────────┘
```

The core comes before the pages: it has the 180 Swift tests to be checked against, and the pages only draw
what it says.

## Decisions

- **The core owns the state.** Each model has one `serde` snapshot. After a change it sends the whole
  snapshot; the page never works anything out from pieces, so reloading it loses nothing.
- **One lock per model, no async in models.** A child's output is read on its own thread, as in Swift.
  Nothing here needs thousands of connections, and blocking code is easier to follow.
- **Direct dependencies already inside Tauri's own tree** (`libc`, `sha2`, `time`, `getrandom`, `core-foundation`, `plist`,
  `url`) are used
  as they are: they add no new code to the app. `ts-rs` writes the TypeScript types, in tests only.
- **Build output goes to `$CARGO_TARGET_DIR`**, which is on the T9 drive on the dev Mac (it's gigabytes).

## Risks

| Risk | Impact | What we do |
|---|---|---|
| The new app can't read the old Keychain items without a prompt | High | D1 tests it with items a Swift build made |
| `uv` in `Contents/Helpers` or the hardened runtime breaks the web view or Python | High | D1 signs exactly as the release does |
| The web view uses too much memory on 8 GB | Med | Measured in D1 and D13: under 300 MB |
| The port loses behavior nobody wrote down | High | Every Swift test is ported or listed as dropped, with the reason |
| Two apps with one bundle ID fight over port 8790 and `run/` | Med | Single instance; check builds have their own ID and home |
