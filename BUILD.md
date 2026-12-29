# Building

## Prerequisites

- uv
- python3.14
- prek
- ruff
- ty
- codespell

A `mise.toml` is provided for these, and is where they come from - they aren't Python dependencies
of the project, so CI and the pre-commit hooks use the same versions as `mise install` gives you.

## Updating Dependencies

```bash
mise run refresh
```

## Preview Environment

A Home Assistant running this checkout's Supernotify, for UI testing and previews - see
[Preview Environment](docs/developer/preview.md).

```bash
mise run preview-start
```

`mise run preview-stop` stops it, and `mise run preview-clean` deletes its Home Assistant state.

## End-to-end Check

[e2e/](e2e/) installs Supernotify in the official Home Assistant image, with two pretend phones, and uses it as a household
would, with YAML from the docs: pictures, scenarios, an alert, critical alerts, restarts and the archive.

```bash
e2e/run.sh                  # this checkout
VERSION=2.22.2 e2e/run.sh   # a published release
```

It needs Docker and uv, and ports 8123 and 9999 free. `HA_VERSION` picks the Home Assistant release, by default the latest.

It runs on pull requests that change the code, and by hand for a published release from **Actions → End-to-end check**. It
only reports: a failure doesn't block a merge or a release. When behaviour is changed on purpose, change the check in the
same pull request. What it expects comes from the docs, not from what the code happens to do.

## Editing Releases

GitHub CLI can move a published release back to draft:

`gh release edit v2.11.0-beta2 --draft=true`
`gh release edit v2.11.0-beta2 --draft=false --prerelease`

The second command publishes it again, which fires published and starts the workflow.

## Refreshing Diagram Thumbnails

The `diagram-thumbnails` pre-commit hook refreshes the PNG thumbnail of any diagram HTML being
committed, when the thumbnail is older than the diagram. To regenerate them all, run `node docgen/diagram_thumbnails.mjs`. Both need Google Chrome and the archify skill under `.agents/`.

## Skills

### Archify

```bash
npx -y skills add tt-a1i/archify --skill archify --agent codex --copy --yes
```
