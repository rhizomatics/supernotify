# Mobile Actions and Action Groups

Source: https://supernotify.rhizomatics.org.uk/latest/usage/mobile_actions/

Note

This page is about the buttons on an [Actionable Notification](https://companion.home-assistant.io/docs/notifications/actionable-notifications/) (referred to throughout as **Mobile Actions**), not Home Assistant *Actions* (previously known as 'services') such as `supernotify.notify` - those are documented at [Actions](https://supernotify.rhizomatics.org.uk/latest/usage/actions/index.md).

| Transport                                                                                                                                                        | Mobile Actions as buttons                                                                                                                                                         |
| ---------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| [Mobile Push](https://supernotify.rhizomatics.org.uk/latest/transports/mobile_push/index.md)                                                                     | Yes                                                                                                                                                                               |
| [Telegram](https://supernotify.rhizomatics.org.uk/latest/transports/telegram/index.md)                                                                           | Yes, up to 5, with only the `title` and `action` used                                                                                                                             |
| [Generic](https://supernotify.rhizomatics.org.uk/latest/transports/generic/#actions)                                                                             | For [HASS.Agent](https://supernotify.rhizomatics.org.uk/latest/transports/generic/#hassagent), or any legacy `notify` action where the delivery switches on the `actions` feature |
| [HTML5](https://supernotify.rhizomatics.org.uk/latest/transports/html5/index.md), [ntfy](https://supernotify.rhizomatics.org.uk/latest/transports/ntfy/index.md) | No, only their own `html5_actions` and `ntfy_actions`                                                                                                                             |

Other transports ignore `actions` and `action_groups`. A delivery can switch buttons off with the `actions` [feature](https://supernotify.rhizomatics.org.uk/latest/configuration/deliveries/#features). A [notification level action](#notification-level-actions), which is what tapping the notification itself opens, also works for ntfy, Gotify and HTML5.

Note

Don't confuse `action_groups:` here with [`mobile_push_group`](https://supernotify.rhizomatics.org.uk/latest/transports/mobile_push/#notification-grouping) - that's an unrelated Companion App feature for visually stacking notifications together, named `group` for consistency with the Companion App's own docs even though it clashes with "action groups" here.

## Ad-hoc actions on a single notification

Add an `actions` list directly to the `data:` of a notify call. Each entry maps almost directly onto the [Home Assistant Mobile App Actions](https://companion.home-assistant.io/docs/notifications/actionable-notifications/):

Ad-hoc mobile action

```yaml
- action: supernotify.notify
  data:
    message: Garage door has been open for 10 minutes
    actions:
      - action: CLOSE_GARAGE_DOOR
        title: Close it
        icon: "sfsymbols:door.garage.closed"
```

Recognized fields per action:

| Field                                                                                                                                                     | Notes                                                                                                                                                                                                  |
| --------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `action`                                                                                                                                                  | Required to make a real button - the identifier delivered back on `mobile_app_notification_action`                                                                                                     |
| `title`                                                                                                                                                   | Button label                                                                                                                                                                                           |
| `action_url`                                                                                                                                              | A URL (relative URLs are resolved against your HA external/internal URL)                                                                                                                               |
| `action_url_title`                                                                                                                                        | Optional explicit title for `action_url` - see [Auto-fetched link titles](#auto-fetched-link-titles) below                                                                                             |
| `level`                                                                                                                                                   | `action` for a button, which is the default, or `notification` for a [notification level action](#notification-level-actions)                                                                          |
| anything else (`icon`, `uri`, `destructive`, `behavior`, `textInputButtonTitle`, `textInputPlaceholder`, `activationMode`, `authenticationRequired`, ...) | Passed straight through to the Companion App - see its [action fields reference](https://companion.home-assistant.io/docs/notifications/actionable-notifications/#building-notifications-with-actions) |

`action_template`, `title_template` and `uri_template` in a notify call are only rendered where **Render Templates in Notify Calls** is on, see [Templates that arrive unrendered](https://supernotify.rhizomatics.org.uk/latest/usage/notifying/#templates-that-arrive-unrendered). Otherwise they're left out with a warning, so use an [action group](#action-groups) for a templated action.

## Action Groups

Ad-hoc actions are fine for a one-off, but most actionable notifications are reused across many notifications (arm/disarm buttons, camera snooze, etc). Define them once under the top-level `action_groups:` YAML key, then attach them by name.

Config: define reusable groups

```yaml
action_groups:
  alarm_panel_disarm:
    - action: ALARM_PANEL_DISARM
      title: Disarm Alarm Panel
      icon: "sfsymbols:bell.slash"
  alarm_panel_reset:
    - action: ALARM_PANEL_RESET
      title: Arm Alarm Panel for at Home
      icon: "sfsymbols:bell"
```

Each group is a list of the same action objects described above (`action`/`title` plus any extra Companion App fields). `action_template`, `title_template` and `uri_template` can be used in place of `action`, `title` and `uri`, and are rendered for each notification, with the same variables as [scenario conditions](https://supernotify.rhizomatics.org.uk/latest/configuration/scenarios/index.md), such as `notification_priority`, `notification_message` and `camera`.

Config: templated action

```yaml
action_groups:
  priority_actions:
    - action_template: "SILENCE_{{ notification_priority | upper }}"
      title_template: "Silence {{ notification_priority }} priority notifications"
      uri_template: "https://my.home/alerts/{{ notification_priority }}"
```

### Attaching groups to a notification

Notify call referencing a group

```yaml
- action: supernotify.notify
  data:
    message: Someone is at the front door
    action_groups:
      - alarm_panel_disarm
```

`action_groups` in a notify call is a list of group *names*. Only those named groups' actions are added.

### The same action more than once

An action is only a duplicate of another with the same `action` in the same group, so two groups can each have their own button for one `action`, and both are sent.

Where a notification's `actions` has the same `action` as one given directly in the transport's `data: actions:`, the one in `data` is sent. The exception is the Companion App's `URI` action, where both are sent unless the link is the same too.

### Attaching groups from a scenario

More commonly, a [Scenario](https://supernotify.rhizomatics.org.uk/latest/configuration/scenarios/index.md) attaches the group instead, so the right buttons appear automatically depending on state, without every automation having to know about them:

Scenario-driven groups

```yaml
scenarios:
  alarm_armed:
    conditions:
      - condition: state
        entity_id: alarm_control_panel.home_alarm
        state: [armed_home, armed_night, armed_away]
    action_groups:
      - alarm_panel_disarm
      - alarm_panel_reset
```

Groups from every currently-enabled scenario are unioned together with any explicit `action_groups` on the call itself.

There's no implicit "all groups" default

It might look, from the transport code, like omitting `action_groups` entirely means "use every configured group" - but in practice a plain notification (no matching scenario, no explicit `action_groups:` in the call) ends up with **no** group actions attached at all. An empty `action_groups: []` on the call behaves the same as omitting it: scenarios can still add groups on top. To guarantee no group actions ever appear on a given notification, don't enable a scenario that adds them.

A scenario referencing a group name that isn't defined under the top-level `action_groups:` is dropped at startup with a logged error and a repair issue, rather than failing to load.

## Notification level actions

An action with `level: notification` isn't a button, it's what opens when the notification itself is tapped. It must have a `uri` or `uri_template`, can't have an `action`, and there can only be one in an action group, or in the `actions` of a notification.

Config: open the cameras dashboard when the notification is tapped

```yaml
action_groups:
  camera_actions:
    - action: CAMERA_SILENCE
      title: Silence
    - level: notification
      uri: homeassistant://navigate/lovelace/cameras
```

Ad-hoc notification level action

```yaml
- action: supernotify.notify
  data:
    message: Garage door has been open for 10 minutes
    actions:
      - level: notification
        uri: /lovelace/garage
```

| Transport                                                                                    | Sent as                                                                          |
| -------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------- |
| [Mobile Push](https://supernotify.rhizomatics.org.uk/latest/transports/mobile_push/index.md) | `url` for iOS and `clickAction` for Android, unless one is already in the `data` |
| [ntfy](https://supernotify.rhizomatics.org.uk/latest/transports/ntfy/index.md)               | `click`, unless there's an `ntfy_click`                                          |
| [Gotify](https://supernotify.rhizomatics.org.uk/latest/transports/gotify/index.md)           | The click url, unless there's a `gotify_click`                                   |
| [HTML5](https://supernotify.rhizomatics.org.uk/latest/transports/html5/index.md)             | `url`, unless there's an `html5_url` or a `url` in `html5_data`                  |

A path such as `/lovelace/garage` opens in the Companion App for Mobile Push, and is made into a full Home Assistant URL for the other transports. With no notification level action, a Mobile Push notification with a `camera_entity_id` opens that camera when tapped.

Where a notification ends up with more than one, only one is used, in this order:

1. One in the `actions` of the notification
1. One in the `action_groups` of the notification, in the order listed
1. One in the action groups of a scenario, the first scenario winning

## Snoozing from a Mobile Action

When a notification includes `media.camera_entity_id`, Supernotify automatically appends one more action - `SUPERNOTIFY_SNOOZE_EVERYONE_CAMERA_<camera_entity_id>` - with a text-input prompt for minutes to snooze. This, and the wider `SUPERNOTIFY_<COMMAND>_<RecipientType>_<TargetType>` action naming scheme that Supernotify listens for on `mobile_app_notification_action` events, or on the `action_event` of a [Generic](https://supernotify.rhizomatics.org.uk/latest/transports/generic/#actions) delivery, is covered in full on the [Snoozing](https://supernotify.rhizomatics.org.uk/latest/usage/snoozing/index.md) page - you don't need to wire up your own automation for it.

## Auto-fetched link titles

If an action (ad-hoc or from a group) has `action_url` set but no `action_url_title`, Mobile Push will fetch the page at that URL and use its HTML `<title>` as `action_url_title`. Titles are cached per-URL for the life of the transport; a failed fetch is not retried for 15 minutes. This never affects whether the button appears - it only adds metadata to the action object.

## References

- [Companion App: Actionable Notifications](https://companion.home-assistant.io/docs/notifications/actionable-notifications/)
- [Mobile Push transport](https://supernotify.rhizomatics.org.uk/latest/transports/mobile_push/index.md)
- [Scenarios](https://supernotify.rhizomatics.org.uk/latest/configuration/scenarios/index.md)
- [Snoozing](https://supernotify.rhizomatics.org.uk/latest/usage/snoozing/index.md)
- [Actions (services)](https://supernotify.rhizomatics.org.uk/latest/usage/actions/index.md)
