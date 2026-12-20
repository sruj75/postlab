#!/usr/bin/env bash
# T1 spike (throwaway): build → sign → notarize → staple PostLabSpike.dmg.
# Usage: spikes/notarize-uv/build.sh [--no-notarize]
# Reads POSTLAB_NOTARY_PROFILE and POSTLAB_SIGN_IDENTITY from <repo>/.env.release.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
NOTARIZE=1
[[ "${1:-}" == "--no-notarize" ]] && NOTARIZE=0

# shellcheck disable=SC1091
source "$REPO/.env.release"
: "${POSTLAB_SIGN_IDENTITY:?set in .env.release}"
: "${POSTLAB_NOTARY_PROFILE:?set in .env.release}"

UV_VERSION=0.14.0
UV_SHA256=9f29a3f22aff771cb5695eb5e3f77e359177e6d09ea0278b0aa3928ec6b63fb1
VERSION=0.0.1
BUNDLE_ID=com.srujan.postlab.spike
OUT="$REPO/build/spike"
APP="$OUT/PostLabSpike.app"
DMG="$REPO/dist/PostLab-Spike-$VERSION.dmg"

step() { printf '\n==> %s\n' "$*"; }

step "Fetch uv $UV_VERSION (SHA-256 pinned)"
mkdir -p "$OUT/uv"
TGZ="$OUT/uv/uv-$UV_VERSION.tar.gz"
if [[ ! -f "$TGZ" ]]; then
  curl -fsSL -o "$TGZ" "https://github.com/astral-sh/uv/releases/download/$UV_VERSION/uv-aarch64-apple-darwin.tar.gz"
fi
echo "$UV_SHA256  $TGZ" | shasum -a 256 -c -
rm -rf "$OUT/uv/x" && mkdir -p "$OUT/uv/x" && tar -xzf "$TGZ" -C "$OUT/uv/x"

step "Compile"
swift build --package-path "$HERE" -c release --arch arm64
BIN="$(swift build --package-path "$HERE" -c release --arch arm64 --show-bin-path)/PostLabSpike"

step "Assemble $APP"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Helpers"
cp "$BIN" "$APP/Contents/MacOS/PostLabSpike"
cp "$OUT/uv/x/uv-aarch64-apple-darwin/uv" "$APP/Contents/Helpers/uv"
cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleExecutable</key><string>PostLabSpike</string>
  <key>CFBundleIdentifier</key><string>$BUNDLE_ID</string>
  <key>CFBundleName</key><string>PostLab Spike</string>
  <key>CFBundleDisplayName</key><string>PostLab Spike</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>$VERSION</string>
  <key>CFBundleVersion</key><string>1</string>
  <key>LSMinimumSystemVersion</key><string>14.0</string>
  <key>LSArchitecturePriority</key><array><string>arm64</string></array>
  <key>NSHighResolutionCapable</key><true/>
</dict></plist>
PLIST

step "Sign (inside out, hardened runtime, secure timestamp)"
codesign --force --options runtime --timestamp --identifier "$BUNDLE_ID.uv" \
  --sign "$POSTLAB_SIGN_IDENTITY" "$APP/Contents/Helpers/uv"
codesign --force --options runtime --timestamp --sign "$POSTLAB_SIGN_IDENTITY" "$APP"
codesign --verify --deep --strict --verbose=2 "$APP"

step "Package $DMG"
mkdir -p "$REPO/dist"
STAGE="$OUT/dmg-stage"
rm -rf "$STAGE" "$DMG" && mkdir -p "$STAGE"
cp -R "$APP" "$STAGE/"
ln -s /Applications "$STAGE/Applications"
hdiutil create -quiet -volname "PostLab Spike" -srcfolder "$STAGE" -ov -format UDZO "$DMG"
codesign --force --timestamp --sign "$POSTLAB_SIGN_IDENTITY" "$DMG"

if [[ $NOTARIZE == 1 ]]; then
  step "Notarize (waits for Apple)"
  RESULT="$(xcrun notarytool submit "$DMG" --keychain-profile "$POSTLAB_NOTARY_PROFILE" --wait --output-format json)"
  echo "$RESULT"
  STATUS="$(/usr/bin/python3 -c 'import json,sys; print(json.loads(sys.argv[1])["status"])' "$RESULT")"
  if [[ "$STATUS" != "Accepted" ]]; then
    ID="$(/usr/bin/python3 -c 'import json,sys; print(json.loads(sys.argv[1])["id"])' "$RESULT")"
    xcrun notarytool log "$ID" --keychain-profile "$POSTLAB_NOTARY_PROFILE"
    exit 1
  fi
  step "Staple and check"
  xcrun stapler staple "$DMG"
  xcrun stapler validate "$DMG"
  spctl -a -vv -t install "$DMG"
  MNT="$(mktemp -d)"
  hdiutil attach -quiet -nobrowse -readonly -mountpoint "$MNT" "$DMG"
  spctl -a -vv "$MNT/PostLabSpike.app" || { hdiutil detach -quiet "$MNT"; exit 1; }
  hdiutil detach -quiet "$MNT"
fi

shasum -a 256 "$DMG" | tee "$DMG.sha256"
step "Done: $DMG"
