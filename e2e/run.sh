#!/usr/bin/env bash
# End-to-end check: installs Supernotify in the official Home Assistant image, with pretend phones, and uses it as a
# household would. Needs Docker and uv, and ports 8123 and 9999 free.
# Checks this checkout, or with VERSION set, that release from GitHub.
# OUT: folder for logs. HA_VERSION: Home Assistant image tag.
set -euo pipefail
cd "$(dirname "$0")"
export VERSION="${VERSION:-}" OUT="${OUT:-$PWD/out}" CONFIG
IMAGE="ghcr.io/home-assistant/home-assistant:${HA_VERSION:-stable}"
work=$(mktemp -d)
CONFIG="$work/ha"
cleanup() {
  docker logs ha > "$OUT/home-assistant.log" 2>&1 || true
  cp -r "$CONFIG/supernotify/archive" "$OUT" || true
  docker rm -f ha > /dev/null 2>&1 || true
  # Home Assistant's own files are root's
  docker run --rm -v "$work:/work" --entrypoint rm "$IMAGE" -rf /work/ha || true
  rm -rf "$work"
}
mkdir -p "$OUT" "$CONFIG/custom_components"
docker pull -q "$IMAGE"
trap cleanup EXIT
if [[ -n "$VERSION" ]]; then
  VERSION="v${VERSION#v}"
  curl -fsSL --retry 3 -o "$work/supernotify.zip" \
    "https://github.com/rhizomatics/supernotify/releases/download/$VERSION/supernotify.zip"
  unzip -q "$work/supernotify.zip" -d "$CONFIG/custom_components/supernotify"
else
  cp -r ../custom_components/supernotify "$CONFIG/custom_components/"
  VERSION=$(sed -n 's/.*"version": "\(.*\)".*/\1/p' ../custom_components/supernotify/manifest.json)
fi
cp house.yaml "$CONFIG/configuration.yaml"
docker run -d --name ha --network host -v "$CONFIG:/config" "$IMAGE" > /dev/null
timeout 400 uv run --no-project --with websockets==15.0.1 check.py
