#!/bin/bash
# prints where the preview is, as <incus remote>:<instance>, or fails if there isn't one - see
# docs/developer/preview.md
set -euo pipefail
exec mise run -q preview-slot where "${PREVIEW_INSTANCE:-supernotify-preview}"
