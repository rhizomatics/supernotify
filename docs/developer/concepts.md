---
tags:
  - developer
  - envelope
  - transport
  - delivery
  - target
description: Technical Concepts for Supernotify
icon: material/lightbulb-outline
---
# Developer Concepts

These build on the user-facing [Concepts](../quick_start/advanced_concepts.md), describing how the pieces fit together inside the code. For the classes themselves, see [Classes](reference/classes/index.md) and the [Class Diagram](diagrams/class_diagram.md).

## How a Notification Flows

Each `supernotify.notify` action call goes through the same stages, driven by `SupernotifyEngine` and
`Notification`:

1. **Create** - the engine builds a `Notification` from the action call's message, title, target and `data`
2. **Pick scenarios** - occupancy is worked out, `ConditionVariables` built, and scenarios chosen from those
   named in `apply_scenarios` plus those whose `conditions` match, then narrowed by any `constrain_scenarios`.
   If `require_scenarios` is set and none are active, the notification is suppressed with `NO_SCENARIO`
3. **Select deliveries** - see [Delivery Selection](#delivery-selection). A global snooze suppresses the
   notification here with `SNOOZED`
4. **Apply scenarios** - media and action groups from the active scenarios are merged in
5. **Schedule** - deliveries run concurrently. Where a camera is configured, deliveries whose transport has
   the `SNAPSHOT_IMAGE` feature are deferred, so the image grab (and any PTZ movement) runs alongside
   the immediate deliveries, such as chimes and TTS
6. **Per delivery** - each delivery is checked for a disabled transport, a priority mismatch and failed
   delivery conditions; then targets are generated, split into [Envelopes](#envelope), each envelope is [checked for duplicates](#duplicate-detection), and finally handed to the transport
7. **Fallback** - if nothing was delivered, deliveries with `inclusion: fallback` are called when there was no error, and `inclusion: fallback_on_error` ones when a delivery failed
8. **Archive** - the notification, with its envelopes, goes to the
   [archive](../configuration/archiving.md)

For example, one notification sent to two people and a speaker becomes five envelopes across four deliveries:

```mermaid
flowchart LR
    A["🏠 Automation<br/>'Someone is at<br/>the front door'<br/>to Joe, Sue and<br/>the kitchen speaker"] --> S["⚙️ Supernotify"]
    S --> T["<b>① Target list</b><br/>👤 Joe - e-mail, phone app<br/>👤 Sue - phone app, mobile number<br/>🔊 Kitchen speaker"]
    T --> D

    subgraph D ["② Pick the deliveries to use"]
        D1["📧 E-mail"]
        D2["📱 Mobile app"]
        D3["💬 Text message"]
        D4["🔊 Alexa announce"]
        D5["🔔 Chime<br/>not needed this time"]
    end

    subgraph N ["③ Send to the targets each delivery can reach"]
        N1["📧 E-mail<br/>to Joe's inbox"]
        N2["📱 Push alert<br/>to Joe's phone"]
        N3["📱 Push alert<br/>to Sue's phone"]
        N4["💬 Text<br/>to Sue's mobile"]
        N5["🔊 Spoken announcement<br/>in the kitchen"]
    end

    D1 --> N1
    D2 --> N2
    D2 --> N3
    D3 --> N4
    D4 --> N5
    D5 -.-> N6["🔕 Nothing sent"]

    classDef skipped stroke-dasharray: 5 5,opacity:0.5
    class D5,N6 skipped
```

## Transport Adaptors

A regular Home Assistant Notify Group seems to allow multi-channel notifications, but each notify integration has different `data` (and `data` inside `data`!) structures and addressing, so in practice group notifications get cut down to the lowest common set of attributes, like just `message`.

Each Supernotify `Transport` class is an adaptor for one of these integrations. It prunes out attributes the integration can't accept, reshapes `data`, picks out the targets it can use, and applies transport-level defaults, so a single notification can go to many mutually incompatible platforms.

### Transport Features

Each transport declares what it can handle as `TransportFeature` flags: `MESSAGE`, `TITLE`, `IMAGES`, `VIDEO`, `LIVE_VIDEO`, `ACTIONS`, `TEMPLATE_FILE`, `SNAPSHOT_IMAGE`, `SPOKEN` and `SOUND`. These decide how content is trimmed for the transport, whether a delivery is deferred for an image grab, and whether a spoken form of the message is used for duplicate checking.

These are only defaults. `Delivery.supported_features` is what counts: `Transport.features_for()` can vary them by the delivery's action, as Generic does, and the delivery's own `features` option then switches any on or off. The `Envelope` leaves out the title, message or media of a feature switched off, and a transport that can show buttons gets them from `Envelope.buttons()`, which has none if `ACTIONS` is off.

A button press comes back as an event. `Transport.action_event()` gives the event type for a delivery, by default none, and the engine subscribes each transport's `on_action_event()` to those of its own deliveries. By default this handles Supernotify's own snooze and silence actions.

## Delivery Provenance and Auto-Configuration

At startup, each transport is checked with `Transport.is_viable()`, for example whether the integration it wraps is installed, and only viable transports build their standard deliveries. Once all configured and standard deliveries are known, any transport left with no deliveries at all is unloaded.

Every `Delivery` records where it came from, as `DeliveryProvenance`:

| Provenance         | Meaning                                                                                         |
| ------------------ | ----------------------------------------------------------------------------------------------- |
| `DEFAULT_STANDARD` | The auto-configured delivery with the same name as its transport, like `email`                  |
| `EXTRA_STANDARD`   | Other deliveries a transport creates for itself, like `alexa_devices_announce_all` or chime aliases |
| `CONFIG`           | Defined in the user's configuration, which overrides a standard delivery of the same name       |

`Transport.inclusion_mode` sets the `inclusion` of auto-configured deliveries. Most are `explicit`, only firing when asked for; the few that can sensibly fire on every notification, such as email, mobile push, SMS and Notify Entity, use `default`.

## Delivery Selection

A notification's deliveries are the union of:

- Deliveries enabled by active scenarios
- Deliveries with `inclusion: default` (unless the call uses fixed delivery selection)
- Deliveries enabled in the action call's `delivery` block
- Deliveries a recipient has enabled for themselves, which then only target that recipient

less any disabled by a scenario or the call. The action call wins where it re-enables a delivery a scenario disabled.

The result is ordered by each delivery's `selection_rank`: `FIRST`, then `ANY`, then `LAST` - with configured `LAST` deliveries ahead of auto-configured ones. This order matters for [Target Claiming](#target-claiming).

## Target Claiming

Targets are categorized when a `Target` is built, either automatically (e-mail, phone, entity, device, mobile app) or by a category prefix or mapping. Area, floor and label targets are resolved to entities, with groups expanded, before any delivery selects from them.

Each direct target is claimed once, by the first delivery in selection order that accepts its category, so the same e-mail address isn't sent by both plain `email` and `html_email`. A delivery's own `target` config is scoped only to it, so there `Delivery.reclassify_unqualified_target()` can claim values that didn't match any category for that delivery's transport.

What's left over is recorded in the archive:

- `uncategorized_targets` - couldn't be categorized, so were ignored
- `unassigned_targets` - were categorized, but no selected delivery took them

`target_select` and similar include/exclude options share one mechanism, `SelectionRule`, and data
filtering uses `DataFilter`.

## Envelope

An `Envelope` is a notification customized for one delivery:

- List of targets is filtered, for example only e-mail addresses for the SMTP integration
- Indirect targets, like `person.xxx`, are materialized into e-mail addresses, phone numbers and so on
- The `data` section may have been customized by the delivery definition, by a scenario or target specific data

A delivery can produce more than one envelope, for example where targets carry their own `data`, so each set of targets with uniquely crafted `data` get their own Envelope.
Envelopes don't appear in configuration; users only see them in an
[archived notification](../configuration/archiving.md), which keeps a list of *delivered* and *undelivered* envelopes.

## Duplicate Detection

Duplicate checking is done per envelope by `DupeChecker`, using a hash of the message and title (stripped of digits and punctuation, so timestamps and counters don't defeat it), the delivery name, the resolved targets and the camera or media URL. Hashes are kept in a short-lived cache, and the default policy treats a repeat as a duplicate only if an earlier copy had the same or higher priority. See
[Duplicate Detection](../configuration/dupe_detection.md) for the user settings.

## Suppression Reasons

When a delivery doesn't go out, the reason is recorded as a `SuppressionReason`. Each one is
either a *rule* - a configured condition that decided the delivery didn't apply right now, which
is exactly what was asked for and so is tracked as `skipped` only - or a genuine *miss*, where a
delivery that should have gone out couldn't, which also counts toward `missed` and can turn a
notification's outcome to `PARTIAL_DELIVERY`. `SuppressionReason.is_rule` is the source of truth
for which is which.

| Reason                | Cause                                                          | Rule or miss? |
| --------------------- | -------------------------------------------------------------- | -------------- |
| `SNOOZED`             | Snoozed or silenced                                            | Rule           |
| `DUPE`                | Duplicate of a recent notification                             | (own tracking) |
| `NO_SCENARIO`         | `require_scenarios` set, but none active                       | Rule           |
| `NO_ACTION`           | No action to call                                              | Miss           |
| `NO_TARGET`           | Transport requires a target, and none were resolved            | Miss - unless the delivery was only implicitly included (never asked for by call, scenario or recipient), in which case it's a routine non-event |
| `INVALID_ACTION_DATA` | Action call `data` failed validation                           | Miss           |
| `TRANSPORT_DISABLED`  | The delivery's transport is switched off                       | Rule           |
| `PRIORITY`            | Notification priority not in the delivery's `priority` list    | Rule           |
| `DELIVERY_CONDITION`  | The delivery's `conditions` didn't match                       | Rule           |
| `OCCUPANCY`           | The delivery's `occupancy` condition wasn't met                | Rule           |
| `NO_DELIVERY_SELECTED` | No delivery was selected at all - recorded for the notification, not a delivery, with `no_delivery_reason` saying why | Rule |
| `ERROR`               | Unexpected exception                                           | Miss           |
| `UNKNOWN`             | The transport declined without a specific reason               | Miss           |

When nothing is sent, the engine logs the reasons at `INFO` if each is a rule or `DUPE`, as that's what was
configured to happen, and as a warning otherwise.

`PRIORITY`, `DELIVERY_CONDITION` and `OCCUPANCY` are skipped entirely - not even checked - when
the action call set `delivery_selection: fixed`, since that's an explicit, no-rules-applied
request for exactly that delivery.

A delivery whose own `enabled` is `false`, or whose transport is switched off, never reaches
`SuppressionReason` at all - it's excluded before selection, the same as a delivery no rule
enabled, and never appears in the archived `deliveries` list. `delivery_provenance` is the place
to look for why a delivery wasn't even selected, as opposed to why a selected one didn't go out.

## Debug Trace

Each notification carries a `DebugTrace`, which records every stage of delivery selection (including which scenario, recipient, default or call enabled or disabled each delivery) and every step of target generation per delivery, as numbered stages like `100_delivery_default_fixed`. It's written to the archive when diagnostics are enabled, and is the first place to look when a notification went to the wrong place.
A summary of which source enabled each delivery is always archived as `delivery_provenance`.
