#!/bin/bash
# runs a command, such as git pull, in the preview's checkout inside its instance, on whichever
# server it's on - see docs/developer/preview.md
set -euo pipefail
where="$("$(dirname "$0")/where.sh")"
exec incus exec "$where" -- bash -c 'cd /opt/supernotify && "$@"' bash "$@" </dev/null
