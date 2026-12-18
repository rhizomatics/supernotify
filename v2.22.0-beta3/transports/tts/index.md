# TTS Transport Adaptor

Source: https://supernotify.rhizomatics.org.uk/latest/transports/tts/

| Transport ID | Source                                                                                                           | Requirements                                                       | Optional |
| ------------ | ---------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------ | -------- |
| `tts`        | [`tts.py`](https://github.com/rhizomatics/supernotify/blob/main/custom_components/supernotify/transports/tts.py) | [TTS Integration](https://www.home-assistant.io/integrations/tts/) | -        |

Announce, or speak, a notification using one of Home Assistant's built-in [*Text-to-Speech* integrations](https://www.home-assistant.io/integrations/#text-to-speech). By default, it uses `tts.home_assistant_cloud` from Nabu Casa if present, or else the first `tts` entity found, though any supported tts can be chosen. It also supports the Android Companion App [TTS](https://companion.home-assistant.io/docs/notifications/notifications-basic?_highlight=tts#text-to-speech-notifications)

## Example

Since `tts` never auto-selects (see [Discovery](#discovery) below), name the `tts` delivery explicitly and give it one or more `media_player` targets:

Example Notification

```yaml
- action: supernotify.notify
  data:
    message: "Someone is at the front door"
    delivery:
      tts:
        target:
          - media_player.kitchen_speaker
          - media_player.living_room_speaker
```

The resulting action call from the adaptor looks like:

```yaml
service: tts.speak
target:
  entity_id: tts.home_assistant_cloud
data:
  media_player_entity_id:
    - media_player.kitchen_speaker
    - media_player.living_room_speaker
  message: "Someone is at the front door"
```

A scenario can select `tts` the same way, instead of naming it on every call - see [Scenarios](https://supernotify.rhizomatics.org.uk/latest/configuration/scenarios/index.md).

## Text-to-Speech Integration

This integration automatically sets the action to `tts.speak` and limits the `data` section to the supported values, `cache`, `language` and `options`.

The action can be overridden to an older platform-specific action, like `tts.cloud_say`. These target the `media_player` entities directly, with no `tts` entity.

By default (`standard`) the message is spoken, or the title if there's no message. Set the `message_usage` option to `combine_title` to speak the title then the message, `use_title` to speak only the title, or `message_only` to never fall back to the title.

### Choosing the TTS Provider

Without a `tts_entity_id` option, `tts.home_assistant_cloud` is used if it exists, otherwise the first `tts` entity found. If there are no `tts` entities at all, the delivery is skipped, with a warning in the log.

```yaml
delivery:
  speak_it_out:
    transport: tts
    options:
      tts_entity_id: tts.google_ai_tts
```

### Changing the Action

```yaml
delivery:
  speak_it_out:
    transport: tts
    action: tts.cloud_say
```

The resulting action call looks like:

```yaml
action: tts.cloud_say
target:
  entity_id:
    - media_player.kitchen_speaker
data:
  message: "Someone is at the front door"
```

### Under the Hood

The Home Assistant [TTS Integration](https://www.home-assistant.io/integrations/tts/) calls the `tts_entity_id` to generate an audio file from the text, and then uses the `media_player` virtual integration to play this audio file. The Entity Platform (see [Entity Architecture](https://developers.home-assistant.io/docs/architecture/devices-and-services)) creates jobs per entity for this - not per platform, so there can be a delay between each device making its announcement. It does however try to preserve the order in which the `media_player` entities were listed.

## Android Companion App

If a `mobile_app_XXXX` target is passed to this transport, it will check if its an Android ( or more precisely not an Apple) mobile app, and generate an action call like:

Android TTS

```yaml
action: notify.mobile_app_my_pixel
data:
  message: "TTS"
  data:
    tts_text: "This is the notification message"
```

Set `media_stream` in the notification or delivery `data`, for example `alarm_stream` or `alarm_stream_max`, to choose which Android audio stream is used. It's passed inside the inner `data`, alongside `tts_text`.

The targets can be skipped if device discovery is switched on in the delivery configuration, in which case every notification will be announced on every Android companion app unless overridden. This example uses the `delivery_defaults` at the Transport level, which changes the defaults for all Deliveries. By default, the `tts` adaptor filters out Apple devices, which don't support TTS notifications, using the `device_manufacturer_select` option, and further filtering can be made in the `options` for model, manufacturer, label and area (see [Table of Options](https://supernotify.rhizomatics.org.uk/latest/transports/#table-of-options) for the list of options and the include/exclude syntax).

Configuration Snippet

```yaml
transports:
  tts:
    delivery_defaults:
      options:
        device_discovery: true
```

Media Player and Android targets can be combined in one call - the `tts` transport will work out which calls to make.

## Speakers Only

A person's Android phone is a `tts` target as well as a speaker. Under the default `target_usage` of `no_action` (see [Targets in Delivery Configuration](https://supernotify.rhizomatics.org.uk/latest/usage/targets/#targets-in-delivery-configuration)), a `target` on the notification, such as a person, replaces the speakers set on the delivery, so it's spoken by their phone instead. A notification with no `target` goes to everyone, so it's spoken by the speakers and by every Android phone of the people notified.

To always use the speakers, and nothing else, set the target usage to `fixed`. In the UI, configure the TTS transport in the Supernotify integration, and in *Delivery Defaults - Targets* pick the speakers as *Targets* and *Only these, ignoring the notification's* as *Target usage*. In YAML:

```yaml
delivery:
  living_room_tts:
    transport: tts
    target: media_player.living_room
    target_usage: fixed
```

## Being Pickier

Use the device `select` controls to narrow down the targets ( you can also select by manufacturer, operating system, label, area or a combination):

```yaml
deliveries:
  pixel_push:
    transport: tts
    options:
      device_model_select: .*Pixel.*
```

```yaml
deliveries:
  pixel_push:
    transport: tts
    options:
      device_label_select:
        - parents
        - IoT
```

## Voice specific message

Use `spoken_message` in the notification call to provide a different message for a voice notification than used for other transports like email or mobile push.

## Alternatives

For Amazon Echo devices, text-to-speech is also available via the [Alexa Devices](https://supernotify.rhizomatics.org.uk/latest/transports/alexa_devices/index.md) and [Alexa Media Player](https://supernotify.rhizomatics.org.uk/latest/transports/alexa_media_player/index.md) transport adaptors.

To get canned sounds rather than speech, use the [Chime](https://supernotify.rhizomatics.org.uk/latest/transports/chime/index.md) transport adaptor.

## Discovery

**Delivery (explicit selection).** If the `tts.speak` service is available and at least one `media_player` entity exists in the house, and no `tts` delivery is defined, a `tts` delivery is generated automatically — but since a `media_player` target has no automatic mapping to a recipient, it only fires when selected explicitly (`data: {delivery: [tts]}` or a scenario), not by default.

## References

### Home Assistant

- [TTS Integration](https://www.home-assistant.io/integrations/tts/)
  - [Open Issues](https://github.com/home-assistant/core/issues?q=is%3Aissue%20label%3A%22integration%3A%20tts%22%20state%3Aopen)
- [TTS Integrations](https://www.home-assistant.io/integrations/#text-to-speech)
  - [Nabu Casa TTS](https://support.nabucasa.com/hc/en-us/articles/25619386304541-Text-to-speech-TTS)
- [Android Companion App TTS](https://companion.home-assistant.io/docs/notifications/notifications-basic?_highlight=tts#text-to-speech-notifications)
