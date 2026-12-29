#!/usr/bin/env bash
# Sends a version that release.sh made to everyone: within about an hour, every Mac with PostLab
# has installed it by itself. There's no way back except a higher version, so it asks first.
#
#   scripts/publish.sh <version>
set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
VERSION="${1:?which version?}"
DIST="$REPO/dist"
FILES=("$DIST/PostLab-$VERSION.dmg" "$DIST/PostLab-$VERSION.sha256" "$DIST/PostLab-$VERSION.app.tar.gz" "$DIST/latest.json")

fail() { printf 'publish: %s\n' "$*" >&2; exit 1; }
for file in "${FILES[@]}"; do [[ -f "$file" ]] || fail "$file is missing: run scripts/release.sh first"; done
grep -qF "\"version\": \"$VERSION\"" "$DIST/latest.json" || fail "dist/latest.json is for another version"
[[ -z "$(git -C "$REPO" status --porcelain)" ]] || fail "the git tree isn't clean"
COMMIT="$(git -C "$REPO" rev-parse HEAD)"
[[ "$(gh repo view sruj75/postlab --json visibility -q .visibility)" == PUBLIC ]] ||
  fail "the repository is private, so installed apps couldn't download this"
gh api "repos/sruj75/postlab/commits/$COMMIT" >/dev/null 2>&1 || fail "commit $COMMIT isn't on GitHub yet"
# Every new PostLab opens this page once, and every invite link leads to it.
LINK_PAGE="$(sed -n 's/^const LINK_PAGE: &str = "\(.*\)";$/\1/p' "$REPO/desktop/crates/core/src/app.rs")"
[[ -n "$LINK_PAGE" ]] || fail "no LINK_PAGE in desktop/crates/core/src/app.rs"
curl -fsSL --max-time 20 "$LINK_PAGE" | cmp -s - "$REPO/page/index.html" ||
  fail "$LINK_PAGE isn't this version's page/index.html: run the workflow \"Invite page\" first"

ls -lh "${FILES[@]}"
printf 'Send PostLab %s to every Mac that has PostLab? Type the version to confirm: ' "$VERSION"
read -r answer
[[ "$answer" == "$VERSION" ]] || fail "not published"
# The page behind an invite link downloads the newest version under this name (page/index.html).
cp "$DIST/PostLab-$VERSION.dmg" "$DIST/PostLab.dmg"
gh release create "v$VERSION" "${FILES[@]}" "$DIST/PostLab.dmg" --repo sruj75/postlab --target "$COMMIT" --title "PostLab $VERSION" --latest --notes ""
