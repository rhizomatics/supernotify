# HTML5 Browser Push Transport Adaptor

Source: https://supernotify.rhizomatics.org.uk/latest/transports/html5/

| Transport ID | Source                                                                                                               | Requirements                                                                              | Optional |
| ------------ | -------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------- | -------- |
| `html5`      | [`html5.py`](https://github.com/rhizomatics/supernotify/blob/main/custom_components/supernotify/transports/html5.py) | [HTML5 Push Notifications Integration](https://www.home-assistant.io/integrations/html5/) | -        |

## Motivation

Provides a native SuperNotify transport for browser web push through the Home Assistant [`html5`](https://www.home-assistant.io/integrations/html5/) integration. The transport calls the modern `html5.send_message` entity service rather than the legacy `notify.html5` platform: the legacy platform reads `ttl` and `priority` from keyword arguments the notify bridge never populates, so urgency would silently always be "normal". With the entity service, urgency is mapped natively from the SuperNotify priority.

## Features

- Urgency mapped from priority — critical/high → `high`, medium → `normal`, low/minimum → `low`, overridable with `html5_urgency`.
- Tags and renotify, so a repeated alert replaces the previous one instead of piling up.
- Action buttons (`html5_actions`); clicks fire `html5_notification.clicked` events carrying the action value, ready for actionable-notification automations. Supernotify's own [ad-hoc actions and action groups](https://supernotify.rhizomatics.org.uk/latest/usage/mobile_actions/index.md) aren't turned into browser buttons, only a [notification level action](https://supernotify.rhizomatics.org.uk/latest/usage/mobile_actions/#notification-level-actions)'s `uri`, as the click URL.
- `lang` is set to the Home Assistant language.
- The notification's camera snapshot as its image, unless `html5_attach_image: false` — the URL must be reachable by the browser, so an HTTPS `external_url` (or Home Assistant Cloud) is usually required.
- `silent` and `vibrate` are mutually exclusive in the core schema (`vol.Exclusive`): the transport never sends both, and logs a warning when it has to drop one.

## Configuration

Targets are the `notify.*` entities created by browser registrations (html5 config entry with VAPID keys). Non-matching targets are dropped; a delivery with no valid target is skipped.

A delivery with its own fixed targets, like this one, needs `inclusion: explicit` if it should only be used when asked for, since otherwise its targets select it for every notification.

```yaml
delivery:
  browser_push:
    transport: html5
    target:
      - notify.chrome_laptop
      - notify.firefox_phone
    data:
      html5_tag: supernotify
      html5_renotify: true
    inclusion: explicit
```

## HTML5 Data Keys

- `html5_urgency` — `low` | `normal` | `high` (default mapped from priority)
- `html5_tag` — notifications sharing a tag replace each other. Without one, it's made from the notification's [tracker](https://supernotify.rhizomatics.org.uk/latest/usage/notifying/#updating-the-last-notification), if it has one, so an update replaces the last one silently unless `html5_renotify` is set
- `html5_actions` — list of `{action, title, icon}` buttons
- `html5_attach_image` — camera snapshot as `image` URL (default `true`, `false` to switch it off)
- `html5_icon`, `html5_badge` — icon / badge URLs
- `html5_url` — URL opened on click (sent as `data.url`), defaults to the `uri` of a [notification level action](https://supernotify.rhizomatics.org.uk/latest/usage/mobile_actions/#notification-level-actions)
- `html5_require_interaction` — keep on screen until the user interacts
- `html5_renotify` — alert again when a new notification replaces an existing tag
- `html5_silent` — suppress sound/vibration (exclusive with `html5_vibrate`)
- `html5_vibrate` — vibration pattern in ms, e.g. `[200, 100, 200]`, or a single number
- `html5_ttl` — time-to-live in seconds or an HA duration mapping
- `html5_data` — extra keys merged into the custom `data` field (`html5_url` wins on `url`)

## Discovery

**Delivery (default selection).** If the `html5` integration's config entry exists, at least one browser has registered, and no `html5` delivery is defined, an `html5` delivery is generated automatically. It's selected whenever a notification targets one of the integration's own `notify.*` entities, without naming the delivery, ahead of the generic [`notify_entity`](https://supernotify.rhizomatics.org.uk/latest/transports/notify_entity/index.md) transport.

## Notes

- The `html5.send_message` schema is a strict whitelist: unknown top-level keys fail the whole call, so residual generic data keys are not forwarded (debug log); `html5_data` is the explicit passthrough.
- `title` is required by the schema; without a title, "Notification" in the Home Assistant language is used.
- Expired push subscriptions (410 GONE) are handled by the core, which unregisters the browser and raises: the delivery is then reported as failed.
