#!/usr/bin/env bash
# One command from a clean checkout to a signed, notarized, stapled dist/PostLab-<version>.dmg
# (SPEC-release). Stops at the first failure.
#
#   scripts/release.sh [--notary-profile <profile>] [--identity <sha1>] [--version 0.1.0]
#   scripts/release.sh --dry-run     # steps 1-6 and 9, no notarization: safe to run often
#
# --notary-profile and --identity can also come from POSTLAB_NOTARY_PROFILE and
# POSTLAB_SIGN_IDENTITY, e.g. in the git-ignored .env.release, as can the update key:
# TAURI_SIGNING_PRIVATE_KEY_PATH and TAURI_SIGNING_PRIVATE_KEY_PASSWORD. Without an identity, the first
# valid "Developer ID Application" one is used. The version comes from python/pyproject.toml;
# --version only checks it.
set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
DIST="$REPO/dist"
APP="$REPO/build/PostLab.app"

# shellcheck disable=SC1091
[[ -f "$REPO/.env.release" ]] && source "$REPO/.env.release"
PROFILE="${POSTLAB_NOTARY_PROFILE:-}"
IDENTITY="${POSTLAB_SIGN_IDENTITY:-}"
WANT_VERSION=""
DRY_RUN=0

usage() { sed -n '2,12s/^# \{0,1\}//p' "$0"; exit "${1:-0}"; }
while [[ $# -gt 0 ]]; do
  case "$1" in
    --notary-profile) PROFILE="${2:?--notary-profile needs a value}"; shift 2 ;;
    --identity) IDENTITY="${2:?--identity needs a value}"; shift 2 ;;
    --version) WANT_VERSION="${2:?--version needs a value}"; shift 2 ;;
    --dry-run) DRY_RUN=1; shift ;;
    -h|--help) usage ;;
    *) echo "unknown argument: $1" >&2; usage 2 >&2 ;;
  esac
done

step() { printf '\n==> %s\n' "$*"; }
fail() { printf 'release: %s\n' "$*" >&2; exit 1; }
# shows: run a command, print its output, and succeed if the output contains the text.
# (Captured first: spctl exits non-zero on an unnotarized file, and grep -q in a pipe can
# SIGPIPE the command, either of which pipefail would count as a failure.)
shows() { local text="$1" out; shift; out="$("$@" 2>&1 || true)"; printf '%s\n' "$out"; grep -qF -- "$text" <<<"$out"; }
quiet_shows() { shows "$@" >/dev/null; }
# has_line: the command's output has exactly this line.
has_line() { local line="$1" out; shift; out="$("$@" 2>&1 || true)"; grep -qxF -- "$line" <<<"$out"; }
START=$SECONDS

VERSION="$(sed -n 's/^version = "\(.*\)"/\1/p' "$REPO/python/pyproject.toml")"
[[ -n "$VERSION" ]] || fail "no version in python/pyproject.toml"
[[ -z "$WANT_VERSION" || "$WANT_VERSION" == "$VERSION" ]] ||
  fail "--version $WANT_VERSION, but python/pyproject.toml says $VERSION: bump it there"
NAME="PostLab-$VERSION"
(( DRY_RUN )) && NAME="$NAME-dryrun"
DMG="$DIST/$NAME.dmg"

# 1. Preflight ---------------------------------------------------------------------------
step "1. preflight"
if [[ -n "$(git -C "$REPO" status --porcelain)" ]]; then
  (( DRY_RUN )) || fail "the git tree isn't clean (commit or stash first)"
  echo "warning: the git tree isn't clean (fine for a dry run)"
fi
if [[ -z "$IDENTITY" ]]; then
  IDENTITY="$(security find-identity -v -p codesigning |
    awk '/"Developer ID Application/ && !found { print $2; found = 1 }')"
  [[ -n "$IDENTITY" ]] || fail "no valid Developer ID Application identity in the Keychain"
fi
IDENTITIES="$(security find-identity -v -p codesigning)"
grep -qF -- "$IDENTITY" <<<"$IDENTITIES" ||
  fail "signing identity $IDENTITY isn't a valid codesigning identity here"
echo "signing identity: $(grep -F -- "$IDENTITY" <<<"$IDENTITIES" | head -1 | sed 's/^ *[0-9]*) //')"
if (( ! DRY_RUN )); then
  NOTES="$(awk -v version="$VERSION" '/^## /{on = ($2 == version); next} on' "$REPO/CHANGELOG.md")"
  [[ "$NOTES" == *[![:space:]]* && "$NOTES" != *"Not released yet"* ]] ||
    fail "CHANGELOG.md needs a few lines about $VERSION, with its date"
  [[ -n "$PROFILE" ]] || fail "no notary profile: pass --notary-profile or set POSTLAB_NOTARY_PROFILE"
  xcrun notarytool history --keychain-profile "$PROFILE" >/dev/null ||
    fail "notary profile '$PROFILE' doesn't work (xcrun notarytool store-credentials $PROFILE)"
  echo "notary profile: $PROFILE"
  [[ -f "${TAURI_SIGNING_PRIVATE_KEY_PATH:-}" ]] ||
    fail "no update key: set TAURI_SIGNING_PRIVATE_KEY_PATH (without it, installed apps can't take this version)"
  export TAURI_SIGNING_PRIVATE_KEY_PATH TAURI_SIGNING_PRIVATE_KEY_PASSWORD="${TAURI_SIGNING_PRIVATE_KEY_PASSWORD:-}"
fi
echo "tests: core, interface and Python…"
npm --prefix "$REPO/desktop" ci --silent || fail "npm ci failed"
# Everything the tests need (PyTorch, pytest), once, before two test runs share it.
uv sync --quiet --project "$REPO/python" --locked --all-extras || fail "the Python environment failed"
LOGS="$(mktemp -d)"
PIDS=() NAMES=()
check() { local name="$1"; shift; "$@" >"$LOGS/$name" 2>&1 & PIDS+=($!); NAMES+=("$name"); }
# From its folder: desktop/.cargo/config.toml counts only there.
check core env -C "$REPO/desktop" cargo test --workspace
check interface npm --prefix "$REPO/desktop" test
PYTESTS="$REPO/python/tests"
check engine uv run --no-sync --project "$REPO/python" pytest -q "$PYTESTS/engine"
check python uv run --no-sync --project "$REPO/python" pytest -q "$PYTESTS" --ignore "$PYTESTS/engine"
FAILED=""
for i in "${!PIDS[@]}"; do wait "${PIDS[$i]}" || FAILED+=" ${NAMES[$i]}"; done
[[ -z "$FAILED" ]] || fail "these tests failed:$FAILED (see $LOGS)"
rm -rf "$LOGS"

# 2-4. Build, bundle, sign (uv first, then the app) ---------------------------------------
step "2-4. build, bundle and sign $APP"
POSTLAB_SIGN_IDENTITY="$IDENTITY" "$REPO/scripts/build-app.sh"

# 5. Verify ------------------------------------------------------------------------------
step "5. verify the signature"
codesign --verify --deep --strict --verbose=2 "$APP"
quiet_shows "(runtime)" codesign -dv "$APP" || fail "the app has no hardened runtime"
has_line "Identifier=com.srujan.postlab" codesign -dv "$APP" || fail "wrong bundle identifier"
has_line "Identifier=com.srujan.postlab.uv" codesign -dv "$APP/Contents/Helpers/uv" ||
  fail "uv isn't signed as com.srujan.postlab.uv"

# notarize <file> <what>: submit, wait, and fail with Apple's log if it isn't accepted.
notarize() {
  local result id status
  result="$(xcrun notarytool submit "$1" --keychain-profile "$PROFILE" --wait --output-format json)" ||
    true
  id="$(printf '%s' "$result" | /usr/bin/python3 -I -c 'import json,sys; print(json.load(sys.stdin).get("id",""))' 2>/dev/null || true)"
  status="$(printf '%s' "$result" | /usr/bin/python3 -I -c 'import json,sys; print(json.load(sys.stdin).get("status",""))' 2>/dev/null || true)"
  echo "$2 submission: ${id:-?} status: ${status:-?}"
  if [[ "$status" != "Accepted" ]]; then
    if [[ -n "$id" ]]; then xcrun notarytool log "$id" --keychain-profile "$PROFILE"; else printf '%s\n' "$result"; fi
    fail "notarization of the $2 wasn't accepted"
  fi
}

STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT

if (( ! DRY_RUN )); then
  # 7a. Notarize and staple the app first, so it carries its own ticket once it's copied
  # out of the .dmg (a first launch with no network then still passes Gatekeeper).
  step "7a. notarize the app, then staple it (usually a minute or two)"
  ditto -c -k --keepParent "$APP" "$STAGE/PostLab.zip"
  notarize "$STAGE/PostLab.zip" app
  xcrun stapler staple "$APP"
  rm -f "$STAGE/PostLab.zip"
fi

# 6. Package -----------------------------------------------------------------------------
step "6. package $DMG"
mkdir -p "$DIST" "$STAGE/dmg"
ditto "$APP" "$STAGE/dmg/PostLab.app"
ln -s /Applications "$STAGE/dmg/Applications"
rm -f "$DMG"
hdiutil create -quiet -volname PostLab -srcfolder "$STAGE/dmg" -format UDZO -ov "$DMG"
codesign --force --timestamp --sign "$IDENTITY" "$DMG"
codesign --verify --strict --verbose=2 "$DMG"

if (( ! DRY_RUN )); then
  # 7b-8. Notarize and staple the .dmg ---------------------------------------------------
  step "7b. notarize the .dmg"
  notarize "$DMG" .dmg
  step "8. staple the .dmg"
  xcrun stapler staple "$DMG"
fi

# 9. Check -------------------------------------------------------------------------------
step "9. check"
if (( DRY_RUN )); then
  # Not notarized yet: Gatekeeper should see our Developer ID, just not a ticket.
  shows "source=Unnotarized Developer ID" spctl -a -vv -t install "$DMG" ||
    fail "spctl doesn't see a Developer ID signature on the .dmg"
else
  shows "source=Notarized Developer ID" spctl -a -vv -t install "$DMG" ||
    fail "spctl doesn't accept the .dmg as notarized"
  shows "source=Notarized Developer ID" spctl -a -vv "$APP" ||
    fail "spctl doesn't accept the app as notarized"
  xcrun stapler validate "$APP"
  xcrun stapler validate "$DMG"
  # Apple's pre-distribution check, on the app as the friend gets it: from inside the .dmg.
  mkdir -p "$STAGE/mnt"
  hdiutil attach -quiet -nobrowse -readonly -mountpoint "$STAGE/mnt" "$DMG"
  CHECK="$(syspolicy_check distribution "$STAGE/mnt/PostLab.app" 2>&1 || true)"
  hdiutil detach -quiet "$STAGE/mnt"
  printf '%s\n' "$CHECK"
  grep -q "passed all pre-distribution checks" <<<"$CHECK" ||
    fail "syspolicy_check distribution found a problem (above)"
fi

# 10. What installed apps update from: the stapled app, signed with the update key --------
if (( ! DRY_RUN )); then
  step "10. the update"
  "$REPO/scripts/pack-update.sh" "$APP" "$VERSION" "$DIST" \
    "https://github.com/sruj75/postlab/releases/download/v$VERSION"
fi

# 11. Output -----------------------------------------------------------------------------
(cd "$DIST" && shasum -a 256 "$NAME.dmg" > "$NAME.sha256")
step "done in $(( (SECONDS - START) / 60 )) min $(( (SECONDS - START) % 60 )) s"
echo "$DMG"
cat "$DIST/$NAME.sha256"
(( DRY_RUN )) || echo "Nobody has it yet: scripts/publish.sh $VERSION sends it to every Mac."
