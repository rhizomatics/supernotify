#!/bin/bash
# waits for the preview's Home Assistant to finish onboarding (seeding), then opens it in the browser
set -euo pipefail
preview/remote.sh bash -c '
    for _ in $(seq 1 60); do
        curl -fsS "http://localhost:8123/api/onboarding" 2>/dev/null | grep -q "\"done\":true" && exit 0
        sleep 2
    done
    echo "Home Assistant did not finish onboarding in time: mise run preview-start should seed it" >&2
    exit 1
'
url="http://${PREVIEW_HOST:-devenv1.lab.barrsofcloak.org}:${HA_PORT:-9123}"
echo "$url"
open "$url"
