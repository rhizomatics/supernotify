---
tags:
  - recipe
  - tv
  - doorbell
  - camera
  - appliances
  - notify_entity
  - generic
  - zero_yaml_config
title: TV Alerts and Live Doorbell Video with Herald
description: Route Supernotify alerts to Android TV, Google TV, Fire TV, Samsung Tizen and LG webOS with Herald using the notify_entity and generic transports
---
# Recipe - TV Alerts and Live Doorbell Video with Herald

## Purpose

Show Home Assistant notifications, appliance updates and live doorbell cameras over whatever is playing on your TV without pausing your show or switching HDMI inputs, using [Herald](https://github.com/iwinties/herald) as a Supernotify delivery.

Herald exposes a standard Home Assistant `notify.<tv>` entity (for example `notify.living_room_tv`) alongside rich actions such as `herald.show_card`, `herald.clear_card` and `herald.set_chip`. That gives you two ways to connect Supernotify depending on how much control you want:

1. **Zero-config text alerts (`notify_entity`):** Works out of the box with no extra Supernotify delivery YAML, including area, floor, label and group targets.
2. **Styled cards, live cameras and in-place updates (`generic` → `herald.show_card`):** Adds placement, chime sound, live camera video, and card `id` replacement so repeated alerts update in place instead of stacking.

## Prerequisites

- [Herald](https://github.com/iwinties/herald) installed on your TV (Android TV 8+, Google TV, Fire TV Fire OS 7/8, or the Samsung Tizen / LG webOS preview receivers) and paired in Home Assistant via HACS or Marketplace.
- Your paired TV's notify entity (check **Settings → Devices & services → Herald**, e.g. `notify.living_room_tv`).

## Implementation

### Option 1 - Basic TV Alerts with Zero Configuration (`notify_entity`)

Because Herald registers a standard Home Assistant `notify` entity, Supernotify's built-in [`notify_entity`](../transports/notify_entity.md) transport can send text alerts straight away:

```yaml title="Zero-Config TV Alert"
action: supernotify.notify
data:
  title: Laundry
  message: Washing machine cycle finished
  target:
    - notify.living_room_tv
```

You can also target TVs by area, floor or label (for example, label all of your Herald notify entities `tv_alerts`):

```yaml title="Target TVs by Label"
action: supernotify.notify
data:
  title: Front gate
  message: Gate left open for 10 minutes
  target:
    label_id: tv_alerts
```

### Option 2 - Styled Cards and Live Doorbell Video (`generic`)

To set card placement, chime sound, card replacement IDs or live camera video, configure a [`generic`](../transports/generic.md) delivery calling `herald.show_card`.

Because `herald.show_card` expects the TV entity inside `data.entity_id` (rather than as a service `target`), set `entity_id` under the delivery's `data:` block. Supernotify's schema coercion automatically drops unused `target` keys before calling Herald.

```yaml title="Supernotify Config Snippet"
delivery:
  herald_living_room:
    transport: generic
    action: herald.show_card
    data:
      entity_id: notify.living_room_tv
      style:
        placement: top_right
        duration: 20
        sound: chime
```

Now any automation can combine phone snapshots (`mobile_push`) with a live TV camera popup (`herald_living_room`) in one `supernotify.notify` call:

```yaml title="Doorbell Automation (Phone Snapshot + Live TV Video)"
alias: Someone at the door
triggers:
  - trigger: state
    entity_id: binary_sensor.front_doorbell
    to: "on"
actions:
  - action: supernotify.notify
    data:
      title: Front door
      message: Someone is at the front door
      media:
        camera_entity_id: camera.porch
      delivery:
        mobile_push: {}
        herald_living_room:
          data:
            id: front_door
            video:
              camera: camera.porch
              muted: true
            style:
              duration: 30
```

Passing `id: front_door` means a second ring updates the open camera card in place instead of stacking duplicates.

## Variations

### Replaceable Appliance Alerts and Auto-Clear

For long-running appliances (washing machine, dishwasher, dryer), reuse a fixed `id` under `herald_living_room` so status updates replace the previous TV card:

```yaml title="Appliance Update Card"
action: supernotify.notify
data:
  title: Washer
  message: Spin cycle (5 min remaining)
  delivery:
    herald_living_room:
      data:
        id: washer_cycle
        style:
          duration: 15
```

If you want a persistent corner status chip with a live countdown while a cycle runs, pair that with `herald.set_chip` and clear it with `herald.clear_chip` when the door opens. To dismiss an open card early from Supernotify, add a second generic delivery calling `herald.clear_card`:

```yaml title="Optional Clear Delivery"
delivery:
  herald_clear_living_room:
    transport: generic
    action: herald.clear_card
    data:
      entity_id: notify.living_room_tv
```

### Quiet TV Alerts Only When Someone Is Watching

Combine Supernotify's delivery conditions with Herald's `media_player.<tv>` entity (or TV power sensor) so TV cards only fire when the TV is actually on:

```yaml title="Conditioned TV Delivery"
delivery:
  herald_living_room:
    transport: generic
    action: herald.show_card
    data:
      entity_id: notify.living_room_tv
      style:
        placement: top_right
        duration: 15
    conditions:
      - condition: not
        conditions:
          - condition: state
            entity_id: media_player.living_room_tv
            state:
              - "off"
              - unavailable
```

## Notes for AutoNotify (Camera and Appliance Packages)

- **Appliance AutoNotify:** Works directly with either `notify_entity` (text updates) or a `generic` delivery pointed at `herald.show_card` (styled cards).
- **Camera AutoNotify:** Because Supernotify's `generic` transport currently forwards `envelope.data` (and resolves `envelope.media` only for `notify` / `hass_agent` actions), Camera AutoNotify passes `media.camera_entity_id` to phones automatically while a `generic` `herald.show_card` delivery needs `video: {camera: ...}` in `delivery.<name>.data` (as shown in the doorbell example above) until native media mapping is added.
