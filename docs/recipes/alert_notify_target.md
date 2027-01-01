---
tags:
  - scenario
  - delivery
  - notify_entity
  - mobile_push
  - tts
  - fallback
  - alert
  - recipe
title: A Separate Notify Target for Alerts
description: Add a custom notify entity and action that sends alerts by mobile push and speaker announcement, while normal notifications are only announced if the push fails
---
# Recipe - A Separate Notify Target for Alerts

## Purpose

Have a second notify target for alerts, which are pushed to phones *and* announced on a speaker, while normal notifications are only pushed, and announced if the push fails.

This is especially useful for integrations which only let you choose a notify entity or `notify` action, and so can't be given a scenario, a delivery or a priority.

## Implementation

- The alert target is a scenario with a [`notify_entity`](../configuration/scenarios.md#notify-entity). It needs no conditions, since sending to its notify entity applies it.
- Normal notifications use the `mobile_push` delivery, whose [`fallback`](../configuration/deliveries.md#fallback-for-one-delivery) is the speaker.

## Example Configuration

```yaml title="supernotify.yaml"
delivery:
  mobile_push:
    transport: mobile_push
    fallback: speakers
  speakers:
    transport: tts
    inclusion: fallback
    target: media_player.living_room
    target_usage: fixed

scenarios:
  alert:
    alias: Alert
    notify_entity: alert
    delivery:
      mobile_push:
      speakers:
      .*:
        enabled: false
```

| Sent to                                         | Push works          | Push fails   |
|-------------------------------------------------|---------------------|--------------|
| `supernotify.notify` or `notify.supernotify`    | Push                | Announcement |
| `notify.alert`                                  | Push, announcement  | Announcement |

`notify.alert` is both a notify entity and an action, so it suits an integration that asks for either.

The `.*` switches off every other delivery for alerts, such as email, which would otherwise be sent as well if it's included by default. Leave it out to keep them. See [Why the `.*` is needed](rain_alert.md#why-the-is-needed).

!!! note
    A push to a phone that's switched off or out of signal doesn't count as failed. For Android phones, add [`tracking`](../configuration/deliveries.md#tracking) to `mobile_push` to fall back when the phone doesn't confirm it arrived.

## Variations

- Add more scenarios in the same way, each with its own `notify_entity`, for as many notify targets as you need.
- Announce with a script, or an Alexa transport, by changing the `speakers` delivery.
- Set a `priority` or sound for alerts in the scenario, as the [Rain Alert Recipe](rain_alert.md) does.
- To only change which *people* are notified, there's no need for a scenario, since every recipient already has its own [notify entity](../configuration/people.md#notify-entity).
