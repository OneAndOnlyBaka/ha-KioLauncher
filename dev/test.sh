#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Runs the checks with every Home Assistant that is set up here: .venv (the latest) and .venv-min (the oldest supported).
# CONTRIBUTING.md says how to set them up.
cd "$(dirname "$0")/.." || exit 1
ulimit -v 4000000
.venv/bin/ruff check . || exit 1
.venv-min/bin/pytest -q -W ignore --tb=short -p no:cacheprovider "$@" > .venv-min/last.txt 2>&1 &
other=$!
.venv/bin/pytest -q -W ignore --tb=short "$@"
code=$?
wait $other || code=1
echo "== oldest supported Home Assistant"
tail -n 25 .venv-min/last.txt
exit $code
