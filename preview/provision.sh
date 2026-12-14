#!/bin/bash
# creates (or recreates) the preview's Incus instance from scratch, with this checkout's Supernotify
# and ha_repl_server installed - see docs/developer/preview.md
set -euo pipefail
name="${PREVIEW_INSTANCE:-supernotify-preview}"
cd "$(dirname "$0")/.."

incus delete "$name" --force 2>/dev/null || true
incus launch ghcr:home-assistant/home-assistant:stable "$name" -c boot.autostart=true </dev/null
# Without a nic device the instance gets no network at all, which leaves its own loopback down
# too, so the proxy device below can't reach 127.0.0.1:8123 inside it.
incus config device add "$name" eth0 nic network=incusbr0
incus config device add "$name" ha9123 proxy "listen=tcp:0.0.0.0:${HA_PORT:-9123}" connect=tcp:127.0.0.1:8123
# an OCI instance only configures its network when it starts, so a nic added while running stays down
incus restart "$name"

for _ in $(seq 1 30); do incus exec "$name" -- test -d /config && break; sleep 2; done

incus file push preview/homeassistant/configuration.yaml "$name/config/configuration.yaml"
incus exec "$name" -- mkdir -p /opt/supernotify
incus exec "$name" -- git clone -q https://github.com/rhizomatics/supernotify.git /opt/supernotify
incus exec "$name" -- mkdir -p /config/custom_components
incus exec "$name" -- ln -sf /opt/supernotify/custom_components/supernotify /config/custom_components/supernotify
incus exec "$name" -- bash -c '[ -f /config/supernotify.yaml ] || echo "{}" > /config/supernotify.yaml'
incus exec "$name" -- python3 -c "
import io, os, shutil, urllib.request, zipfile
version = '${HA_REPL_VERSION:-0.14.1}'
target = '/config/custom_components/ha_repl_server'
url = f'https://github.com/rhizomatics/homeassistant-repl/releases/download/v{version}/ha_repl_server.zip'
archive = zipfile.ZipFile(io.BytesIO(urllib.request.urlopen(url).read()))
shutil.rmtree(target, ignore_errors=True)
archive.extractall(target)
open(os.path.join(target, '.version'), 'w').write(version)
print('Installed ha_repl_server', version)
"
incus restart "$name"
