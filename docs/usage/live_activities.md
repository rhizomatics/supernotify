---
tags:
  - mobile_push
  - action
description: Live Activities on iPhone and Mac, and Live Updates on Android, started, updated and ended by Supernotify
---
# Live Activities

!!! warning "Early access"
    These actions are new, and may change before they settle. The design is in
    [RFC0005](../developer/rfcs/0005-supernotify-tracked-notifications.md).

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
  id: oven
  title: Oven
  message: Preheating
  icon: mdi:stove
  url: /dashboard-kitchen
```

```yaml
action: supernotify.live_update
data:
  id: oven
  message: Hot air 180°C
  progress: 40
  finish_at: "2026-10-07T11:15:00+01:00"
```

```yaml
action: supernotify.live_end
data:
  id: oven
  message: Oven is finished
```

## How it behaves

- **The id ties the calls together.** You choose it, and it must be unique across Home Assistant, using only
  letters, digits, `-` and `_`, up to 64 characters.
- **Targets only on the start.** With none, it goes to every person's phones that can show one: iPhones and iPads
  from iOS 17.2, Macs, and Android phones (older Android shows an ordinary notification with a bar, updated in place).
  Given targets, people or `notify.mobile_app_` entities, are used as given. Updates and the end always go to the
  phones the start reached.
- **Not to devices nobody is using.** As for a notification, a person's device whose in-use sensor is `off`, like a
  sleeping Mac, is left out, unless it's set to `send_when_idle`, or the start has `include_idle_devices: true`. See
  [Devices Not in Use](../transports/mobile_push.md#devices-not-in-use). A snoozed device is left out too.
- **Always quiet.** A live activity never makes a sound. For an alert at the start or end, send an ordinary
  `supernotify.notify` beside it.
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
