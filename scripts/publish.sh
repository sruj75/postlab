#!/usr/bin/env bash
# Sends a version that release.sh made to everyone: within about an hour, every Mac with PostLab
# has installed it by itself. There's no way back except a higher version, so it asks first.
# Then it puts the page behind invite links online, if that changed, and publishes with the notes in CHANGELOG.md.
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
CHECKS="$(gh api "repos/sruj75/postlab/commits/$COMMIT/check-runs?check_name=Checks" \
  -q '[.check_runs[].conclusion // "still running"] | unique | join(", ")' 2>/dev/null)" ||
  fail "commit $COMMIT isn't on GitHub yet"
[[ "$CHECKS" == success ]] || fail "the checks of $COMMIT aren't green: ${CHECKS:-there are none}"
NOTES="$(awk -v version="$VERSION" '/^## /{on = ($2 == version); next} on' "$REPO/CHANGELOG.md")"
[[ "$NOTES" == *[![:space:]]* ]] || fail "CHANGELOG.md says nothing about $VERSION"
[[ "$NOTES" != *"Not released yet"* ]] || fail "CHANGELOG.md says that $VERSION isn't released yet: put the date there"
# Every new PostLab opens this page once, and every invite link leads to it.
LINK_PAGE="$(sed -n 's/^const LINK_PAGE: &str = "\(.*\)";$/\1/p' "$REPO/desktop/crates/core/src/app.rs")"
[[ -n "$LINK_PAGE" ]] || fail "no LINK_PAGE in desktop/crates/core/src/app.rs"
# GitHub keeps a page for ten minutes, but not under an address that nobody has asked for.
page_is_new() { curl -fsSL --max-time 20 "$LINK_PAGE?$RANDOM$RANDOM" 2>/dev/null | cmp -s - "$REPO/page/index.html"; }
PAGE="stays as it is"
if ! page_is_new; then
  PAGE="goes online first"
  [[ "$(gh api repos/sruj75/postlab/pages -q .build_type 2>/dev/null)" == workflow ]] ||
    fail "GitHub Pages is off: Settings > Pages > Source: GitHub Actions"
  gh api "repos/sruj75/postlab/contents/page/index.html?ref=main" -H "Accept: application/vnd.github.raw" |
    cmp -s - "$REPO/page/index.html" || fail "page/index.html on main is another one than here"
fi

ls -lh "${FILES[@]}"
printf '\n%s\n\nThe page behind invite links (%s) %s.\n' "$NOTES" "$LINK_PAGE" "$PAGE"
printf 'Send PostLab %s to every Mac that has PostLab? Type the version to confirm: ' "$VERSION"
read -r answer
[[ "$answer" == "$VERSION" ]] || fail "not published"
if ! page_is_new; then
  gh workflow run page.yml --repo sruj75/postlab --ref main
  for ((i = 0; i < ${PAGE_TRIES:-60}; i++)); do page_is_new && break; sleep 5; done
  page_is_new || fail "$LINK_PAGE isn't this version's yet, so nothing is published. See the workflow \"Invite page\""
fi
# The page behind an invite link downloads the newest version under this name (page/index.html).
cp "$DIST/PostLab-$VERSION.dmg" "$DIST/PostLab.dmg"
gh release create "v$VERSION" "${FILES[@]}" "$DIST/PostLab.dmg" --repo sruj75/postlab --target "$COMMIT" --title "PostLab $VERSION" --latest --notes "$NOTES"
