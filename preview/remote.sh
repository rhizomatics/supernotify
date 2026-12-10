#!/bin/bash
# runs a command, such as git pull, in the preview's checkout inside supernotify-preview
# ($PREVIEW_INSTANCE, default supernotify-preview), on the incus client's default remote - see
# docs/developer/preview.md
set -euo pipefail
exec incus exec "${PREVIEW_INSTANCE:-supernotify-preview}" -- \
    bash -c 'cd /opt/supernotify && "$@"' bash "$@" </dev/null
