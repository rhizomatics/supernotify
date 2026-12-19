# RFC0020 - Pending notifications

| Raised | Status | Closed | Implementation |
|---|---|---|---|
| 2026-12-18 | Draft | | Prototype in [#416](https://github.com/rhizomatics/supernotify/pull/416), not merged |

By [orrious](https://github.com/orrious), for [Issue 401](https://github.com/rhizomatics/supernotify/issues/401). See also the prototype's [usage and automation example](https://github.com/rhizomatics/supernotify/blob/fcdb02795eebf803d7e11ddc5a6d334c75ea079a/docs/usage/pending.md).

>[Discussion Thread](https://github.com/rhizomatics/supernotify/discussions/417)

## Motivation

A delivery receipt tells us that a device received a message. A person may still need to hear it later, ask a shared satellite to read it or clear a light on another device. These operations should work even when delivery archiving is disabled.

## Proposal

Opt in per call to `supernotify.notify`. Each successful live send can create one active record keyed by a caller-supplied ID. Use the delivery ULID as its revision for Companion buttons and archive correlation. Replacing a record resets read state and expiry. An active ID belongs to one audience, either the household or a configured person.

| Operation | Result | Events |
| --- | --- | --- |
| First delivery | Pending, unread | created |
| Replacement delivery | Pending, unread | updated |
| First read | Pending, read | read |
| First read with automatic acknowledgment | Removed | read, acknowledged |
| Acknowledge, dismiss or expire | Removed | acknowledged, dismissed or expired |

Store current records with Home Assistant Store and schedule one timer for the earliest deadline. Restore on setup and expire overdue records. Terminal transitions remove active state and leave existing archive retention unchanged. Event subscribers can query the active set to recover after downtime. Physical presentation and automatic resolution belong to the subscriber or a Home Assistant automation.

## Access and compatibility

The built-in conversation agent, optional AI action tool, Companion buttons and service calls operate on the same audience-filtered records. Shared devices see household records by default. Local Assist commands may also include one person's records when Voice Match Speaker returns a unique, explicitly mapped label for that request. The mapping grants no Home Assistant account privileges. Private event payloads omit content. Bulk dismissal protects critical alerts. Existing senders need no changes. Delivery retries, snoozes and receipt tracking keep their existing meaning.

## Fork implementation

This prototype for issue 401 lets Supernotify own the inbox alongside its existing routing engine. A standalone inbox send skips the initial transport. A recipient list creates independently addressable copies. Acknowledgment can be temporary, with an override, a per-message default or the existing global default. The inbox stores resolved copies for 30 days. The sidebar and physical indicators subscribe to a content-free event and query current state. An optional redelivery consumes its timer before sending and keeps the resulting send ID for recipient-scoped acknowledgments. External controllers retain responsibility for presentation.

## Questions for review

* Should installations be able to restrict household dismissal further?
* Should the archive capture terminal outcomes in addition to retaining delivery history?
* Should high-volume deployments have a configurable maximum number of active records? Without an expiry, records persist until cleared.
