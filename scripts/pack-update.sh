#!/usr/bin/env bash
# What installed apps update from: <out>/PostLab-<version>.app.tar.gz, signed for that version, and
# <out>/latest.json, which says where it is.
#
#   scripts/pack-update.sh <PostLab.app> <version> <out> <url of the folder it will be in>
#
# The key comes from TAURI_SIGNING_PRIVATE_KEY_PATH and TAURI_SIGNING_PRIVATE_KEY_PASSWORD.
set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
APP="$1" VERSION="$2" OUT="$3" URL="$4"
ARCHIVE="$OUT/PostLab-$VERSION.app.tar.gz"

mkdir -p "$OUT"
rm -f "$ARCHIVE" "$ARCHIVE.sig"
# Without macOS's own extra files (._*), which would break the app's signature.
COPYFILE_DISABLE=1 tar --no-xattrs -czf "$ARCHIVE" -C "$(dirname "$APP")" "$(basename "$APP")"
CHECK="$(mktemp -d)"
trap 'rm -rf "$CHECK"' EXIT
tar -xzf "$ARCHIVE" -C "$CHECK"
codesign --verify --deep --strict "$CHECK/$(basename "$APP")"

"$REPO/desktop/node_modules/.bin/tauri" signer sign --app-version "$VERSION" "$ARCHIVE" >/dev/null
cat > "$OUT/latest.json" <<JSON
{
  "version": "$VERSION",
  "pub_date": "$(date -u +%Y-%m-%dT%H:%M:%SZ)",
  "platforms": {
    "darwin-aarch64": { "url": "$URL/$(basename "$ARCHIVE")", "signature": "$(cat "$ARCHIVE.sig")" }
  }
}
JSON
echo "$ARCHIVE"
