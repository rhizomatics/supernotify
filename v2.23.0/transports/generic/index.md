# Generic Transport Adaptor

Source: https://supernotify.rhizomatics.org.uk/latest/transports/generic/

| Transport ID | Source                                                                                                                   | Requirements | Optional                                                    |
| ------------ | ------------------------------------------------------------------------------------------------------------------------ | ------------ | ----------------------------------------------------------- |
| `generic`    | [`generic.py`](https://github.com/rhizomatics/supernotify/blob/main/custom_components/supernotify/transports/generic.py) | -            | *Any Home Assistant action from core or custom integration* |

Use this transport to call *any* action, including 'legacy' Notification actions (previously known in Home Assistant as 'service') and scripts, REST commands, or anything else Home Assistant can call. It can be used for simple calls, where all you need to do is plug in an action, or as a "toolbox" for more complex needs.

### Raw Mode

If you really want it to be a blank slate and override what it knows about domain rules, then use `raw: true` in the delivery `options` list. In raw mode, `message`, `title` and all `data` elements are passed as Action Data, along with all the targets in `target`, exactly as for the *default* row in [Known Integrations](#known-integrations), and no checking against the action's schema is made.

### Known Integration Mode

To make life easier, its not entirely a blank slate, and knows about the appropriate `data` sections for most of the common options - see [Known Integrations](#known-integrations) for more.

Outside of raw mode, the Action Data is checked against the schema the action declares, where it has one, and any fields the action doesn't accept are quietly dropped, so a `data` section can carry values meant for other deliveries without breaking this one.

Info

This transport has also been used to add some minor support for an integration that doesn't yet warrant a full scale transport. For example, this was the case for [ntfy.sh](https://ntfy.sh) before the [ntfy transport](https://supernotify.rhizomatics.org.uk/latest/transports/ntfy/index.md) was contributed, and remains the case for the [notify.events](https://notify.events) vendor service.

### Notify Actions

If an action is in the `notify` domain, then `message`,`title`,`target` and `data` will be passed in the Action (Service) Data.

Example Configuration

```yaml
delivery:
  chat_notify:
    transport: generic
    action: notify.custom_chat
```

Use this delivery with action calls like this:

Example Action Call

```yaml
    - action: supernotify.notify
      data:
        title: "My Home Notification"
        message: "Notify via custom chat"
        delivery:
            chat_notify:
                data:
                    channel: 3456
```

This includes support for [MQTT Notify Entities](https://www.home-assistant.io/integrations/notify.mqtt/). (Supernotify also offers an [MQTT Transport Adaptor](https://supernotify.rhizomatics.org.uk/latest/transports/mqtt/index.md) for direct flexible access to `mqtt.publish`.)

### Selecting Targets

By default, Generic will throw all the targets applied in the configuration or action call at the notification, in one flat list of targets, or a single string value if only one target.

Usually you will want to be more specific. If the target is a common built-in type like `entity_id` or `email`, then specify this in the `target_categories` option.

```yaml
delivery:
  chat_notify:
    transport: generic
    action: notify.custom_chat
    options:
      target_categories: entity_id
```

If it's not a standard target type, then make one up. In this example, for personal Slack channels, which in this example is called "slack_channel" but can be anything you like so long as it matches up ( you could have separate categories for "slack_group_dm", "slack_user" etc)

Config Snippets

```yaml
delivery:
  slack:
      transport: generic
      action: notify.my_slack_service
      options:
           target_categories: slack_channel
```

This can also be used in a notification call:

Example Action Call

```yaml
    - action: supernotify.notify
      data:
        message: "Notify via slack"
        target:
            slack_channel: "#JH838434"
```

### Known Integrations

Generic isn't completely a blank slate - it knows about the most common integration domains and will build a compatible Action call for them. These have a lot of variation because Home Assistant actions have a lot of variation! Generic Transports handling of these means you can create multi-channel notifications without worrying too much about the variety of `data` mappings etc.

Several of these now have their own transports. `mqtt`, `ntfy` and `tts` are [deprecated](#deprecated-actions) in Generic. `siren` (`chime` transport) and `notify.send_message` (`notify_entity` transport) aren't, although their own transports are usually easier.

| Domain                                 | Action Data                                                                                                                                                                                                                                                                                                                                                                          | Target Data                                                            |
| -------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | ---------------------------------------------------------------------- |
| notify ( `send_message` only)          | `message` and `title` only                                                                                                                                                                                                                                                                                                                                                           | `entity_id` map                                                        |
| notify ( other actions )               | `message` and `title` plus all `data` elements, and [actions](#actions) where switched on                                                                                                                                                                                                                                                                                            | big list of all targets                                                |
| hass_agent (by `handle_as_domain`)     | As for other `notify` actions, with up to 5 [actions](#hassagent)                                                                                                                                                                                                                                                                                                                    | big list of all targets                                                |
| input_text                             | `value` with message, or `value` from `data` if supplied                                                                                                                                                                                                                                                                                                                             | `entity_id` map                                                        |
| switch                                 | Empty                                                                                                                                                                                                                                                                                                                                                                                | `entity_id` map                                                        |
| mqtt (`publish`)                       | **[Deprecated](#deprecated-actions)**, use the [mqtt transport](https://supernotify.rhizomatics.org.uk/latest/transports/mqtt/index.md). All [permitted](https://www.home-assistant.io/integrations/mqtt/#action-mqttpublish) `data` elements. `payload` set to message value if not already defined                                                                                 | Empty                                                                  |
| siren                                  | All [permitted](https://www.home-assistant.io/integrations/siren/#action-sirenturn_on) `data` elements                                                                                                                                                                                                                                                                               | `entity_id` map                                                        |
| light                                  | All [permitted](https://www.home-assistant.io/integrations/light/#action-lightturn_on) `data` elements                                                                                                                                                                                                                                                                               | `entity_id` map                                                        |
| rest_command                           | All of `data`                                                                                                                                                                                                                                                                                                                                                                        | Empty                                                                  |
| notify_events                          | All [permitted](https://www.home-assistant.io/integrations/notify_events#message-optional-parameters) `data` elements                                                                                                                                                                                                                                                                | Empty                                                                  |
| ntfy (`ntfy.publish`)                  | **[Deprecated](#deprecated-actions)**, use the [ntfy transport](https://supernotify.rhizomatics.org.uk/latest/transports/ntfy/index.md). All [permitted](https://www.home-assistant.io/integrations/ntfy/#publish-notification) `data` elements. `snapshot_url` will be used for `attach` and `action_url` for `click`. A separate publish is made for each `email` or `call` target | `entity_id` map of `notify` domain targets (the ntfy topics), required |
| herald                                 | `message` and `title` plus all `data` elements, an `id` from the notification's [tracker](#herald) if it has one, and the camera as [live video](#herald) if switched on                                                                                                                                                                                                             | Empty, so set `entity_id` in `data`                                    |
| script (`turn_on` and `turn_off` only) | `variables` contains a mapping of `message`,`title` plus any `variables` items in `data`. Other `data` elements added in their own right                                                                                                                                                                                                                                             | `entity_id` map                                                        |
| script (script name as action)         | `message` and `title` plus all `data` elements                                                                                                                                                                                                                                                                                                                                       | Empty                                                                  |
| tts (`speak`)                          | **[Deprecated](#deprecated-actions)**, use the [tts transport](https://supernotify.rhizomatics.org.uk/latest/transports/tts/index.md). `message` plus all [permitted](https://www.home-assistant.io/integrations/tts/#action-speak) data elements. `media_player_entity_id` set from `media_player` targets, if not already in `data`                                                | `entity_id` map of `tts` targets                                       |
| tts (legacy `*_say` actions)           | **[Deprecated](#deprecated-actions)**, use the [tts transport](https://supernotify.rhizomatics.org.uk/latest/transports/tts/index.md). `message` plus all permitted data elements                                                                                                                                                                                                    | `entity_id` map of `media_player` targets                              |
| *default*                              | `message` and `title` plus all `data` elements                                                                                                                                                                                                                                                                                                                                       | big list of all targets                                                |

Where the Target Data is an `entity_id` map, only entities from that domain are passed (or from the domain set by `handle_as_domain`, as well as the action's own). If none of the targets match, the delivery is skipped rather than calling the action with no entities, which Home Assistant would quietly do nothing with.

Notify Events

`notify_events` has no definite action call in Home Assistant, so use `handle_as_domain: notify_events` in the `options` section of the *Delivery* configuration to switch on the special processing in Generic Transport, otherwise the same `data` section will be passed on as received in the action.

### Deprecated Actions

These still work, but will be removed from Generic in a future version. A repair is raised at start up for each one used, so change the delivery to the transport made for it:

| Action                                           | Use instead                                                                      |
| ------------------------------------------------ | -------------------------------------------------------------------------------- |
| `mqtt.publish`                                   | [`mqtt`](https://supernotify.rhizomatics.org.uk/latest/transports/mqtt/index.md) |
| `ntfy.publish`                                   | [`ntfy`](https://supernotify.rhizomatics.org.uk/latest/transports/ntfy/index.md) |
| `tts.speak`, and older ones like `tts.cloud_say` | [`tts`](https://supernotify.rhizomatics.org.uk/latest/transports/tts/index.md)   |

For `mqtt.publish`, change the `transport` and leave out the `action`. The `data` can stay as it is:

MQTT

```yaml
delivery:
  siren:
    transport: mqtt
    data:
      topic: zigbee2mqtt/siren/set
      payload: "ON"
```

For `tts.speak`, the `tts` entity moves from the targets to the `tts_entity_id` option. For an older action, like `tts.cloud_say`, keep the `action`.

Text-to-Speech

```yaml
delivery:
  announce:
    transport: tts
    target: media_player.kitchen
    target_usage: fixed
    options:
      tts_entity_id: tts.piper
```

The `tts` transport differs from Generic in two ways:

- It also speaks on people's Android phones. Use `target_usage: fixed`, as above, for [only the speakers](https://supernotify.rhizomatics.org.uk/latest/transports/tts/#speakers-only)
- It leaves URLs and symbols out of what's spoken. Set the `strip_urls` and `simplify_text` options to `false` to keep them

Using `handle_as_domain` with `mqtt` or `tts`, for some other action that works in the same way, isn't deprecated.

### Features

What a Generic delivery supports depends on the action it calls, or on `handle_as_domain`. For example `mqtt` has a message but no title, and `tts` has a spoken message. In raw mode it's always a message and title.

| Domain                            | Features                      |
| --------------------------------- | ----------------------------- |
| `mqtt`, `input_text`              | `message`                     |
| `tts`                             | `message`, `spoken`           |
| `notify_events`, `ntfy`           | `message`, `title`, `images`  |
| `hass_agent`                      | `message`, `title`, `actions` |
| `siren`                           | `sound`                       |
| `switch`, `light`, `rest_command` | None                          |
| `notify`, `script` and all others | `message`, `title`            |

A delivery can change these with the [`features`](https://supernotify.rhizomatics.org.uk/latest/configuration/deliveries/#features) option. For a `notify` action, other than `notify.send_message`, it can be used to send the notification's image as `image` in the `data`:

Image from a camera or URL

```yaml
delivery:
  desk_pc:
    transport: generic
    action: notify.desk_pc
    options:
      features:
        snapshot_image: true
```

- `images: true` sends a `snapshot_url`
- `snapshot_image: true` also takes an image from the camera, if there's no `snapshot_url`

An `image` already in the `data` is left as it is.

### Actions

Some `notify` actions can show buttons, using the same `actions` in their `data` as the Home Assistant Companion App. For HASS.Agent, see [below](#hassagent). For any other, switch on the `actions` feature for the delivery to send them the [Mobile Actions and Action Groups](https://supernotify.rhizomatics.org.uk/latest/usage/mobile_actions/index.md) of a notification:

Buttons for any notify action

```yaml
delivery:
  wall_panel:
    transport: generic
    action: notify.wall_panel
    target_required: never
    options:
      action_event: wall_panel_button_pressed
      features:
        actions: true
```

Any `actions` already in the `data` are kept, and sent first. This only works for `notify` actions other than `notify.send_message`, which has no `data`, and not in raw mode.

`action_event` is only needed for the [snooze buttons](https://supernotify.rhizomatics.org.uk/latest/usage/snoozing/index.md). It's the type of event Home Assistant gets when a button is pressed, which must have the name of the button's `action` in its data as `action`. For your own buttons, use the event as a trigger for an automation. If you use Generic to send to the Companion App itself, rather than Mobile Push, the event is `mobile_app_notification_action`.

Note

Anything able to fire the event can then snooze notifications for everyone, as any phone with the Companion App already can.

### HASS.Agent

[HASS.Agent](https://www.hass-agent.io/) shows notifications on a Windows PC, with a `notify` action for each one. Use `handle_as_domain: hass_agent` for Supernotify to know it's HASS.Agent:

Windows PC with HASS.Agent

```yaml
delivery:
  desk_pc:
    transport: generic
    action: notify.desk_pc
    inclusion: explicit
    target_required: never
    options:
      handle_as_domain: hass_agent
```

To have the PC notified whenever its owner is, [add it to the recipient](https://supernotify.rhizomatics.org.uk/latest/configuration/people/#devices-that-arent-phones) with this as its delivery. Otherwise, name the delivery in the notification or a scenario.

- [Mobile Actions and Action Groups](https://supernotify.rhizomatics.org.uk/latest/usage/mobile_actions/index.md) are sent as buttons, without needing to switch on the `actions` feature. Only the `action`, `title` and `uri` of each are used, and `uri` has to be a full URL
- No more than 5 buttons are sent, including any in `data: actions:`, since Windows won't show a notification with more
- [Snooze buttons](https://supernotify.rhizomatics.org.uk/latest/usage/snoozing/index.md) work, with `action_event` set to `hass_agent_notifications`. A snooze for one `USER` is for the person whose Home Assistant login HASS.Agent was set up with, so needs each person to use their own, and Home Assistant only lets an administrator's login send the event
- All `data` is passed on, for example `duration`, `sticky` or `inputs`
- For images, switch on `snapshot_image` or `images` as in [Features](#features). The PC has to be able to reach the image's URL

Other button presses can be used as an automation trigger, with the `hass_agent_notifications` event.

#### Leaving Out an Idle PC

A PC can be left out when nobody is using it, as long as the person's phone is notified instead. HASS.Agent's *LastActive* sensor has the time the PC was last used, so it needs a helper to turn that into a yes or no:

1. In HASS.Agent, add the *LastActive* sensor. Add it to the HASS.Agent app in the system tray and not to the *Satellite Service*, which doesn't see the keyboard and mouse of whoever is logged in.
1. In Home Assistant, go to **Settings** > **Devices & services** > **Helpers**, and create a **Template** helper of type **Binary sensor**, with the template below and your own entities in it. Set its **Device** to the PC, the same one that's under the recipient.
1. On the PC's device page, choose the helper as the **In-use sensor**.

In-use template for HASS.Agent

```jinja
{% set last = states('sensor.bobs_desktop_lastactive') | as_datetime(none) %}
{% set idle = now() - last if last else timedelta(0) %}
{{ idle < timedelta(minutes=10)
   or idle > timedelta(days=49)
   or is_state('media_player.bobs_desktop', 'playing') }}
```

- The PC counts as in use until 10 minutes after the last key press or mouse move, and whenever its time isn't known
- The 49 days is for a [bug in HASS.Agent 2.2.1](https://github.com/hass-agent/HASS.Agent/issues/510), where the time is wrong by weeks once the PC has been running for 49.7 days. The PC then always counts as in use, until it's restarted
- The last line is for someone watching a video without touching the keyboard. Leave it out if you don't need it, or check HASS.Agent's *ActiveWindow* sensor in the same way

See [Devices Not in Use](https://supernotify.rhizomatics.org.uk/latest/transports/mobile_push/#devices-not-in-use) for how idle devices are handled.

The older HASS.Agent Notifier integration isn't supported. The [media player transport](https://supernotify.rhizomatics.org.uk/latest/transports/media/index.md) and others can use the `media_player` HASS.Agent makes for the PC.

### Herald

[Herald](https://github.com/iwinties/herald) shows alerts on a TV, over whatever is playing. Switch on the `live_video` feature for a delivery that calls `herald.show_card` to show the notification's `camera_entity_id` as live video:

TV with live video

```yaml
delivery:
  tv_live:
    transport: generic
    action: herald.show_card
    inclusion: explicit
    data:
      entity_id: notify.living_room_tv
    options:
      features:
        live_video: true
```

- It's off unless switched on, since not every alert needs video, and live video can mislead when an alert is late
- A `video` already in the `data` of the delivery or the notification is used instead. Use `video: {}` in a notification for no video that time
- If the camera is unavailable, its `alt_camera` is used where there's one. The `alt_camera` and `device_tracker` come from your [camera settings](https://supernotify.rhizomatics.org.uk/latest/configuration/multimedia/#cameras)
- Only the message and title are sent if no camera is available, or the `camera_entity_id` is an `image` entity
- `live_video` is only for the notification's camera. A `clip_url` isn't sent to Herald

Alerts can be lost with Herald 0.15.6 or earlier

These versions refuse the whole card, message included, if Home Assistant can't open the camera. That can happen with a camera that's switched off but not `unavailable`. Supernotify doesn't usually wait for the action to finish, so it still counts the card as delivered. Use a later version of Herald once there is one. Until then, give the delivery a [`fallback`](https://supernotify.rhizomatics.org.uk/latest/configuration/deliveries/#fallback-for-one-delivery), so Supernotify waits, and uses the other delivery if the card is refused.

A notification with a [`tracker_id` or `tracker_device_id`](https://supernotify.rhizomatics.org.uk/latest/usage/notifying/#updating-the-last-notification) updates the last card with the same tracker, rather than adding another. This works with or without `live_video`.

- To clear the card, use a delivery that calls `herald.clear_card`, with the same tracker
- The card's `id` is made from the tracker, and isn't the same text. Set an `id` in the `data` instead if anything outside Supernotify has to refer to the card, such as an automation calling Herald itself

See the [Herald recipe](https://supernotify.rhizomatics.org.uk/latest/recipes/herald_tv/index.md) for a doorbell, and for cards that are updated or cleared.

### Input Text Integration

`input_text` can be used with ESP32, APIs and similar to pass text.

Configure a delivery:

```yaml
delivery:
  esp_screen:
    transport: generic
    action: input_text.set_value
    target: input_text.my_esp32
```

The `message` value on the notification will be passed as the `value` on the `data` section. See [Input Text Integration](https://www.home-assistant.io/integrations/input_text/) for more on that.

### Other Actions

For the `switch`, `siren`, `light`, `mqtt` and `rest_command` domains, the `data` supplied will be passed directly as the Action Data, and message and title dropped as likely to be a problem for those integrations. Any other action not in the [Known Integrations](#known-integrations) table gets the *default* handling, of `message`, `title` and all `data` elements, with all the targets.

If you have an action that is not supported, but it requires a similar Home Assistant Action call as one it does support, then the `handle_as_domain` option can be used.

```yaml
delivery:
  light_flasher:
    transport: generic
    action: flashywashy.flash_me_now
    options:
      handle_as_domain: light
```

Entities targeted are those in the action's own domain, here `flashywashy`, and those in the domain it's handled as, here `light`.

Alternatively, if the custom action call is failing because of `data` elements from the notification it can't handle, you can control which keys are included, in this example, all keys that don't match the pattern will be dropped (test is made using Python's `re.fullmatch`):

```yaml
delivery:
  zigzag:
    transport: generic
    action: zigzag.zig
    options:
      data_keys_select:
        - enabled
        - value
        - zig.*
```

This can be more explicitly expressed with an `include` block, the shortcut style is simpler to edit and read but only works when including a simple flat list.

```yaml
delivery:
  zigzag:
    transport: generic
    action: zigzag.zig
    options:
      data_keys_select:
        include:
          - enabled
          - value
          - zig.*
```

It also works the other way round, or indeed both together, with excluding, so all `data` keys are passed, except selected ones:

```yaml
delivery:
  zigzag:
    transport: generic
    action: zigzag.zig
    options:
      data_keys_select:
        exclude:
          - duration
          - volume
```

Nested dicts (such as the `data:` block inside a Home Assistant notification `data:` section) can also be filtered at arbitrary depth. When `exclude` is a mapping, a null value excludes that key; a dict value keeps the key but recurses into it with the same tree logic:

```yaml
delivery:
  mobile_notify:
    transport: generic
    action: notify.mobile_app_my_phone
    options:
      data_keys_select:
        exclude:
          data:             # descend into `data`
            attachment:     # exclude `attachment` from `data`
            video:          # exclude `video` from `data`
            media:          # descend into `data.media`
              url:          # exclude `url` from `data.media`
```

**Named sub-filter** — any non-reserved key in the config dict is a full `data_keys_select` config applied recursively to that key's value:

```yaml
    data_keys_select:
      include: [message, data]      # top-level include
      data:                         # sub-filter for `data`
        include: [attachment, push]
```

Both forms can be combined freely and nest to any depth.

Tip

If using Generic to trigger bells, sirens or other noises, consider the [Chime Transport Adaptor](https://supernotify.rhizomatics.org.uk/latest/transports/chime/index.md), which makes that easier, especially if working with a mix of audio devices. It has a similar set of known integrations, geared towards sounds rather than messages.

### AWS

See the core [AWS Integration](https://www.home-assistant.io/integrations/aws/) for how to use notify to send messages to AWS Lambda, SNS, SQS and EventBridge.

## Discovery

**Not auto-detected, unless an `action` is set at transport level.**

Generic is a catch-all for user-defined actions, so there's nothing for Supernotify to discover on its own — either set `action:` under `transports: generic: delivery_defaults:` (from which a `generic` delivery is generated automatically once selected), or add a `generic` delivery of your own with your chosen `action:` directly.
