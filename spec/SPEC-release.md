# Spec: release — V1

Status: **approved** 2026-12-20. Module id: `release`. Depends on `app-shell`.

## Objective

One command takes a clean checkout to a **signed, notarized, stapled `PostLab.dmg`** that
the friend can download and open with no Gatekeeper warning.

## Command

```
scripts/release.sh --notary-profile <keychain-profile> [--identity <sha1>] [--version 0.1.0]
```

Both values can also come from `POSTLAB_NOTARY_PROFILE` and `POSTLAB_SIGN_IDENTITY`,
which can be set in a git-ignored `.env.release`. If `--identity` isn't given, the script
picks the first valid "Developer ID Application" identity by SHA-1 hash and prints which
one it used. The Keychain has 3 identical identities.

## Steps (the script stops at the first failure)

1. **Preflight:**
   - the git tree is clean;
   - the core's tests (`cargo test`), the interface's (`npm test`) and the Python fast tests pass;
   - the signing identity and the notary profile exist (`xcrun notarytool history
     --keychain-profile …`).
2. **Build:**
   - `uv build` creates the `postlab` wheel;
   - `uv export --frozen --no-dev --extra engine` creates `requirements.lock`, with hashes;
   - `tauri build` builds the app.
3. **Bundle:** assemble `build/PostLab.app`:
   - Info.plist: `CFBundleIdentifier=com.srujan.postlab`, `LSMinimumSystemVersion=15.0`,
     and the version and build number;
   - `uv` (pinned version, SHA-256 checked), the wheel and the lock file.
4. **Sign, inside out**, with `codesign --force --options runtime --timestamp --sign
   <identity>`: first `Contents/Helpers/uv` (with `--identifier com.srujan.postlab.uv`), then the app.
   (Changed at T24: there's no `app.entitlements` file, since there are no entitlements to
   declare. Checkpoint C's build was notarized without one.)
   App Sandbox is off. No special entitlements are needed, because Python runs as a
   separate process.
5. **Verify** with `codesign --verify --deep --strict --verbose=2`.
6. **Package:**
   - `hdiutil create` makes a UDZO `.dmg` containing the app and an `/Applications`
     shortcut;
   - the `.dmg` is signed.
7. **Notarize** with `xcrun notarytool submit PostLab.dmg --keychain-profile … --wait`. If
   it's rejected, the script fetches and prints `notarytool log` and exits non-zero.
8. **Staple** with `xcrun stapler staple` on the `.dmg`.

   Changed at T24: the app is notarized and stapled first (zipped, before step 6), and
   the `.dmg` is built around the stapled app. With only the `.dmg` stapled, Apple's
   `syspolicy_check distribution` reported "Notary Ticket Missing" (Fatal) for the app
   once it was out of the `.dmg`: a first launch with no network couldn't verify it.
9. **Check:**
   - `spctl -a -vv -t install PostLab.dmg` and `spctl -a -vv build/PostLab.app` both say
     `source=Notarized Developer ID`;
   - `xcrun stapler validate` passes for the app and the `.dmg`;
   - `syspolicy_check distribution` passes for the app inside the `.dmg`.
   For a real release, step 1 also looks for a few lines about this version in `CHANGELOG.md`, with a date.
10. Output: `dist/PostLab-<version>.dmg` plus `dist/PostLab-<version>.sha256`.

## Before anything is merged or published

`.github/workflows/checks.yml` runs for every pull request, and for `main` after it. `main` takes a change only if **Checks** is green: the Python tests (on Linux, in parts), the
pages' tests, the code's style, and the links in the documents. A Mac of GitHub's also runs the Rust tests, builds the app and starts it. GitHub has few Macs, so that one doesn't
hold anything up: look at it all the same. If it got no Mac at all, `again.yml` asks for one again, up to four times.

Signing stays on the user's Mac, so the certificates and the update key never leave it.

## Licences

PostLab is under Apache 2.0. `scripts/licences.py` collects the licences of everything inside the app into `Resources/licences.txt`. The build stops if one doesn't go with ours, or if a
package says nothing.

## What isn't in the notarized bundle

The Python runtime and the packages that `uv` downloads on first launch, with PyTorch's compiled files. They run fine (checked on 2026-12-20 on two Macs), because:
- files that `uv` downloads don't get the quarantine flag, so Gatekeeper doesn't check
  them;
- they run as separate processes, so the app's hardened runtime doesn't apply to them.

## Testing strategy

- `scripts/release.sh --dry-run` runs steps 1–6 and 9 with local signing only, without
  notarizing, and is safe to run often. It allows an uncommitted tree (with a warning),
  writes `dist/PostLab-<version>-dryrun.dmg`, and step 9 expects
  `source=Unnotarized Developer ID` instead. `--version` doesn't set the version: it checks
  that it matches `python/pyproject.toml`, which the wheel is built from.
- **Manual:** copy the final `.dmg` to a Mac (or a new macOS user account) that's never
  run PostLab, download it through a browser so it gets quarantined, and open it. There
  should be no warning, and onboarding should start.

## Success criteria

1. One command creates the `.dmg`. With no network problems, it finishes in under 15
   minutes, most of which is waiting for notarization.
2. All step 9 checks pass.
3. Opening the `.dmg` on a fresh Mac shows **at most** macOS's standard "downloaded from the Internet,
   are you sure you want to open it?" confirmation. That prompt is normal for every notarized app. It
   must never show the blocking "cannot be opened" or "Apple could not verify" dialog. Then
   onboarding and runtime setup pass, and `chat.py` trains on this Mac.

## Boundaries

- **Never:** commit `.env.release`, certificates or notary credentials; skip signature
  verification; use `--deep` to sign (only to verify).
- **Ask first:** changing the bundle ID or the minimum macOS version.

## Out of scope (deferred)

- Releases made by GitHub, with the signing secrets there.
- Delta updates. Whole ones are in [SPEC-auto-update](SPEC-auto-update.md).

## Resolved questions

1. The notary profile name will come from `--notary-profile`, `POSTLAB_NOTARY_PROFILE` or a git-ignored `.env.release`, which the user fills in. It's never committed.
