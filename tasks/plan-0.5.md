# Plan: 0.5, updates by itself and finds Macs by itself

Source specs: [SPEC-auto-update](../spec/SPEC-auto-update.md), [SPEC-group](../spec/SPEC-group.md), order in
[capability-map-0.5](../spec/capability-map-0.5.md). Tasks: [todo-0.5.md](todo-0.5.md). Started 2026-12-24, on top of
the PyTorch engine ([plan-torch.md](plan-torch.md)).

```
U1 sharing remembered ─ U2 open at login ─┐
U3 when to update ─ U4 updater ───────────┼─ U6 release files ─ U7 old build → new build
U5 setup retries ─────────────────────────┘
G1 the list service ─ G2 announce and list ─ G3 pick a Mac ─ G4 pages ─ G5 all together ─ R1 build 0.5.0
```

## Decisions

- **When to update is a plain function in the core,** without Tauri or a clock, so every case is a fast test. The
  Tauri side only checks, downloads, installs and restarts.
- **The updater starts before the core.** A version whose core or Python is broken can still be replaced.
- **Hosts and Links stay as they are.** A listed Mac becomes an ordinary paired host, added by the app instead of a
  person, so status, Try it, Finish and retries need no second path.
- **Trying the next Mac happens in the core,** by starting the job again when it ended with a refusal and had not
  begun. The recipe doesn't learn about several hosts.
- **The service trusts nothing it's sent** and knows nothing about jobs.

## Risks

| Risk | Impact | What we do |
|---|---|---|
| The updated app loses Keychain access, or Gatekeeper objects | High | U7, with two signed builds, before any friend gets it |
| Opening at login steals the keyboard or flashes a window | Med | U2: start as a menu bar app, become a normal one when the window opens |
| An update removes the environment and setup fails offline | Med | U5 |
| A bad version reaches every Mac in an hour | High | Publishing is its own command, and asks first |
| Strangers use friends' Macs once the app is public | High | The service is closed to new Macs that day |
