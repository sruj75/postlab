#!/usr/bin/env bash
# Build build/PostLab.app, the Tauri app: compile, bundle the pinned uv, the postlab wheel, requirements.lock
# and the Self-test dataset, then sign (Developer ID, hardened runtime).
# Not notarized; scripts/release.sh does that.
#
#   scripts/build-app.sh [--debug]
#   open --env POSTLAB_DEV_PYTHON_PROJECT=$PWD/python build/PostLab.app
set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
CONFIG=release
[[ "${1:-}" == "--debug" ]] && CONFIG=debug

# An identity passed in (release.sh --identity) wins over the one in .env.release.
PASSED_IDENTITY="${POSTLAB_SIGN_IDENTITY:-}"
# shellcheck disable=SC1091
[[ -f "$REPO/.env.release" ]] && source "$REPO/.env.release"
POSTLAB_SIGN_IDENTITY="${PASSED_IDENTITY:-${POSTLAB_SIGN_IDENTITY:-}}"
: "${POSTLAB_SIGN_IDENTITY:?set POSTLAB_SIGN_IDENTITY in .env.release}"

UV_VERSION=0.14.0
UV_SHA256=9f29a3f22aff771cb5695eb5e3f77e359177e6d09ea0278b0aa3928ec6b63fb1
VERSION="$(sed -n 's/^version = "\(.*\)"/\1/p' "$REPO/python/pyproject.toml")"
# A check build, kept apart from the installed PostLab (its own settings, keys and files):
#   POSTLAB_BUNDLE_ID=com.srujan.postlab.check scripts/build-app.sh
#   open --env CFFIXED_USER_HOME=<empty folder> build/PostLab.app
BUNDLE_ID="${POSTLAB_BUNDLE_ID:-com.srujan.postlab}"
# Where the app looks for new versions, and the public half of the key they're signed with. Check
# builds have neither, so they never replace themselves; a test can give them its own:
#   POSTLAB_UPDATE_URL=http://127.0.0.1:8000/latest.json POSTLAB_UPDATE_PUBKEY=<key> …
UPDATE_URL="${POSTLAB_UPDATE_URL:-}"
UPDATE_PUBKEY="${POSTLAB_UPDATE_PUBKEY:-}"
if [[ "$BUNDLE_ID" == com.srujan.postlab && -z "$UPDATE_URL" ]]; then
  UPDATE_URL="https://github.com/sruj75/postlab/releases/latest/download/latest.json"
  UPDATE_PUBKEY="$(cat "$REPO/desktop/update.pub")" || { echo "no desktop/update.pub: see SPEC-auto-update" >&2; exit 1; }
fi
# The service that people connect through (service/), as an https address. A check build has none
# unless it's given one, and then can't connect with anybody new.
export POSTLAB_CONNECT_URL="${POSTLAB_CONNECT_URL:-}"
if [[ "$BUNDLE_ID" == com.srujan.postlab && -z "$POSTLAB_CONNECT_URL" ]]; then
  POSTLAB_CONNECT_URL="$(cat "$REPO/desktop/connect.url")" || { echo "no desktop/connect.url: deploy service/ first" >&2; exit 1; }
fi
case "$POSTLAB_CONNECT_URL" in
  ""|https://*|http://127.0.0.1:*) ;;
  *) echo "the service needs https" >&2; exit 1 ;;
esac
# What opens links. Another one for check builds, or a click could open the wrong PostLab.
SCHEME=postlab
[[ "$BUNDLE_ID" == com.srujan.postlab ]] || SCHEME=postlab-check
ENDPOINTS="[]"
[[ -n "$UPDATE_URL" ]] && ENDPOINTS="[\"$UPDATE_URL\"]"
INSECURE=false
[[ "$UPDATE_URL" == http://127.0.0.1:* ]] && INSECURE=true
OUT="$REPO/build"
APP="$OUT/PostLab.app"

step() { printf '==> %s\n' "$*"; }

step "uv $UV_VERSION (SHA-256 pinned)"
mkdir -p "$OUT/uv"
TGZ="$OUT/uv/uv-$UV_VERSION.tar.gz"
[[ -f "$TGZ" ]] || curl -fsSL -o "$TGZ" \
  "https://github.com/astral-sh/uv/releases/download/$UV_VERSION/uv-aarch64-apple-darwin.tar.gz"
echo "$UV_SHA256  $TGZ" | shasum -a 256 -c - >/dev/null
rm -rf "$OUT/uv/x" && mkdir -p "$OUT/uv/x" && tar -xzf "$TGZ" -C "$OUT/uv/x"

step "postlab wheel and hashed requirements.lock"
PY="$OUT/python"
rm -rf "$PY" && mkdir -p "$PY"
uv build --quiet --wheel --project "$REPO/python" -o "$PY"
uv export --quiet --project "$REPO/python" --frozen --no-dev --extra engine --no-emit-project \
  --no-header --format requirements-txt -o "$PY/requirements.lock"
# Every requirement must be an exact pin with a hash: no URLs, no ranges (SPEC-app-shell).
awk '
  function close_pin() { if (pin != "" && !hashed) { print "no hash: " pin; bad = 1 } }
  /^[A-Za-z0-9]/ {
    close_pin(); pin = $0; hashed = 0; n++
    if ($0 !~ /^[A-Za-z0-9._-]+==[^ ;]+( ; .*)? \\$/) { print "not an exact pin: " $0; bad = 1 }
  }
  /^ +--hash=sha256:[0-9a-f]{64}/ { hashed = 1 }
  END { close_pin(); if (n == 0 || bad) exit 1 }
' "$PY/requirements.lock"
WHEEL="$(ls "$PY"/postlab-"$VERSION"-py3-none-any.whl)"

step "tauri build ($CONFIG, version $VERSION)"
CLI="$REPO/desktop/node_modules/.bin/tauri"
[[ -x "$CLI" ]] || npm --prefix "$REPO/desktop" ci --silent
BUILD_NUMBER="$(git -C "$REPO" rev-list --count HEAD 2>/dev/null || echo 1)"
cat > "$OUT/tauri.json" <<JSON
{
  "version": "$VERSION",
  "identifier": "$BUNDLE_ID",
  "plugins": { "updater": {
    "endpoints": $ENDPOINTS, "pubkey": "$UPDATE_PUBKEY", "dangerousInsecureTransportProtocol": $INSECURE
  }, "deep-link": { "desktop": { "schemes": ["$SCHEME"] } } },
  "bundle": { "macOS": { "bundleVersion": "$BUILD_NUMBER", "files": {
    "Helpers/uv": "$OUT/uv/x/uv-aarch64-apple-darwin/uv",
    "Resources/python/$(basename "$WHEEL")": "$WHEEL",
    "Resources/python/requirements.lock": "$PY/requirements.lock",
    "Resources/pirate_toy.jsonl": "$REPO/python/src/postlab/recipes/data/pirate_toy.jsonl"
  } } }
}
JSON
FLAGS=(--bundles app --no-sign --config "$OUT/tauri.json")
[[ "$CONFIG" == debug ]] && FLAGS+=(--debug)
(cd "$REPO/desktop" && "$CLI" build "${FLAGS[@]}")
TARGET="$(cd "$REPO/desktop" && cargo metadata --no-deps --format-version 1 \
  | sed -n 's/.*"target_directory":"\([^"]*\)".*/\1/p')"
rm -rf "$APP"
ditto "$TARGET/$CONFIG/bundle/macos/PostLab.app" "$APP"

step "sign (inside out, hardened runtime)"
codesign --force --options runtime --timestamp --identifier "$BUNDLE_ID.uv" \
  --sign "$POSTLAB_SIGN_IDENTITY" "$APP/Contents/Helpers/uv"
codesign --force --options runtime --timestamp --sign "$POSTLAB_SIGN_IDENTITY" "$APP"
codesign --verify --deep --strict "$APP"
step "done: $APP"
