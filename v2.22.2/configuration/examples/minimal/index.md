# Minimal Configuration

Source: https://supernotify.rhizomatics.org.uk/latest/configuration/examples/minimal/

The smallest possible setup no longer needs any YAML at all: go to **Settings → Devices & Services → Add Integration**, search for **Supernotify**, and accept the defaults. Mobile push, an existing SMTP integration or notify entities, and recipients from Home Assistant persons are all discovered automatically - see [Quick Start](https://supernotify.rhizomatics.org.uk/latest/quick_start/index.md).

```yaml
 # There is no longer any minimal YAML since the core configuration
 # can all be set up from the Home Assistant Integrations screen
```

[Recipients](https://supernotify.rhizomatics.org.uk/latest/configuration/people/#adding-or-changing-a-recipient) and [transports](https://supernotify.rhizomatics.org.uk/latest/transports/#customizing-transports) are set up in the integration too. YAML is still how extra [Deliveries](https://supernotify.rhizomatics.org.uk/latest/configuration/deliveries/index.md), scenarios, cameras and action groups are configured - see [YAML](https://supernotify.rhizomatics.org.uk/latest/configuration/yaml/index.md), and the [Maximal Configuration](https://supernotify.rhizomatics.org.uk/latest/configuration/examples/maximal/index.md) example.
