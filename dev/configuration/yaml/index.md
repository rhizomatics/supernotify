# YAML

Source: https://supernotify.rhizomatics.org.uk/latest/configuration/yaml/

By default, advanced configuration - `delivery`, `scenarios`, `scenario_control`, `cameras`, `action_groups` and `snooze` - lives in `configuration.yaml`, under a top-level `supernotify` section, or split out, see below. Everything else (template/media paths, archive, duplicate detection, housekeeping, the action name, [recipients](https://supernotify.rhizomatics.org.uk/latest/configuration/people/#adding-or-changing-a-recipient) and [transports](https://supernotify.rhizomatics.org.uk/latest/transports/#customizing-transports)) is managed entirely from the Integrations web page - see [Quick Start](https://supernotify.rhizomatics.org.uk/latest/quick_start/index.md).

Those settings are ignored if they're in the `supernotify` YAML section, and a single repair lists the ones found, so they can be set in the integration's options instead and removed from the YAML.

## Naming the Integration

By default every automation calls the action `notify.supernotify` for Notify compatibility or `supernotify.notify` for friendlier UI. If you need a different name (for example to match existing automations), set it from the Integrations page: **Settings → Devices & Services → Supernotify → Configure**, or during initial setup. This is the only place the name is set - it is not a YAML key.

## Splitting Out YAML

Many people move chunks of config out of `configuration.yaml` to make it more manageable, since the main file can get huge.

In this example, all the notify configuration lives in a separate file in the same directory called `supernotify.yaml`. Alternatively, create a sub-directory to keep it neater.

configuration.yaml

```yaml
supernotify: !include supernotify.yaml
```

## Migrating from an older `notify:` platform block

Older versions configured everything - including delivery/transports/scenarios/etc - under a legacy `notify:` platform block:

```yaml
notify:
  - name: Supernotify
    platform: supernotify
    delivery:
      ...
```

That form is no longer read. If Home Assistant still finds one, a repair appears in **Settings → System → Repairs** offering to migrate it automatically: it writes a `supernotify.yaml` file with your `delivery`, `scenarios`, `cameras`, `action_groups` and `snooze` settings, imports your recipients and transports into the integration, and adds the `supernotify: !include supernotify.yaml` line above to `configuration.yaml` for you, reloading immediately (no restart needed). A `name:` in the old block is preserved as the Integration's configured name automatically, independent of whether you run this repair.

You can just as easily do this move by hand instead of using the repair - either way works. Either way, the old `notify:` block itself is left in place and simply ignored; delete it yourself once you're happy the new configuration works. The repair keeps reappearing (and the old block stays harmless either way) until you do - once it's gone, the repair clears itself automatically on the next restart.
