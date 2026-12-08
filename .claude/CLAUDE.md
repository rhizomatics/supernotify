# CLAUDE.md

## How to Contribute

### 1. Think Before Coding

**Don't assume. Don't hide confusion. Surface tradeoffs.**

Before implementing:
- State your assumptions explicitly. If uncertain, ask.
- If multiple interpretations exist, present them - don't pick silently.
- If a simpler approach exists, say so. Push back when warranted.
- If something is unclear, stop. Name what's confusing. Ask.

### 2. Simplicity First

**Minimum code that solves the problem. Nothing speculative.**

- No features beyond what was asked.
- No abstractions for single-use code.
- No "flexibility" or "configurability" that wasn't requested.
- No error handling for impossible scenarios.
- If you write 200 lines and it could be 50, rewrite it.

Ask yourself: "Would a senior engineer say this is overcomplicated?" If yes, simplify.

### 3. Surgical Changes

**Touch only what you must. Clean up only your own mess.**

When editing existing code:
- Don't "improve" adjacent code, comments, or formatting.
- Don't refactor things that aren't broken.
- Match existing style, even if you'd do it differently.
- If you notice unrelated dead code, mention it - don't delete it.

When your changes create orphans:
- Remove imports/variables/functions that YOUR changes made unused.
- Don't remove pre-existing dead code unless asked.

The test: Every changed line should trace directly to the user's request.

### 4. Goal-Driven Execution

**Define success criteria. Loop until verified.**

Transform tasks into verifiable goals:
- "Add validation" → "Write tests for invalid inputs, then make them pass"
- "Fix the bug" → "Write a test that reproduces it, then make it pass"
- "Refactor X" → "Ensure tests pass before and after"


For code reviews, produce a single list of findings, graded by risk.


## Project Context

The design principles are documented at docs/developer/design/design_principles.md and the future development at docs/developer/roadmap.md. Any outcomes of sessions that change or add to these should be flagged up and these two documents keep being the primary place where the why, how and what of the project are documented.

The project uses Ruff for formatting and linting, uv and mise for dependency management,
mypy for type checking (with experimental use of ty), pytest for unit and integration testing, and codespell for spell checking.

Documentation uses properdocs with the MaterialX theme, and is published using Github Pages with a
custom domain of supernotify.rhizomatics.org.uk.

While this is a custom component from the Home Assistant Marketplace (HACS before Home Assistant 2026.11), it should be built wherever possible to adhere to the [Home Assistant Integration Quality Scale](https://developers.home-assistant.io/docs/core/integration-quality-scale/) at the highest level. This also means all dependencies must be consistent with the set of Home Assistant production dependencies, and test coverage maintained above 90%, with regression tests for bug fixes and new tests for all new features.

Integration tests use the House class in tests/integrations, and should be used where an end to end flow is required, for target selection, target data building, additional calls like camera PTZ or image capture

### Checking against a running Home Assistant

Check how Supernotify really behaves on a running instance rather than guessing from source, with `ha-repl`
(the `ha-repl` skill, from the `homeassistant-repl` plugin in the rhizomatics/agent-plugins marketplace). Use the
preview environment (`mise run preview-start`, Home Assistant at http://localhost:9123 with `ha_repl_server`
installed; see docs/developer/preview.md). The repo's `.ha-repl` plugin puts `engine`, `deliveries`,
`scenarios`, `people` and `archive` at the prompt once the user has run `ha-repl trust`
(docs/developer/ha_repl.md). Use any other instance only when the user asks, and read-only unless told otherwise.

### Translations

#### Italian

blueprint, transport, delivery, scenario and recipient should all stay in English throughout — they are the config keys users type and usual in Italian Home Assistant to leave domain terms untranslated.

### Project Commands

Common commands:
- `uv run pytest` - run tests
- `ruff check --fix` - lint and auto-fix
- `ruff format` - format code
- `uv run mypy custom_components/supernotify` - type check
- `ty check` - type check with ty
- `uv run codespell` - spell check
- `prek run` - check all staged files
- `properdocs build` - build the documentation without starting a server
