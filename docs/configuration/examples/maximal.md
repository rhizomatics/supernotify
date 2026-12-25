---
tags:
  - config
  - examples
  - yaml
description: An example YAML configuration for Supernotify using as many features as possible
---
# Maximal Configuration

More extensive example configuration, as used for testing Supernotify

!!! note
    The `recipients` and `transports` here are only for testing. Both are now set up in the integration, not YAML - see
    [Adding or Changing a Recipient](../people.md#adding-or-changing-a-recipient) and
    [Customizing Transports](../../transports/index.md#customizing-transports). Any found in YAML are imported into the
    integration, with a repair asking for them to be removed from the YAML.

```yaml
--8<-- "examples/maximal.yaml"
```
