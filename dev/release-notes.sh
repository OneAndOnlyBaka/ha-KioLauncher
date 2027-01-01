#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Prints the text of a release: the section of CHANGELOG.md that belongs to a version, with links that work outside
# the repository. Ends with an explanation and status 1 if there is none, so that nothing is published without one.
#
#   release-notes.sh <version> [<version before>]      1.0.0 or 1.0.0-feature.1, without "v"
set -euo pipefail

die() { echo "release-notes: $*" >&2; exit 1; }

[[ ${1:-} =~ ^[0-9]+\.[0-9]+\.[0-9]+(-(feature|bug)\.[0-9]+)?$ ]] || die "'${1:-}' is no version like 1.0.0 or 1.0.0-feature.1"
version=$1 before=${2:-}
file=${CHANGELOG:-$(cd "$(dirname "$0")/.." && pwd)/CHANGELOG.md}
repo=https://github.com/OneAndOnlyBaka/ha-KioLauncher

text=$(awk -v wanted="## $version" '$0 == wanted { on = 1; next } /^## / { on = 0 } on' "$file")
[[ $text =~ [^[:space:]] ]] || die "CHANGELOG.md has no section '## $version'"

# At the tag, so that the text still fits when the documents have moved on.
sed -E "s#\]\((docs/|README|CHANGELOG)#](${repo}/blob/v${version}/\1#g" <<<"$text" | sed '/./,$!d'
if [[ -n $before ]]; then printf '\n[All changes since %s](%s/compare/v%s...v%s)\n' "$before" "$repo" "$before" "$version"; fi
