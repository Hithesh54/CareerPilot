#!/bin/zsh
# One scheduled run: look for new roles, then score them and draft packages.
# launchd starts this every 30 minutes. It never submits an application.
set -u
export PATH=/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin
cd "${0:A:h:h}/backend" || exit 1
uv run --frozen python -m app.workers.scan
scanned=$?
# Earlier jobs can still be waiting, so process even when a scan fails.
uv run --frozen python -m app.workers.process
processed=$?
exit $(( scanned || processed ))
