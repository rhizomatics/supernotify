---
tags:
  - actionable_notifications
  - snoozing
icon: material/sleep
description: Silencing notifications for a set time or until further notice, from a phone or an action
---
# Snoozing

Snoozing can be selected from a mobile action, and made for a set time, or notifications can be silenced until further notice. Snoozes are persisted to Home Assistant's integration storage, so will be reactivated after Home Assistant restarts, and included in backups.

Five Home Assistant actions (previously known as "services") are available to manage snoozes:

- `supernotify.snooze`, `supernotify.silence` and `supernotify.unsnooze`
- `supernotify.clear_snoozes`
- `supernotify.enquire_snoozes`

### Snoozing from a script or dashboard

`supernotify.snooze`, `supernotify.silence` and `supernotify.unsnooze` make the same snoozes as a mobile action,
a voice sentence or the AI tool, from an automation, a script or a dashboard button. Any user can call them, while
firing the mobile action event through the API needs an admin.

```yaml
action: supernotify.snooze     # for some minutes; supernotify.silence lasts until unsnoozed
data:
  scope: delivery          # everything (default), noncritical, delivery, transport, priority, camera or tag
  name: alexa_announce     # the delivery, transport, priority, camera entity_id or tag, for those scopes
  person: person.alice     # only this person's notifications; everyone if left out
  minutes: 30              # snooze only; the configured snooze time if left out
  reason: Dashboard        # snooze and silence, shown by enquire_snoozes
```

`supernotify.unsnooze` takes the same `scope`, `name` and `person`, and removes the snooze or silence that has
them. With a response requested, each returns the snoozes now active, as `enquire_snoozes` does.

Snooze context is also logged in the debug trace, which can be archived to the file system or MQTT topic.

### Snoozing by Tag

A `TAG` snooze covers every notification that a word or name like *driveway* applies to. It matches if
the tag is:

- the name of one of the notification's scenarios, whether applied by the automation or selected by its conditions
- the `entity_id`, object_id, friendly name or an alias of the entity in the notification's `entity_id` data, as the Frigate blueprint sends, or of its `media` camera
- the object_id then the domain, so *driveway camera* matches `camera.driveway`
- the `entity_id`, object_id, friendly name or an alias of the automation or script that sent it, so *garage closed* covers
  every notification from `automation.garage_closed` - nothing needs adding to the notify call. The sender is the automation or
  script whose current run carries the notification's context (a script started by an automation counts both)

Case, underscores and extra spaces are ignored, so *unknown vehicle* matches the `unknown_vehicle` scenario. The
tag is matched as each notification is sent, so if a scenario and a camera are both called *driveway*, both
are covered.

Tag snoozes can be made by voice, see [Built-in Agent Sentences](assist.md#built-in-agent-sentences),
by an AI agent, or with a mobile action like `SUPERNOTIFY_SNOOZE_USER_TAG_driveway`.

### Mobile Actions for Snoozing

Mobile actions will be handled according to scheme, where the command is one of `SNOOZE`,`SILENCE` or `NORMAL`, recipient
type is one of `USER`,`EVERYONE`, and target type is one of `NONCRITICAL`,`EVERYTHING`,`TRANSPORT`,`DELIVERY`,`CAMERA`,`PRIORITY`,`MOBILE` or `TAG`.

The user is determined by matching the mobile device id in the event to the registry of mobile devices per
person in Supernotify, either manually configured or automatically discovered.

!!! note "Who can snooze"
    Snoozing is open to everyone in the household. Any Home Assistant user can call the `snooze` and `silence`
    actions, and any phone with the Companion App can send a snooze for `EVERYONE`, whether or not it was
    offered that button, as Home Assistant lets a registered app fire any event. A snooze for one `USER` only
    ever applies to the person the phone belongs to. A `NONCRITICAL` snooze leaves critical notifications
    alone, an `EVERYTHING` one does not. `clear_snoozes` is for administrators only.

Buttons sent by a [Generic](../transports/generic.md#actions) delivery can also snooze, if its `action_event`
option says which event comes back. These only work for `EVERYONE`, unless the event is fired by the person's own
Home Assistant user, as [HASS.Agent](../transports/generic.md#hassagent) does.

#### Action structure

`SUPERNOTIFY_<COMMAND>_<RecipientType>_<TargetType>`

All but `NONCRITICAL` and `EVERYTHING` are followed by a name, such as `SUPERNOTIFY_SILENCE_EVERYONE_DELIVERY_email`.

A `SNOOZE` can end with a number of minutes, such as `SUPERNOTIFY_SNOOZE_EVERYONE_DELIVERY_email_30`. A number at the end of
the name is taken as the minutes too, so to snooze a delivery called `email_2` add the minutes, as in `..._DELIVERY_email_2_30`.
`SILENCE` and `NORMAL` take no minutes, so for them it's always part of the name.

#### Example action

```yaml
  event_type: mobile_app_notification_action
  data:
      action: SUPERNOTIFY_SNOOZE_USER_EVERYTHING
  origin: REMOTE
  time_fired: "2024-04-20T13:14:09.360708+00:00"
  context:
      id: 01HVXT93JGWEDW0KE57Z0X6Z1K
      parent_id: null
      user_id: a9dbae1a5abf33dbbad52ff82201bb17
```
