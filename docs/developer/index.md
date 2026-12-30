---
description: How Supernotify works inside, its design, diagrams, schemas and classes, and tools for developing it
---

# Developer Documentation

{{ child_pills }}

The configuration and *Action* `data` schemas are generated from the Home Assistant `voluptuous` ones, as
[pages](reference/schemas/index.md) and as plain JSON Schema documents, for example
[Full_Configuration.schema.json](./schemas/json/Full_Configuration.schema.json). The [Transports](../reference/transports.md)
table lists each transport's options, from the current code. [Reference](reference/index.md) has quality audits, and
example renders of the default HTML email template at each priority.

## Developer Shell

The [ha-repl](https://homeassistant-repl.rhizomatics.org.uk) developer shell has a custom plugins for the common Supernotify classes, like the registries, scenarios, people etc. You will need to call `ha-repl trust` in the directory to use it first, since the plugin code runs at startup. See [Developer Shell](ha_repl.md) for what it offers and how to use it.

![scenarios access](../assets/images/ha-repl_scenarios.png)

## Preview Environment

A Docker Home Assistant running the checkout's Supernotify, seeded as the same house the integration tests use, with `ha_repl_server` for agent access. See [Preview Environment](preview.md).

## More Developer Help

See also transport and options tables in the [Reference](../reference/index.md) section.

Find out more at the [Supernotify GitHub repo](https://github.com/rhizomatics/supernotify)
