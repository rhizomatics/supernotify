---
tags:
  - mobile_push
  - action
description: Live Activities on iPhone and Mac, and Live Updates on Android, started, updated and ended by Supernotify
icon: material/progress-clock
---
# Live Activities

A live activity shows something under way, like an appliance cycle, on a phone's Lock Screen and status bar, and
is updated in place as it goes: a Live Activity on iPhone, iPad and Mac, a Live Update on Android. Supernotify
starts, updates and ends one with three actions, and closes it if the caller never does.

| Action                     | What it does                                                                                       |
|----------------------------|----------------------------------------------------------------------------------------------------|
| `supernotify.live_start`   | Opens a live activity on each phone that can show one, and remembers which they were               |
| `supernotify.live_update`  | Updates it on those phones with only what has changed. Anything left out keeps the value last sent |
| `supernotify.live_end`     | Shows a final message, then closes it                                                              |
| `supernotify.live_status`  | Lists what Supernotify holds, for administrators                                                   |

```yaml
action: supernotify.live_start
data:
  tracker_device_id: 0c9b4f6e1d2a4c8e9f3b7a6d5e4c3b2a   # the oven
  title: Oven
  message: Preheating
  icon: mdi:stove
  url: /dashboard-kitchen
  source:
    integration: appliance_autonotify
    entity_id: sensor.oven_phase
```

```yaml
action: supernotify.live_update
data:
  tracker_device_id: 0c9b4f6e1d2a4c8e9f3b7a6d5e4c3b2a
  message: Hot air 180°C
  progress: 40
  finish_at: "2026-10-07T11:15:00+01:00"
```

```yaml
action: supernotify.live_end
data:
  tracker_device_id: 0c9b4f6e1d2a4c8e9f3b7a6d5e4c3b2a
  message: Oven is finished
```

## From an automation

The actions have forms in the automation editor, with a device picker for the tracker and a people and phones picker
for targets. A washing machine with a progress sensor might use:

```yaml
triggers:
  - trigger: state
    entity_id: sensor.washer_progress
actions:
  - if: "{{ trigger.from_state.state in ['0', 'unknown', 'unavailable'] }}"
    then:
      - action: supernotify.live_start
        data:
          tracker_device_id: "{{ device_id('sensor.washer_progress') }}"
          title: Washing machine
          message: Washing
          icon: mdi:washing-machine
          target: person.alice
    else:
      - action: supernotify.live_update
        data:
          tracker_device_id: "{{ device_id('sensor.washer_progress') }}"
          progress: "{{ states('sensor.washer_progress') | int }}"
```

A time from the form's date and time picker, with no timezone, is taken as Home Assistant's own.

## How it behaves

- **A tracker ties the calls together.** Give each call the same tracker as its start:
    - `tracker_device_id`, the device the activity is about, such as an appliance, not a phone to show it on. Home
      Assistant keeps it unique, so this is the easy choice. The start is refused if Home Assistant doesn't know it.
    - `tracker_id`, any text you choose, which you keep unique. A ULID is best.
    - Both, for more than one live activity on the same device.
- **Targets only on the start.** With none, it goes to every person's phones that can show one: iPhones and iPads
  from iOS 17.2, Macs, and Android phones (older Android shows an ordinary notification with a bar, updated in place).
  Given targets, people, or phones picked as devices or named as `mobile_app_` actions, are used as given. Updates and the end always go to the
  phones the start reached.
- **Not to devices nobody is using.** As for a notification, a person's device whose in-use sensor is `off`, like a
  sleeping Mac, is left out, unless it's set to `send_when_idle`, or the start has `include_idle_devices: true`. See
  [Devices Not in Use](../transports/mobile_push.md#devices-not-in-use). A snoozed device is left out too.
- **Always quiet.** A live activity never makes a sound. For an alert at the start or end, send an ordinary
  `supernotify.notify` beside it.
- **A source, only on the start.** `source` says what started it and what it's about, as for
  [a notification](notifying.md#saying-where-a-notification-came-from). It's shown by `live_status` and in the log for
  the start, and never sent to a phone.
- **Not a notification.** Live calls skip deliveries, scenarios, the duplicate check and the archive. Follow them in
  the trace of the automation or script that made them, or the log: each start is logged at `INFO` with the devices
  it went to, and why any others were left out, as a warning if that leaves none, and each end with when it closes.
- **Updates wait while it opens.** For 3 minutes after a start, updates are held and only the latest is sent, since
  until an iPhone reports the new activity, Home Assistant sends each update as another start.
- **Ending.** With a `message` that's new, the final message stays for 30 seconds before it's closed, or for its
  `grace_period`. With nothing new, or a `grace_period` of `0`, it closes at once, as suits an end told by an
  ordinary notification. An update after the end is ignored.
- **Cleaned up.** An activity with no update for an hour, or its `stale_timeout`, is closed with a message saying the
  end wasn't reported. What Supernotify holds survives a restart of Home Assistant.

Mobile Push must be switched on, as it's the transport that sends them.
