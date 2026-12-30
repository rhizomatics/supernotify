#!/bin/bash
# waits for the preview's Home Assistant to be seeded, then opens it in the browser, or prints its address if it can't
set -euo pipefail
preview/remote.sh python3 preview/seed.py --url http://localhost:8123 # waits until it's up and seeded
url="$(mise run -q preview-slot url "${PREVIEW_INSTANCE:-supernotify-preview}")"
echo "$url"
if command -v open >/dev/null; then open "$url"; elif command -v xdg-open >/dev/null; then xdg-open "$url"; fi
