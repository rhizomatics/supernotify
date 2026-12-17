---
tags:
  - mqtt
  - recipe
  - siren
  - sounder
title: Trigger MQTT Device for Notification
description: Send out notification from Home Assistant to MQTT topics using Supernotify
---
# Recipe - Notify to an MQTT Device

## Purpose

Notify by publishing to an MQTT topic, for example a siren that doesn't support the *Siren* integration.

## Implementation

Uses the [MQTT Transport Adaptor](../transports/mqtt.md).

## Example Configuration

```yaml
delivery:
  downstairs_siren:
      transport: mqtt
      inclusion: scenario
      priority:
        - critical
      target: topic:zigbee2mqtt/Downstairs Siren/set
      target_usage: fixed
      data:
        payload:
          warning:
            duration: 30
            mode: emergency
            level: low
            strobe: true
            strobe_duty_cycle: 10
            strobe_level: very_high
```
