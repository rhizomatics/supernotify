---
tags:
  - developer
  - preview
  - ha-repl
description: A Home Assistant running the checkout's Supernotify, for UI testing and previews
icon: material/flask-outline
---
# Preview Environment

A Home Assistant running this checkout's Supernotify, for trying out the UI, previewing changes, and
checking behaviour on a real instance, by hand or by an AI agent using [ha-repl](ha_repl.md).

It's a single [Incus](https://linuxcontainers.org/incus/) **OCI** instance, `supernotify-preview`, in a
[preview slot](https://hq.rhizomatics.org.uk/capabilities/incus/usage/#previews),
running the official `ghcr.io/home-assistant/home-assistant` image directly - no `docker compose`, no
nested container, no local Docker/OrbStack needed. This checkout's `custom_components/supernotify` is
git-cloned into the instance and symlinked into Home Assistant's `/config/custom_components`;
`ha_repl_server` is installed the same way, as a one-shot step.

## Starting

```bash
mise run preview-start          # creates and seeds the preview, or starts the one there is
mise run preview-start --open   # the same, then open Home Assistant in the browser once it's seeded
```

`mise run preview-open` opens it at any time, and `preview-branch` takes `--open` too.

Seeding (`preview/seed.py`, run again on every `preview-start` - it does nothing once already seeded)
sets the preview up as the [preview house](#the-preview-house). Log in at the address it prints as `alice`, the admin,
or `bob`, both with the password `preview`.

Supernotify is a symlink into this checkout's own clone inside the instance, so a restart of the instance
(`incus restart`, not the whole container) picks up code changes once pushed.

Which server it runs on, and its address, depend on which preview slot was free. `mise run preview-slot url
supernotify-preview` prints the address again.

A preview takes one of a few slots, and 2 GiB of memory, so delete it when you've finished: `mise run preview-stop`.
It's marked to expire after a week.

| Environment variable | Default                 | Picks                                                                             |
|----------------------|-------------------------|-----------------------------------------------------------------------------------|
| `HA_REPL_VERSION`    | the newest in `uv.lock`  | The `ha_repl_server` release, used only by `preview/provision.sh`                 |
| `PREVIEW_INSTANCE`   | `supernotify-preview`   | The Incus instance name, for running more than one preview                        |

## The Preview House

Seeding runs `preview/seed.py`, which sets the preview up as `preview_house`, from
`tests/components/supernotify/integration/houses.py`. The integration tests use the same house, in
`test_preview_house.py`, so what's seen in the preview is what's tested.

It has only what Home Assistant can really have, with no fakes:

- the `demo` integration's cameras, media players, `notify.notifier` entity, sirens and switches
- two floors and five areas, three of them the `demo` integration's own
- `alice` and `bob`, each with a Person, and no mobile apps, e-mail addresses or phone numbers
- two PIRs, `binary_sensor.hall_pir` and `binary_sensor.garden_pir`, as template helpers
- Supernotify with no YAML, so only its own discovered deliveries

Mobile push, Alexa and the other transports needing real devices or accounts aren't there. Add them by
hand for a session, or as recipients in the UI, but anything that needs to be in every preview has to be
in `preview_house` and its tests too.

The top-level `supernotify:` YAML is empty to start with (`/config/supernotify.yaml` inside the instance).

## Starting Again

```bash
mise run preview-clean      # delete Home Assistant's state (Supernotify and ha_repl_server are kept)
mise run preview-rebuild    # recreate the instance from scratch and seed a fresh preview house
mise run preview-stop       # delete it, freeing its slot
```

## On an Incus Server

The tasks need Incus and its [preview slots](https://hq.rhizomatics.org.uk/capabilities/incus/setup/#4-preview-slots-optional)
set up on this machine, and no repo names a server.

`preview/remote.sh` runs a command in the preview's checkout, `/opt/supernotify`, inside
`supernotify-preview` (`PREVIEW_INSTANCE` names another), on whichever server it's on. The
`preview-branch` task uses it to check out the branch you're on, as last pushed, and restart the preview
with it.

`preview/provision.sh` creates the instance from scratch - the Home Assistant image, this checkout's
clone, the `supernotify` symlink, and `ha_repl_server`. `preview-start` runs it when there's no preview, and
`preview-rebuild` every time:

```bash
preview/provision.sh
```

No podman, no `docker compose`, no local Docker/OrbStack: it's one real service (Home Assistant), so
there's no multi-container ordering to justify compose's extra layer here - what used to be the
`ha-repl-server` compose service (installing a component before Home Assistant starts) is just a one-shot
`incus exec` step in `preview/provision.sh` instead.

`ghcr:` is Incus's built-in OCI remote for `ghcr.io` - `incus remote add <name> <url> --protocol oci
--public` adds one for a registry that doesn't have a built-in remote.

## ha-repl

The preview runs the `ha_repl_server` component, so the live and exec modes of [ha-repl](ha_repl.md), and
an agent using them, reach the running preview, with the Supernotify plugin's variables. Seeding leaves a
long-lived token for `alice` in `/opt/supernotify/preview/homeassistant/.preview_token` inside the
instance. Name the preview as a server in `~/.config/ha-repl/config.toml` with it:

```toml
[servers.supernotify-preview]
url = "http://<the address preview-start prints>"
token_command = "incus file pull <remote>:supernotify-preview/opt/supernotify/preview/homeassistant/.preview_token -"
```

```bash
uv run ha-repl --server supernotify-preview --json exec - <<'PY'
sorted(deliveries)
PY
```

`mise run preview-slot where supernotify-preview` prints the `<remote>:supernotify-preview` part. Both can change when the
preview is recreated.
