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
