<!-- hq:begin -->
<!-- Generated in rhizomatics/hq (lines/homeassistant/agents.md) and copied in by sync-admin: change it there, never here. -->

This repo is a Rhizomatics product on the [Home Assistant line](https://hq.rhizomatics.org.uk/lines/homeassistant/), run
from [Rhizomatics HQ](https://hq.rhizomatics.org.uk/). HQ's policies are the rules here, and this file adds only what is
particular to the repo. Read the policies a task touches before starting it:

- [Development](https://hq.rhizomatics.org.uk/policies/development/): How a change to a product is made and checked:
  recorded decisions first, tests, a running instance, the standard commands.
- [Design](https://hq.rhizomatics.org.uk/policies/design/): RFCs, design principles and roadmaps in each product repo's
  `docs/`, where decisions are written down, and pull requests checked against them.
- [Agent instructions](https://hq.rhizomatics.org.uk/policies/agent_instructions/): One AGENTS.md at each repo's root:
  HQ's block, then only what is particular to the repo. No CLAUDE.md, symlinks or copied agents.
- [Home Assistant Alignment](https://hq.rhizomatics.org.uk/policies/hass-alignment/): Home Assistant components as
  exemplary citizens: Quality Scale, UI configuration, new features within the month.
- See also the [Home Assistant strategy](https://hq.rhizomatics.org.uk/strategies/homeassistant/) for where the line is
  heading, and [every policy](https://hq.rhizomatics.org.uk/policies/).

Standard commands ([Development](https://hq.rhizomatics.org.uk/policies/development/#standard-commands)); below, this
file lists any that differ:

- Install, as CI does: `uv sync --all-extras --dev`
- Run the tests: `uv run pytest`
- Lint and fix: `uv run ruff check --fix`
- Format: `uv run ruff format`
- Type check: `uv run mypy <package>`, `uv run ty check`
- Spell check: `uv run codespell`
- Every pre-commit hook on staged files: `prek run`
- Build the docs without a server: `uv run --group docs properdocs build`
- Check each integration module's coverage, after the tests (Home Assistant components): `mise run coverage-modules`
- Refresh dependencies and tools: `mise run refresh`

<!-- hq:end -->

## Supernotify

A Home Assistant integration for unified, simplified and powerful notifications.

- Integration tests use the House class in `tests/integrations`. Use it wherever an end-to-end flow is needed: target
  selection, building target data, and additional calls such as camera PTZ or image capture.
- Check behaviour in the preview environment: `mise run preview-start` runs Home Assistant and prints its address,
  with `ha_repl_server` installed (`docs/developer/preview.md`). The repo's `.ha-repl` plugin puts `engine`,
  `deliveries`, `scenarios`, `people` and `archive` at the prompt once the user has run `ha-repl trust`
  (`docs/developer/ha_repl.md`).
- Before opening a pull request that changes what users see, configure or rely on, have a fresh subagent review the branch, as
  [Design](https://hq.rhizomatics.org.uk/policies/design/#before-opening-one) says. On trial here and in HQ since 2026-12-31.

### Translations

In Italian, `blueprint`, `transport`, `delivery`, `scenario` and `recipient` stay in English throughout. They're the
config keys users type, and Italian Home Assistant usually leaves domain terms untranslated.
