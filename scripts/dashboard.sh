#!/bin/zsh
# Start the private dashboard at http://127.0.0.1:3000. Press Ctrl+C to stop.
set -eu
export PATH="/opt/homebrew/bin:/usr/bin:/bin" NEXT_TELEMETRY_DISABLED=1
root="${0:A:h:h}"

for port in 8000 3000; do
  if /usr/sbin/lsof -nPiTCP:$port -sTCP:LISTEN >/dev/null; then
    echo "Port $port is already in use. Is the dashboard already running?"
    exit 1
  fi
done

cd "$root/frontend"
[[ -d node_modules ]] || npm ci
# Rebuild only when something changed since the last build.
if [[ ! -f .next/BUILD_ID || -n "$(find src package-lock.json next.config.ts -newer .next/BUILD_ID | head -1)" ]]; then
  npm run build
fi

pids=()
stop() { trap - EXIT INT TERM; kill $pids 2>/dev/null; wait; exit 0 }
trap stop EXIT INT TERM
(cd "$root/backend" && exec uv run uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-access-log) &
pids+=($!)
(exec npm start) &
pids+=($!)
echo "Dashboard: http://127.0.0.1:3000"
wait
