#!/usr/bin/env bash
# The old Swift app, kept until 0.4 passes its gate (scripts/build-app.sh builds PostLab). Build build/PostLab.app: compile, bundle the pinned uv, the postlab wheel, requirements.lock
# and the Self-test dataset, then sign (Developer ID, hardened runtime).
# Not notarized; scripts/release.sh (T24) does that.
#
#   scripts/build-swift-app.sh [--debug]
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
#   POSTLAB_BUNDLE_ID=com.srujan.postlab.check scripts/build-swift-app.sh
#   open --env CFFIXED_USER_HOME=<empty folder> build/PostLab.app
BUNDLE_ID="${POSTLAB_BUNDLE_ID:-com.srujan.postlab}"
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

step "swift build ($CONFIG)"
swift build --package-path "$REPO/app" -c "$CONFIG" --arch arm64 -q
BIN="$(swift build --package-path "$REPO/app" -c "$CONFIG" --arch arm64 --show-bin-path)"

step "assemble $APP (version $VERSION)"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Helpers" "$APP/Contents/Resources"
cp "$BIN/PostLab" "$APP/Contents/MacOS/PostLab"
cp "$OUT/uv/x/uv-aarch64-apple-darwin/uv" "$APP/Contents/Helpers/uv"
mkdir -p "$APP/Contents/Resources/python"
cp "$WHEEL" "$PY/requirements.lock" "$APP/Contents/Resources/python/"
cp "$REPO/python/src/postlab/recipes/data/pirate_toy.jsonl" "$APP/Contents/Resources/"
BUILD_NUMBER="$(git -C "$REPO" rev-list --count HEAD 2>/dev/null || echo 1)"
cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleExecutable</key><string>PostLab</string>
  <key>CFBundleIdentifier</key><string>$BUNDLE_ID</string>
  <key>CFBundleName</key><string>PostLab</string>
  <key>CFBundleDisplayName</key><string>PostLab</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>$VERSION</string>
  <key>CFBundleVersion</key><string>$BUILD_NUMBER</string>
  <key>LSMinimumSystemVersion</key><string>15.0</string>
  <key>LSArchitecturePriority</key><array><string>arm64</string></array>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSLocalNetworkUsageDescription</key>
  <string>PostLab connects straight to your friend's Mac when it's on the same network, which is faster. If you don't allow this, it still works through the internet.</string>
</dict></plist>
PLIST

step "sign (inside out, hardened runtime)"
codesign --force --options runtime --timestamp --identifier "$BUNDLE_ID.uv" \
  --sign "$POSTLAB_SIGN_IDENTITY" "$APP/Contents/Helpers/uv"
codesign --force --options runtime --timestamp --sign "$POSTLAB_SIGN_IDENTITY" "$APP"
codesign --verify --deep --strict "$APP"
step "done: $APP"
