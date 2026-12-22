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
   - `tauri build` builds the app (0.4; before that, `swift build`).
3. **Bundle:** assemble `build/PostLab.app`:
   - Info.plist: `CFBundleIdentifier=com.srujan.postlab`, `LSMinimumSystemVersion=15.0`,
     and the version and build number;
   - `uv` (pinned version, SHA-256 checked), the wheel, the lock file, and the pirate
     dataset.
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
10. Output: `dist/PostLab-<version>.dmg` plus `dist/PostLab-<version>.sha256`.

## Risk to check first (T1: passed locally on 2026-12-20, friend's Mac pending)

The Python runtime and the packages that `uv` downloads on first launch, including MLX's
compiled `.so` files, are **not inside the notarized bundle**. They should run fine,
because:
- files that `uv` downloads don't get the quarantine flag, so Gatekeeper doesn't check
  them;
- they run as separate processes, so the app's hardened runtime doesn't apply to them.

This is the biggest unknown in V1. The **first task** in the plan is a throwaway check:
notarize a minimal app that runs `uv` → Python → `import mlx`, install it on a Mac that's
never had it, and confirm it works.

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
   onboarding, runtime setup and Self-test pass.

## Boundaries

- **Never:** commit `.env.release`, certificates or notary credentials; skip signature
  verification; use `--deep` to sign (only to verify).
- **Ask first:** changing the bundle ID or the minimum macOS version.

## Out of scope (deferred)

- CI-driven releases (GitHub Actions with signing secrets).
- Sparkle auto-update feeds and delta updates.

## Resolved questions

1. The notary profile name will come from `--notary-profile`, `POSTLAB_NOTARY_PROFILE` or a git-ignored `.env.release`, which the user fills in. It's never committed.
