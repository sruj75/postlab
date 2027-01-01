# Spec: release

Status: **approved** 2026-12-20 and 2026-12-24, as it is now 2027-01-02. Module id: `release` ([map](capability-map.md)). How a version is made and published, and how Macs get it by themselves.

## Objective

One command makes a **signed, notarized, stapled `PostLab.dmg`** that a friend can open with no Gatekeeper warning. They install it once. After that PostLab runs whenever they're logged in, sharing if they left it on,
and always the newest version, without them pressing anything.

## Before anything is merged

`.github/workflows/checks.yml` runs for every pull request, and for `main` after it. `main` takes a change only if **Checks** is green: the Python tests (on Linux, in parts), the pages' tests, the code's style, and the
links in the documents. A Mac of GitHub's also runs the Rust tests, builds the app and starts it. GitHub has few Macs, so that one doesn't hold anything up: look at it all the same. If it got no Mac at all,
`again.yml` asks for one again, up to four times.

Signing stays on the user's Mac, so the certificates and the update key never leave it.

## Making a version: `scripts/release.sh`

`--notary-profile` and `--identity` can also come from a git-ignored `.env.release`. Without an identity it takes the first valid "Developer ID Application". It stops at the first failure:

1. **Before:** the git tree is clean, all fast tests pass, identity and notary profile exist, and `CHANGELOG.md` has a few lines about this version, with a date.
2. **Build:** the `postlab` wheel, `requirements.lock` with hashes, and the app, with the pinned `uv` (SHA-256 checked) at `Contents/Helpers/uv`.
3. **Sign, inside out,** with the hardened runtime: `uv`, then the app. No entitlements are needed, because Python runs as a separate process. App Sandbox is off.
4. **Notarize and staple the app first,** then build the `.dmg` around it, sign, notarize and staple that too. With only the `.dmg` stapled, a first launch with no network couldn't verify the app.
5. **Check:** `codesign --verify --deep --strict`, `spctl` says `Notarized Developer ID` for both, `stapler validate` and `syspolicy_check distribution` pass.
6. `dist/PostLab-<version>.dmg` with its `.sha256`, and for updates `PostLab.app.tar.gz` from the **stapled** app, signed with PostLab's update key and bound to its version. It publishes nothing.

`--dry-run` signs only locally and doesn't notarize, so it's safe to run often. `--version` only checks that it matches `python/pyproject.toml`.

**Not in the notarized bundle:** the Python runtime and the packages that `uv` downloads on first launch. They run fine: what `uv` downloads has no quarantine flag, so Gatekeeper doesn't check it, and the app's hardened
runtime doesn't apply to separate processes.

**Licences:** PostLab is under Apache 2.0. `scripts/licences.py` collects those of everything inside the app. The build stops if one doesn't go with ours, or if a package says nothing.

## Publishing: `scripts/publish.sh <version>`

Separate, because it reaches every Mac within about an hour. It uploads the `.dmg`, the archive and `latest.json` as a GitHub release. It refuses a commit whose **Checks** aren't green, and a version that
`CHANGELOG.md` says nothing about; those lines are the release's notes. Once the user has typed the version, it puts the page behind invite links online if that changed, waits until it's there, and only then publishes.

A bad version is fixed by publishing a higher one. There's no going back to a lower one.

**The update key:** installed apps accept only updates signed with it, so **if it's lost, everyone has to install by hand again**. It's kept out of git, and there's a second copy.

## Updating

The **whole signed app** is replaced: Rust code, interface, `uv`, and the Python wheel and lock. The Python environment isn't in it, so when that no longer matches, setup rebuilds it, downloading only packages that
changed.

| When | What happens |
|---|---|
| PostLab opens, by hand or at login | It checks first. If there's a new version: "Updating PostLab…", then it restarts as the new one. No answer in 3 s, or not downloaded in 30 s: it opens as usual and carries on in the background |
| While it runs | It checks every hour and downloads in the background |
| Downloaded, and the Mac isn't in use by PostLab | It installs, restarts, and stays in the background |
| Downloaded, but something is in the way | It waits. The window says "Update ready", with **Update now** |
| Quit | A downloaded update is installed on the way out |

**In the way:** a friend's job on this Mac (also one that's done but not finished, at most 30 minutes), your own job, setup, or an open window, which somebody may be using.

- Just before installing it stops sharing, then looks again for a job, so none can start in between.
- If macOS would ask for an administrator's password, it never does so by itself: only after **Update now**.
- If setup fails after an update, it's retried after 1, 5 and then every 15 minutes.
- The check doesn't depend on Python, the engine or the page, so a version that broke those can still be replaced. Check builds and dev mode neither update nor open at login.

## At login

- PostLab opens with the menu bar item only: no window, no Dock icon, and it doesn't take the keyboard. Opening the window brings the Dock icon, which then stays.
- It's turned on once, after the first setup, and only for an app in an Applications folder. **Open at login** is a switch on Share this Mac. PostLab never turns it back on.
- **Sharing is remembered.** On stays on after a restart, a login or an update, and off stays off.
- The LaunchAgent is a small file PostLab writes itself (`login.rs`), because Tauri's plugin leaves out two keys. One shows it as PostLab in System Settings. The other stops macOS from killing the updated app: it kills
  whatever a login item started once that item exits. For the same reason the restart goes through `open`.

## Testing

- **Core:** when to install is a plain function, with a test for each row and each thing in the way; retry times; sharing remembered.
- **With a local server:** no update, a newer one, a wrong signature, an older version, a cut-off download, no answer.
- **By hand:** download the `.dmg` through a browser on a Mac that has never run PostLab, and open it. Log out and in. An older notarized build updates itself, and the new one reads the Keychain without a prompt.

## Success criteria

1. One command creates the `.dmg`, in under 15 minutes, most of which is waiting for notarization. All checks of step 5 pass.
2. Opening it on a fresh Mac shows **at most** macOS's standard "downloaded from the Internet, are you sure you want to open it?". Never "cannot be opened" or "Apple could not verify". Then setup passes, and `chat.py`
   trains on this Mac.
3. Publishing a version reaches an idle Mac, with sharing back on, within 75 minutes and nobody touching it.
4. Opening an outdated PostLab by hand ends in the new version with no click.
5. An update that arrives during a job waits, and the job finishes.
6. After login: PostLab is in the menu bar, no window appeared, and sharing is as it was left.
7. An archive with a wrong signature is never installed.
8. A version that adds a Rust change **and** a Python package works after updating.

## Boundaries

- **Ask first:** publishing any version; a different place for downloads; changing the bundle ID or the minimum macOS version.
- **Never:** interrupt a job to update; commit `.env.release`, certificates, notary credentials or the update key, or put them in logs or arguments; use `--deep` to sign.

## Out of scope

Releases made by GitHub, with the signing secrets there. A beta channel, partial downloads, release notes in the app, updating Windows and Linux.
