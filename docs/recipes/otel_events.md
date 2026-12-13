---
tags:
  - syslog
  - opentelemetry
  - otlp
  - logging
  - zero_yaml_config
  - remote_logger
  - events
title: OTEL Event Generation
description: Send all, or some, notification details to a remote log aggregation service
---
# Recipe - Generate OpenTelemetry (OTEL) Events from Archived Notifications

## Purpose

Debug issues with notifications by sending the archived notification details and traces to an OpenTelemetry logging (OTLP) aggregator.

Consolidate the notification events with Home Assistant's own system logs, so full context available for any issues - all without any YAML config if using [Remote Logger](https://remote-logger.rhizomatics.org.uk).

The archived notification has much more than just the message and action data - it has a full record of the decisions made about which transports to use, who gets the message, and any overrides that happened. It can be even more detailed if **Diagnostics** are switched on in Archive configuration, which is on by default for notifications that had errors in delivery.

![Archive Configuration - Diagnostics](../assets/images/archive_diagnostics_options.png)

## Implementation

### 1. Switch on event archiving

In the Supernotify integration's options, under *Configure → Archive*, turn on archiving and, in the *Event*
section, choose the outcomes to send as events. In this example not all notifications are sent, successful and
partial deliveries are ignored, so pick *No Delivery*, *Fallback Delivery* and *Error*.

See [Archiving](../configuration/archiving.md#event-generation) for the options, and for keeping the events out of
the recorder database.

### 2. Configure Remote Logger

Install the custom integration [Remote Logger](https://remote-logger.rhizomatics.org.uk) and set up OTLP with your log aggregator as the destination.

In the Home Assistant integration dialog, select custom event generation, and add `supernotification`.

![Remote Logger Subscription](../assets/images/remote_logger_sub.png)

### If you don't have a log aggregator

[OpenObserve](https://openobserve.ai) has a free, open source logging service that natively supports OTLP without the need for an ingestion tool like Vector or Fluentd, and will run in Docker. See *Remote Logger* for some example configurations. It is also available as a Home Assistant Community App using the [ha-addon-openobserve](https://github.com/Sm0by/ha-addon-openobserve) custom repository.

Many other logging ingestors, transformers, databases and more are available, too many to name.

## Variations

- *Remote Logger* makes it easy to also send off **Syslog** messages, if an OTLP aggregator not available.

- *Remote Logger* can also generate OTLP or Syslog events for any, or indeed all, Home Assistant events, so full log context available including service calls and even state changes.

The single most useful thing to do is selecting the **Home Assistant Core Activity** in Remote Logger. This gives you every service call, including all those made to Supernotify, and all the ones that Supernotify makes out to other integrations, with all the event data exactly as it was sent.

![Home Assistant Core Activity](../assets/images/debug_ha_events.png)
