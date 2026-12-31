#!/bin/zsh
# Copy the shared dashboard files, and nothing else, into the public demo.
#   scripts/sync_demo.sh          copy
#   scripts/sync_demo.sh --check  only report differences
set -eu
root="${0:A:h:h}"
demo="${CAREERPILOT_DEMO:-$root/../careerpilot-demo}"
shared=(src/components/dashboard src/lib/contracts.ts)

[[ -f "$demo/src/lib/mock-provider.ts" ]] || { echo "No demo project at $demo"; exit 1; }

# Shared files may use each other and public packages, never private code or the network.
if grep -rnE 'components/private|real-provider|(^|[^A-Za-z])fetch\(|/api/|process\.env|https?://' "$root/frontend/src/components/dashboard" "$root/frontend/src/lib/contracts.ts"; then
  echo "The lines above must not be in shared files. Nothing was copied."
  exit 1
fi

if [[ "${1:-}" == "--check" ]]; then
  for item in $shared; do diff -rq "$root/frontend/$item" "$demo/$item"; done
  echo "The demo matches."
  exit 0
fi
for item in $shared; do
  mkdir -p "$demo/${item:h}"
  if [[ -d "$root/frontend/$item" ]]; then
    rsync -a --delete "$root/frontend/$item/" "$demo/$item/"
  else
    cp "$root/frontend/$item" "$demo/$item"
  fi
done
echo "Copied. Now build the demo and run scripts/check_demo.py."
