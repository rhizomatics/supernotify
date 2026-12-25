---
tags:
  - config
  - examples
description: The smallest way to get Supernotify running - now via the UI, not YAML
---
# Minimal Configuration

The smallest possible setup no longer needs any YAML at all: go to **Settings → Devices &
Services → Add Integration**, search for **Supernotify**, and accept the defaults. Mobile push,
an existing SMTP integration or notify entities, and recipients from Home Assistant persons are
all discovered automatically - see [Quick Start](../../quick_start/index.md).

```yaml
--8<-- "examples/minimal.yaml"
```

[Recipients](../people.md#adding-or-changing-a-recipient) and
[transports](../../transports/index.md#customizing-transports) are set up in the integration too. YAML is still how
extra [Deliveries](../deliveries.md), scenarios, cameras and action groups are configured - see
[YAML](../yaml.md), and the [Maximal Configuration](maximal.md) example.
