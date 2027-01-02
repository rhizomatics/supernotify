# Mobile Push Transport Adaptor

Source: https://supernotify.rhizomatics.org.uk/latest/transports/mobile_push/

| Transport ID  | Source                                                                                                                           | Requirements                                                                                              | Optional |
| ------------- | -------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------- | -------- |
| `mobile_push` | [`mobile_push.py`](https://github.com/rhizomatics/supernotify/blob/main/custom_components/supernotify/transports/mobile_push.py) | [Companion App Notifications](https://companion.home-assistant.io/docs/notifications/notifications-basic) | -        |

Send a push message to the Companion App on iPhone, iPad, Mac and Android, with camera images, mobile actions, and Supernotify's priority translated into what each platform uses for it.

Although Supernotify will automatically set most useful mobile push options, its also possible to directly set them, as in this example:

```yaml
  - action: supernotify.notify
    data:
      message: Movement at garden gate
      priority: high
      media:
        camera_entity_id: camera.porch
        camera_ptz_preset: garden_gate
      action_groups:
        - security_actions
      delivery:
        mobile_push:
          data:
            tag: "backyard-motion-detected"
            presentation_options:
              - alert
              - badge
            push:
              sound:
                name: "US-EN-Alexa-Motion-Detected-Generic.wav"
                volume: 1.0
```

The `push` block is for Apple devices only, and Supernotify adds to it rather than replacing it - the `sound` above is kept, alongside the `interruption-level` that Supernotify sets from the priority.

Each phone gets only its own platform's data: `push`, `subtitle` and `url` go to Apple devices, and `ttl`, `priority`, `channel` and `clickAction` go to Android. The platform comes from the `os_name` the Companion App registers, or from the manufacturer if no `os_name` is registered. A device Home Assistant doesn't know gets both.

## Data Keys

Set these in `extra_data:`, or in a delivery's `data:`. Supernotify removes them and turns them into what the Companion App expects.

| Key                               | Platform | Usage                                                                                                                                                  |
| --------------------------------- | -------- | ------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `mobile_push_critical_level`      | Apple    | `interruption-level` to use instead of the one from the priority: `passive`, `active`, `time-sensitive` or `critical`                                  |
| `mobile_push_subtitle`            | Apple    | Line shown between the title and the message                                                                                                           |
| `mobile_push_critical_ttl`        | Android  | FCM `ttl`, how long it may wait to be delivered. `0` for a `critical` notification if not set                                                          |
| `mobile_push_critical_priority`   | Android  | FCM `priority`, `high` or `normal`. `high` for a `critical` or `high` notification if not set                                                          |
| `mobile_push_channel_override`    | Android  | Notification `channel`, which sets its sound and vibration                                                                                             |
| `mobile_push_alarm_stream`        | Android  | Use the `alarm_stream` channel, which sounds through Do Not Disturb and silent mode                                                                    |
| `mobile_push_alarm_stream_max`    | Android  | As `mobile_push_alarm_stream`, and TTS at full alarm volume                                                                                            |
| `mobile_push_tts_text`            | Android  | Text the phone speaks, see [below](#android-commands-and-spoken-text)                                                                                  |
| `mobile_push_tts_delay`           | Android  | Seconds to wait after the notification before speaking, default `5`                                                                                    |
| `mobile_push_tts_locale`          | Android  | Language for the spoken text, for example `en-GB`                                                                                                      |
| `mobile_push_tts_engine`          | Android  | TTS engine package, for example `com.google.android.tts`                                                                                               |
| `mobile_push_command_dnd`         | Android  | Change Do Not Disturb before the notification                                                                                                          |
| `mobile_push_command_ringer_mode` | Android  | Change the ringer mode before the notification                                                                                                         |
| `mobile_push_command_screen_on`   | Android  | Turn the screen on before the notification                                                                                                             |
| `mobile_push_group`               | Both     | Stack notifications together, see [Notification Grouping](#notification-grouping)                                                                      |
| `mobile_push_notification_tag`    | Both     | `tag`, so a later notification with the same tag replaces this one                                                                                     |
| `mobile_push_clear_notification`  | Both     | Clear the notification with this `mobile_push_notification_tag` from the phone. This is sent *instead of* the notification, so its message isn't shown |

Any other key in `data` is passed to the Companion App as it is.

## Critical on Android

A `critical` notification goes to Android phones the way the [companion app documents critical notifications](https://companion.home-assistant.io/docs/notifications/critical-notifications): `ttl: 0` and `priority: high`, so a phone saving battery gets it straight away, and the `alarm_stream` channel, so it sounds even with Do Not Disturb on or the phone on silent - the Android counterpart of iOS's `interruption-level: critical`.

A `high` notification is also sent with `priority: high`, so that a phone saving battery gets it straight away, but with nothing else changed. It makes a sound only as the phone is set to. To leave it to wait, set `mobile_push_critical_priority: normal` in the data of that notification, not on the delivery, where it would hold back `critical` ones too.

The companion app's own `channel` and `ttl`, when set in the data, are kept as they are, so a critical notification can still use a channel of its own (`mobile_push_critical_priority: normal` changes the `high` priority):

```yaml
  - action: supernotify.notify
    data:
      message: Smoke in the kitchen
      priority: critical
      delivery:
        mobile_push:
          data:
            channel: smoke_alarm
```

Tip

Some phones (Samsung One UI for one) also need the Home Assistant app allowed as an exception to Do Not Disturb, in the phone's own settings.

## Android Commands and Spoken Text

The companion app takes [notification commands](https://companion.home-assistant.io/docs/notifications/notification-commands) and TTS as the `message` of a call of their own, so Supernotify sends them that way, to Android phones only: `mobile_push_command_dnd` (`alarms_only`, `priority_only`, `total_silence`, `off`), `mobile_push_command_ringer_mode` (`normal`, `silent`, `vibrate`) and `mobile_push_command_screen_on` each go just before the notification, and `mobile_push_tts_text` 5 seconds after it, so the notification's own sound isn't cut off (`mobile_push_tts_delay` changes that, `0` for straight away) - for a `critical` notification on the alarm stream at full volume (`alarm_stream_max`, the app puts the volume back afterwards), since a watch's alarm volume can be too low to hear:

```yaml
  - action: supernotify.notify
    data:
      message: Water leak under the sink
      priority: critical
      extra_data:
        mobile_push_command_screen_on: true
        mobile_push_tts_text: Water leak under the sink
```

Note

`command_dnd` needs a permission the companion app asks for the first time it's used.

## Notification Grouping

Set `mobile_push_group` in `extra_data:` to visually stack notifications together on the device (iOS thread-id / Android notification group):

```yaml
  - action: supernotify.notify
    data:
      message: Someone is at the front door
      extra_data:
        mobile_push_group: security
```

If left unset, a notification with `media.camera_entity_id` is grouped under that camera's entity id automatically; otherwise it's left ungrouped, so it appears on its own rather than being stacked with unrelated notifications. Critical-priority notifications are never grouped - iOS doesn't support it for them.

Note

Don't confuse this with [Action Groups](https://supernotify.rhizomatics.org.uk/latest/usage/mobile_actions/#action-groups) - `action_groups:` is Supernotify's own unrelated concept for reusable sets of actionable-notification buttons. The name clash is with the Companion App's own `group` attribute, not with Supernotify's action groups.

## Tap URL and Live View

A [notification level action](https://supernotify.rhizomatics.org.uk/latest/usage/mobile_actions/#notification-level-actions) sets what opens when the notification is tapped, for both platforms - it becomes `url` on iOS and `clickAction` on Android. A path such as `/lovelace/cameras` opens in the Companion App, a full URL in the browser.

Without one, a notification with a `camera_entity_id` opens that camera's more-info dialog (`/?more-info-entity-id=camera.xxx`) when tapped, and any other notification just opens the Companion App at its default dashboard. A `url` or `clickAction` given in the `data` is always used as it is.

With a `camera_entity_id`, Supernotify gets the image itself - from the `snapshot_url` if there is one, otherwise from the camera - and attaches it, so the phone doesn't need to reach the camera. Only when no image can be got is the phone given the camera's `entity_id` to fetch from instead (or an [alternative camera](https://supernotify.rhizomatics.org.uk/latest/configuration/multimedia/#cameras) that's available), which an iPhone shows as the live stream when the notification is expanded. A notification with only a `snapshot_url` passes that URL to the phone as its image.

```yaml
  - action: supernotify.notify
    data:
      message: Car on the driveway
      media:
        snapshot_url: https://frigate.local/api/events/1696512345.123-abc/snapshot.jpg
        camera_entity_id: camera.driveway
      actions:
        - level: notification
          uri: /lovelace/cameras
```

## Default Delivery

To stop the default delivery described [above](#discovery) being generated, switch the transport off:

```yaml
transports:
  mobile_push:
    enabled: false
```

### Auto generating targets

By default, where no explicit target is given, mobile push will send to all known devices of all known recipients ( usually the list of [Person](https://www.home-assistant.io/integrations/person/) integration entries in Home Assistant, and mobile apps found in Home Assistant that have their `user_id` and a notify action available), and filter those recipients by occupancy status if wanted in the Delivery configuration.

Mobile Push can also find devices itself, whoever they belong to. With device discovery switched on, the `mobile_app` devices found at start-up become the delivery's own target. How that combines with the recipients' devices follows the delivery's [`target_usage`](https://supernotify.rhizomatics.org.uk/latest/configuration/deliveries/#controlling-targets) - `fixed` sends only to the discovered devices.

Configuration snippet

```yaml
transports:
  mobile_push:
    delivery_defaults:
      options:
        device_discovery: true
```

By default this will look for all `mobile_app` devices, and can be narrowed down by using the `device_model_select`,`device_manufacturer_select`, `device_area_select`, `device_label_select` and `device_os_select` patterns.

Configuration snippet

```yaml
transports:
  mobile_push:
    delivery_defaults:
      options:
        device_discovery: true
        device_label_select:
          include:
            - parents
          exclude:
            - kids
        device_manufacturer_select:
          exclude:
            - Apple
            - Amazon
        device_model_select: .*Pixel.*
        device_os_select:
          exclude:
            - MacOS
            - iOS
```

You can also use the device `select` options if not using auto-discovery - this will then limit that delivery to matching devices when they have been auto-discovered at start-up for all deliveries, or have been manually defined for recipients.

### Explicit Targets

To pin a delivery to one specific device, give its `mobile_app_id` - either as a bare value, the same form used for a device under `recipients` (see [People](https://supernotify.rhizomatics.org.uk/latest/configuration/people/index.md)), or as the Companion App's `notify.mobile_app_<device>` action name:

Fixed target on a delivery

```yaml
delivery:
  alert_phone:
    transport: mobile_push
    target_usage: fixed
    target:
      - mobile_app_my_phone
```

A `notify.mobile_app_<device>` target, here or on a notification, is picked up by mobile_push in preference to the generic [Notify Entity](https://supernotify.rhizomatics.org.uk/latest/transports/notify_entity/index.md) transport, and is only sent once if the same device is also reached through a recipient. `target_usage: fixed` is needed if you don't want the recipient-based targets as well - without it, the configured `target:` is *added to* the recipient-resolved targets rather than replacing them (see [Controlling Targets](https://supernotify.rhizomatics.org.uk/latest/configuration/deliveries/#controlling-targets) and [Targets](https://supernotify.rhizomatics.org.uk/latest/usage/targets/#target-categories)).

## Discovery

**Default delivery.** If at least one Companion App device is registered (a `mobile_app` config entry exists) and no `mobile_push` delivery is configured, a `mobile_push` delivery is generated automatically and fires on every notification, with targets resolved per-recipient from the HA Companion App at delivery time.

## Confirming Receipt

With [`tracking: confirm_receipt`](https://supernotify.rhizomatics.org.uk/latest/configuration/deliveries/#tracking) on the delivery, or on the notification, Supernotify asks each Android phone to confirm the notification arrived, and falls back to the delivery's `fallback:` list when it doesn't in time.

- Android only: the Companion App on Android fires `mobile_app_notification_received` for a notification sent with `confirmation: true`, the iPhone app doesn't, so iPhones aren't asked, and nothing is waited for from them.
- The phone has to reach Home Assistant to confirm, so a phone that got the notification but can't reach Home Assistant counts as not having received it.
- Receipts are matched by the notification's `tag` and the phone. The tag is the one given with `mobile_push_notification_tag`, or `supernotify_<notification id>_<delivery>` when there's none, so two deliveries to the same phone don't replace each other. A tag given by the caller still replaces an earlier notification with the same tag on the phone, as before, and if two notifications with that tag are both still waiting, one receipt confirms both.
- If the delivery's `data_keys_select` option leaves out `confirmation` or `tag`, the phone isn't asked, and nothing is waited for.
- `inactive` in `devices` matches a device whose in-use sensor is `off`, the same sensor as in [Devices Not in Use](#devices-not-in-use), so by default a device nobody is using isn't waited for. Reached through a recipient, such a device only gets the notification with `include_idle_devices` or a `critical` priority anyway.
- Commands, TTS and `mobile_push_clear_notification` calls aren't asked to confirm.
- A notification's own `tracking` field only changes the `mobile_push` deliveries it already uses, it doesn't add one.

## Devices Not in Use

A recipient's mobile devices that nobody is using are left out, so a sleeping Mac doesn't show a pile of stale alerts when it wakes, and a watch on the bedside table doesn't buzz. Supernotify finds each device's in-use sensor from the Companion App itself, no configuration needed:

| Device  | Sensor                          | Off when                                      |
| ------- | ------------------------------- | --------------------------------------------- |
| macOS   | `binary_sensor.<mac>_active`    | asleep, screensaver on, display off or locked |
| Wear OS | `binary_sensor.<watch>_on_body` | the watch isn't being worn                    |

- A device is left out only when its sensor is `off`. With no sensor, or one that's `unknown` or `unavailable`, it's notified as before
- `critical` notifications go to every device
- If every one of a person's devices would be left out, none is, so the notification still gets through
- A device given directly as a target of the notification, rather than through a recipient, is always notified
- Devices left out are listed in the notification's debug trace, as `idle_mobile_devices`

Android's `is_interactive` sensor isn't used, since it's only whether the screen is on, so it's off for a phone in a pocket. Where that does mean nobody is using it, such as for a tablet, choose it as the **In-use sensor** on the [device under the recipient](https://supernotify.rhizomatics.org.uk/latest/configuration/people/#devices). Any other binary sensor of the device can be chosen too. To use one that's somewhere else, make a template binary sensor helper from it, and set the helper's device to this one.

The Companion App's own sensors on an iPhone or iPad, *Focus* and *Kiosk Mode*, aren't offered, since they don't say whether anyone is using it. The dropdown only appears there once the device has a sensor of another kind, such as a template helper.

Sensors that are added or enabled later are found within a few seconds.

In YAML, it's `in_use_entity`, which can be any `binary_sensor`:

```yaml
recipients:
  - person: person.bob
    mobile_devices:
      - mobile_app_id: mobile_app_bobs_tablet
        in_use_entity: binary_sensor.bobs_tablet_is_interactive
      - mobile_app_id: mobile_app_bobs_mac
        send_when_idle: true
```

`send_when_idle` notifies a device whether in use or not, and can also be set on the device under the recipient as *Notify even when not in use*. For a single notification, set `include_idle_devices: true`:

```yaml
  - action: supernotify.notify
    data:
        message: Something happened
        include_idle_devices: true
```

## References

### Home Assistant Core

- [Mobile App Integration](https://www.home-assistant.io/integrations/mobile_app/)
- [Companion App Notifications](https://companion.home-assistant.io/docs/notifications/notifications-basic)
- [Open Issues](https://github.com/home-assistant/core/issues?q=is%3Aissue%20label%3A%22integration%3A%20mobile_app%22%20state%3Aopen)
