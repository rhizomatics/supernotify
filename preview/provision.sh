#!/bin/bash
# creates (or recreates) the preview's Incus instance from scratch in a free preview slot, with
# Supernotify's main branch and ha_repl_server installed - see docs/developer/preview.md
set -euo pipefail
name="${PREVIEW_INSTANCE:-supernotify-preview}"
cd "$(dirname "$0")/.."
# the component has to match the ha-repl client this repo locks: the newest, if it locks one for each Python
ha_repl="${HA_REPL_VERSION:-$(sed -n '/^name = "homeassistant-repl"$/{n;s/^version = "\(.*\)"$/\1/p}' uv.lock | sort -V | tail -1)}"

mise run -q preview-slot launch ghcr:home-assistant/home-assistant:stable "$name" \
    --service homeassistant --repo supernotify --replace
where="$(preview/where.sh)"

for _ in $(seq 1 30); do incus exec "$where" -- test -d /config </dev/null && break; sleep 2; done

incus file push preview/homeassistant/configuration.yaml "$where/config/configuration.yaml"
incus exec "$where" -- mkdir -p /opt/supernotify </dev/null
incus exec "$where" -- git clone -q https://github.com/rhizomatics/supernotify.git /opt/supernotify </dev/null
incus exec "$where" -- mkdir -p /config/custom_components </dev/null
incus exec "$where" -- ln -sf /opt/supernotify/custom_components/supernotify /config/custom_components/supernotify </dev/null
incus exec "$where" -- bash -c '[ -f /config/supernotify.yaml ] || echo "{}" > /config/supernotify.yaml' </dev/null
incus exec "$where" -- python3 -c "
import io, os, shutil, urllib.request, zipfile
version = '$ha_repl'
target = '/config/custom_components/ha_repl_server'
url = f'https://github.com/rhizomatics/homeassistant-repl/releases/download/v{version}/ha_repl_server.zip'
archive = zipfile.ZipFile(io.BytesIO(urllib.request.urlopen(url).read()))
shutil.rmtree(target, ignore_errors=True)
archive.extractall(target)
open(os.path.join(target, '.version'), 'w').write(version)
print('Installed ha_repl_server', version)
" </dev/null
incus restart "$where"
