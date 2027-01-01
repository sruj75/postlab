# Spec delta: updates and opening at login (0.5)

Status: **approved** 2026-12-24. Module id: `auto-update`. Changes [SPEC-desktop](SPEC-desktop.md) and
[SPEC-app-host](SPEC-app-host.md) (both deferred this) and [SPEC-release](SPEC-release.md).

## Objective

A friend installs PostLab once. After that it's running whenever they're logged in, sharing if they left it on,
and always the newest version, without them pressing anything.

## Current behavior

Every version is a `.dmg` to download and drag over the old one. PostLab opens only by hand, and sharing is off
each time it opens.

## New behavior

### Native changes arrive too

Tauri's updater replaces the **whole signed app**: Rust code, interface, `uv`, and the Python wheel and lock.
Nothing needs a separate path. The Python environment isn't in the app, so when it no longer matches, the
existing setup rebuilds it, downloading only packages that changed.

### At login

- PostLab opens with the menu bar item only: no window, no Dock icon, and it doesn't take the keyboard.
  Opening the window brings the Dock icon, which then stays.
- It's turned on once, after the first setup, and only for an app in an Applications folder. macOS shows its own
  notice about a background item.
- **Open at login** is a switch on Share this Mac. PostLab never turns it back on.
- **Sharing is remembered.** On stays on after a restart, a login or an update.

### Updating

| When | What happens |
|---|---|
| PostLab opens, by hand or at login | It checks first. If there's a new version: "Updating PostLab…", then it restarts as the new one. No answer in 3 s, or not downloaded in 30 s: it opens as usual and carries on in the background |
| While it runs | It checks every hour and downloads in the background |
| Downloaded, and the Mac isn't in use by PostLab | It installs, restarts, and stays in the background |
| Downloaded, but something is in the way | It waits. The window says "Update ready", with **Update now** |
| Quit | A downloaded update is installed on the way out |

**In the way:** a friend's job on this Mac (also one that's done but not finished, at most 30 minutes), your own
job, setup, or an open window, which somebody may be using.

- Just before installing it stops sharing, then looks again for a job, so none can start in between.
- If macOS would ask for an administrator's password, it never does so by itself: only after **Update now**.
- If setup fails after an update (no internet, say), it's retried after 1, 5 and then every 15 minutes.
- The check doesn't depend on Python, the engine or the page, so a version that broke those can still be replaced.
- Check builds and dev mode neither update nor open at login.

### Releasing

- `scripts/release.sh` also makes `PostLab.app.tar.gz` from the **stapled** app, and signs it with PostLab's
  update key, bound to its version. It publishes nothing.
- `scripts/publish.sh <version>` is new and separate, because it reaches every Mac within about an hour. It
  uploads the `.dmg`, the archive and `latest.json` as a GitHub release of this repository. It refuses a commit whose **Checks** aren't green, and a version that
  `CHANGELOG.md` says nothing about; those lines are the release's notes. Once the user has typed the version, it puts the page behind invite links online if that changed, waits until it's
  there, and only then publishes.
- **Updates work from the day the repository is public.** Until then installed apps can't reach its releases; they
  carry on as they are, and say nothing about it.
- A bad version is fixed by publishing a higher one. There's no going back to a lower one.

**The update key.** Tauri requires one and it can't be turned off. Installed apps accept only updates signed with
it, so **if it's lost, everyone has to install by hand again**. It's made once, kept out of git, and the user keeps
a second copy.

**Before the repository goes public** (the user does that, once 0.5 is ready): its whole history is searched for
keys and personal details, and it gets a licence.

## New dependencies

`tauri-plugin-updater` 2.14. No plugin for opening at login: the LaunchAgent is a small file PostLab writes itself
(`login.rs`), because it needs two keys the plugin leaves out. One shows it as PostLab in System Settings. The other
stops macOS from killing the updated app: it kills whatever a login item started once that item exits. For the
same reason the restart goes through `open`, not from the old process.

## Check early (it changes the plan if it fails)

An older signed and notarized build updates itself to a newer one, and the new one reads the Keychain without a
prompt, opens without a Gatekeeper warning, and still opens at login.

## Testing

- **Core (Rust):** when to install is a plain function of the state above, with a test for each row and each thing
  in the way; retry times; sharing remembered.
- **With a local server:** no update, a newer one, a wrong signature, an older version, a cut-off download, no answer.
- **By hand:** log out and in; the check above, on this Mac, then on the friend's.

## Success criteria

1. From an installed 0.5.0, publishing 0.5.1 reaches an idle Mac, with sharing back on, within 75 minutes and
   nobody touching it.
2. Opening an outdated PostLab by hand ends in the new version with no click.
3. An update that arrives during a job waits, and the job finishes.
4. After login: PostLab is in the menu bar, no window appeared, and sharing is as it was left.
5. An archive with a wrong signature is never installed.
6. A version that adds a Rust change **and** a Python package works after updating.

## Boundaries

- **Ask first:** publishing any version; a different place for downloads.
- **Never:** interrupt a job to update; put the update key in git, logs or arguments.

## Out of scope

Beta channel, partial downloads, release notes in the app, updating Windows and Linux.
