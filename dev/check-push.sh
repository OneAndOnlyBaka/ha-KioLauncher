#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Looks through what is about to be pushed for things that must not leave this machine: private addresses,
# passwords and tokens, paths and e-mail addresses of the developer, key files. Every commit is looked at, not only
# the files as they are in the end: what one commit adds and the next removes is public all the same.
#
#   dev/check-push.sh <commit>...        commits and ranges as "git rev-list" takes them, e.g. origin/develop..HEAD
#   dev/check-push.sh                    everything on HEAD that no branch on origin has yet
#
# dev/hooks/pre-push calls it; "git config core.hooksPath dev/hooks" switches that on. A line that is fine as it
# is goes into dev/check-push.allow, as a regular expression for the whole reported line.
set -uo pipefail
export LC_ALL=C   # files that are no text are among the changes
cd "$(git rev-parse --show-toplevel)"

ALLOW=dev/check-push.allow
PRIVATE_NET='(^|[^0-9.])(192\.168\.[0-9]+\.[0-9]+|10\.[0-9]+\.[0-9]+\.[0-9]+|172\.(1[6-9]|2[0-9]|3[01])\.[0-9]+\.[0-9]+)'
# A value behind "password" counts when it has a digit or a sign in it: "password: String" is code, "password=kx7!pq" is not.
VALUE='[A-Za-z0-9_!#%&*+/=-]'
SECRET="password *[:=] *$VALUE*[0-9!#%&*+/=]$VALUE{3,}"'( |$)|token *[:=] *[A-Za-z0-9_.-]{20,}|BEGIN ([A-Z]+ )*PRIVATE KEY'
QUOTED='(password|passwd|secret|token|api_?key)[a-z_]*["'"'"']? *[:=] *["'"'"'][^"'"'"'$<@{ ]{6,}["'"'"']'
PERSONAL='(^|[ "'"'"'=:(])/home/[a-z]|@gmail|@gmx|@web\.de|@outlook|@icloud'
FILES='\.(jks|keystore|apk|aab|pem|p12)$|(^|/)local\.properties$|\.data/|\.env$|CLAUDE\.local|settings\.local\.json$'
MAIL='@users\.noreply\.github\.com$|^noreply@github\.com$'

found=0
report() { # <where> <what>, lines on stdin; called as "report … < <(command)", never behind a pipe: it sets "found"
    local hits
    hits=$(if [[ -s $ALLOW ]]; then grep -vxEf <(grep -v '^#' "$ALLOW" | grep .) || true; else cat; fi)
    [[ -z $hits ]] && return
    found=1
    echo "== $1: $2"
    echo "$hits" | cut -c1-240
}

if (( $# )); then commits=$(git rev-list --reverse "$@") || exit 2
else commits=$(git rev-list --reverse HEAD --not --remotes=origin) || exit 2; fi
[[ -z $commits ]] && { echo "check-push: nothing new to look at"; exit 0; }

for commit in $commits; do
    short=$(git log -1 --format='%h %s' "$commit" | cut -c1-70)
    report "$short" "an e-mail address that is not GitHub's noreply one" < <(git log -1 --format='%ae%n%ce' "$commit" | sort -u | grep -vE "$MAIL")
    # Names as they are (-z): git would put one with an umlaut in quotes, and its ending would not be seen. For a
    # merge, the files it brings itself that neither side had (-c).
    report "$short" "a file that does not belong in the repository" < <(git diff-tree -c --no-commit-id --name-only --diff-filter=AM -r --root -z "$commit" | tr '\000' '\n' | grep -iE "$FILES")
    # Added lines only, each with the file it is in.
    # The name of a file stands between "diff" and the first "@@" only: an added line that itself begins with
    # "++ " is a line like any other. A merge marks a line once for each side; new are those that neither had.
    added=$(git show --format= --unified=0 --no-color --text "$commit" | tr -d '\000' | awk '
        /^diff / { head = 1; next }
        head && /^\+\+\+ / { file = substr($0, 7); next }
        /^@@/ { head = 0; sides = index($0, " ") - 2; next }
        head { next }
        substr($0, 1, sides) ~ /^\++$/ { print file ": " substr($0, sides + 1) }')
    report "$short" "an address of a private network" < <(grep -E "$PRIVATE_NET" <<<"$added" | grep -v '^docs/security\.md: ')
    report "$short" "what looks like a password, a token or a key" < <(grep -iE "$SECRET" <<<"$added")
    report "$short" "what looks like a secret in quotes" < <(grep -iE "$QUOTED" <<<"$added")
    report "$short" "a path or an e-mail address of somebody" < <(grep -E "$PERSONAL" <<<"$added")
    report "$short" "the commit message" < <(git log -1 --format='%B' "$commit" | grep -E "$PRIVATE_NET|$PERSONAL")
done

count=$(wc -w <<<"$commits")
if (( found )); then
    echo
    echo "check-push: found the above in $count commit(s). Remove it from the history that is to be pushed, or, if a"
    echo "line is fine as it is, add it to $ALLOW. Nothing was pushed."
    exit 1
fi
echo "check-push: $count commit(s) looked at, nothing found"
