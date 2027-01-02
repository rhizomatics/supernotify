# RFC0020 - Pending notifications

| Raised | Status | Closed | Implementation |
|---|---|---|---|
| 2026-12-18 | Draft | | Prototype in [#416](https://github.com/rhizomatics/supernotify/pull/416), closed without merging |

By [orrious](https://github.com/orrious), for [Issue 401](https://github.com/rhizomatics/supernotify/issues/401). See also the prototype's [usage and automation example](https://github.com/rhizomatics/supernotify/blob/fcdb02795eebf803d7e11ddc5a6d334c75ea079a/docs/usage/pending.md).

>[Discussion Thread](https://github.com/rhizomatics/supernotify/discussions/417)

## Motivation

A delivery receipt tells us that a device received a message. A person may still need to hear it later, ask a shared satellite to read it or clear a light on another device. These operations should work even when delivery archiving is disabled.

## Proposal

Opt in per call to `supernotify.notify`. Each successful live send can create one active record, identified by the `notification_id` that Supernotify issues, and found by the caller's `tracker_id` and `tracker_device_id` where given. Use the delivery ULID as its revision for Companion buttons and archive correlation. Replacing a record resets read state and expiry. An active ID belongs to one audience, either the household or a configured person.

| Operation | Result | Events |
| --- | --- | --- |
| First delivery | Pending, unread | created |
| Replacement delivery | Pending, unread | updated |
| First read | Pending, read | read |
| First read with automatic acknowledgment | Removed | read, acknowledged |
| Acknowledge, dismiss or expire | Removed | acknowledged, dismissed or expired |

Store current records with Home Assistant Store and schedule one timer for the earliest deadline. Restore on setup and expire overdue records. Terminal transitions remove active state and pass the finished notification to the archive, once, where archiving is on (see [Decisions](#decisions)). Event subscribers can query the active set to recover after downtime. Physical presentation and automatic resolution belong to the subscriber or a Home Assistant automation.

## Access and compatibility

The built-in conversation agent, optional AI action tool, Companion buttons and service calls operate on the same audience-filtered records. Shared devices see household records by default. Local Assist commands may also include one person's records when Voice Match Speaker returns a unique, explicitly mapped label for that request. The mapping grants no Home Assistant account privileges. Private event payloads omit content. Bulk dismissal protects critical alerts. Existing senders need no changes. Delivery retries, snoozes and receipt tracking keep their existing meaning.

## Fork implementation

This prototype for issue 401 lets Supernotify own the inbox alongside its existing routing engine. A standalone inbox send skips the initial transport. A recipient list creates independently addressable copies. Acknowledgment can be temporary, with an override, a per-message default or the existing global default. The inbox stores resolved copies for 30 days. The sidebar and physical indicators subscribe to a content-free event and query current state. An optional redelivery consumes its timer before sending and keeps the resulting send ID for recipient-scoped acknowledgments. External controllers retain responsibility for presentation.

## Decisions

Agreed so far in the discussion and on the prototype. Where the proposal above differs, these stand until it's revised.

* 2026-12-19: Supernotify's own `notification_id` is always issued by Supernotify, never provided to it. The `notification_id` that the [persistent transport](../../transports/persistent.md) accepts in `extra_data` is a different one, Home Assistant's own, and isn't affected. `tracker_id` and `tracker_device_id` are the IDs a caller provides, for pending notifications as well as Live Activities. With no tracker given, Supernotify returns the `notification_id` for later calls. ([discussion](https://github.com/rhizomatics/supernotify/discussions/417#discussioncomment-20546815))
* 2026-12-19: Anyone can ask for their own pending notifications without being an administrator, which is an exception to [Principle 13](../design_principles.md). The text of a private one stays out of the lifecycle events. ([discussion](https://github.com/rhizomatics/supernotify/discussions/417#discussioncomment-20546016))
* 2026-12-19: Administrators aren't shut out of private notifications. `enquire_archive` and `enquire_last_notification` go on showing them everything, since Principle 13 trusts them completely, and the content is in plain text on disk anyway. ([discussion](https://github.com/rhizomatics/supernotify/discussions/417#discussioncomment-20546016))
* 2026-12-19: A shared speaker reads out household notifications only, by default, which needs no speaker recognition. ([discussion](https://github.com/rhizomatics/supernotify/discussions/417#discussioncomment-20546016))
* 2026-12-19: An inbox screen is optional, at least, not a sidebar panel for everyone. It may fit better in [Supernotify cards](https://github.com/lollox80/supernotify-cards). ([discussion](https://github.com/rhizomatics/supernotify/discussions/417#discussioncomment-20546020))
* 2026-12-21: A notification stays one notification for its whole lifecycle. Retries, redeliveries after a snooze and escalation steps are recorded on it as further delivery attempts, not as new notifications, since it's about reaching a person, not about each call to an integration. ([comment](https://github.com/rhizomatics/supernotify/pull/416#issuecomment-7927422712))
* 2026-12-21: Pending notifications and Live Activities share one holding area for in-flight notifications. Each passes to the archive once, when it's finished, so the archive stays immutable. Live Activities are then archived when they end, which replaces what [RFC0005](0005-supernotify-tracked-notifications.md) says about leaving them out: one entry at the end, still none for each update. ([comment](https://github.com/rhizomatics/supernotify/pull/416#issuecomment-7927422712))
* 2026-12-21: Escalation is left out of this RFC, except as future work that the data model should allow. ([comment](https://github.com/rhizomatics/supernotify/pull/416#issuecomment-7927422712))
* 2026-12-21: The work comes as separate PRs, in this order: pending state, actions and events; acknowledgment that clears other devices; Assist commands; reminders and redelivery; then the inbox screen, EchoMuse and speaker recognition, each separately. ([order](https://github.com/rhizomatics/supernotify/discussions/417#discussioncomment-20546020), [agreed](https://github.com/rhizomatics/supernotify/pull/416#issuecomment-7927422712))
* 2026-12-22: The holding area uses Home Assistant's Store for now, not SQLite through `aiosqlite`. Few notifications are likely to be in flight at once, and the Store is backed up with Home Assistant. ([comment](https://github.com/rhizomatics/supernotify/pull/416#issuecomment-7945738134)) Reopened on 2026-12-25, below.
* 2026-12-25: This RFC supersedes [RFC0005](0005-supernotify-tracked-notifications.md). Every notification ends up in the archive eventually, Live Activities included. A live activity is a single logical notification, and its interim updates, such as 5% and 10%, are part of it, not notifications of their own ([Principle 16](../design_principles.md)), so they aren't archived separately.
* 2026-12-25: SQLite is open for the holding area, on two conditions: it's backed up with Home Assistant, and its maintenance, such as vacuum and repair, is automatic, so users never need to do anything, however badly their server is treated. Until a design meets both, it's the Store. ([comment](https://github.com/rhizomatics/supernotify/pull/416#issuecomment-8067658126))
* 2026-12-25: The holding area's storage sits behind a small interface, so starting with the Store doesn't rule out changing it later. ([comment](https://github.com/rhizomatics/supernotify/pull/416#issuecomment-8067658126))
* 2026-12-25: A notification is pending whatever happens to its deliveries, including when they all fail or are snoozed, since that's when it matters most. Only a suppressed duplicate isn't. ([discussion](https://github.com/rhizomatics/supernotify/discussions/417#discussioncomment-20546013))
* 2026-12-25: An automation can close a personal notification by its ID, such as clearing Alice's laundry reminder when the washer door opens. It isn't given the content. ([discussion](https://github.com/rhizomatics/supernotify/discussions/417#discussioncomment-20546013))
* 2026-12-25: Acknowledging a household notification clears it everywhere, for everyone. Acknowledging a personal one clears only that person's copy, from their own devices. ([discussion](https://github.com/rhizomatics/supernotify/discussions/417#discussioncomment-20546011))
* 2026-12-25: EchoMuse is a separate integration that listens to the lifecycle events, not part of Supernotify's recipients. If the events turn out not to be enough for it, it becomes a transport instead. ([discussion](https://github.com/rhizomatics/supernotify/discussions/417#discussioncomment-20546020))
* 2026-12-25: Putting off a pending notification until later is an action of its own, called `defer`, not the existing `supernotify.snooze`, which stops notifications about something for a while. Its state is `deferred`, until `deferred_until`. Where this RFC says a pending notification is snoozed, it means this. ([discussion](https://github.com/rhizomatics/supernotify/discussions/417#discussioncomment-20737070))
* 2026-12-25: A personal notification for several people is one notification, with a state for each person. Each sees and clears only their own, and it goes to the archive once, when it's finished for all of them. ([discussion](https://github.com/rhizomatics/supernotify/discussions/417#discussioncomment-20737070))
* 2026-12-25: Listing pending notifications gives the number of delivery attempts and the last one for each. The full list of attempts comes only when reading one by its ID. ([discussion](https://github.com/rhizomatics/supernotify/discussions/417#discussioncomment-20737070))
* 2026-12-25: Dismissal and expiry clear a notification from devices, as acknowledging does. Deferring leaves what's already on them. ([discussion](https://github.com/rhizomatics/supernotify/discussions/417#discussioncomment-20737070))
* 2026-12-25: Pending state never stops a send. Sending again under the same `tracker_id` always goes out, and starts a new round for everyone it's for, including anyone who has already cleared their copy. Otherwise a repeating automation would be refused because one person had cleared theirs, and nobody would hear about it. ([comment](https://github.com/rhizomatics/supernotify/pull/416#issuecomment-8068383368), [confirmed](https://github.com/rhizomatics/supernotify/pull/416#issuecomment-8262765931))
* 2026-12-25: Anyone in the household can send a pending notification, as they can any other, so a script started from a dashboard works for everyone. It needs neither an administrator nor a service account. ([comment](https://github.com/rhizomatics/supernotify/pull/416#issuecomment-8068383368), [confirmed](https://github.com/rhizomatics/supernotify/pull/416#issuecomment-8262765931))
* 2026-12-25: Finished notifications go to the archive and follow its settings. There's no separate history with its own retention. ([comment](https://github.com/rhizomatics/supernotify/pull/416#issuecomment-8068383368))
* 2026-12-25: For AI agents, reading the text of notifications needs Diagnostic tools, as it does now. Action tools alone don't give it. This is only about the optional LLM tools: reading aloud through the built-in Assist sentences needs no AI. ([comment](https://github.com/rhizomatics/supernotify/pull/416#issuecomment-8068383368), [confirmed](https://github.com/rhizomatics/supernotify/pull/416#issuecomment-8262765931))
* 2026-12-25: Pending notifications have their own lookup of who is asking, and leave `person_id_for_user_id` as it is, since snoozing uses it too. If that stopped finding a recipient who is switched off, their "silence my notifications" would silence the whole household. ([comment](https://github.com/rhizomatics/supernotify/pull/416#issuecomment-8068383368))
* 2027-01-02: `supernotify.notify` can take a `tracker_id` and `tracker_device_id` without the notification becoming pending, which is asked for separately. A tracker only says which notification this is, so a transport that can update a message in place replaces the last one with the same tracker, such as a card on a TV, and any other ignores it. Callers like [Camera AutoNotify](https://camera-autonotify.rhizomatics.org.uk/) have an ID to give, but now only `mobile_push_notification_tag` to send it in, which means nothing outside Mobile Push. Nothing has to be stored for this, so it doesn't have to wait for the holding area. ([#488](https://github.com/rhizomatics/supernotify/pull/488))
* 2027-01-02: Sending again under the same tracker always goes out, whether or not it's pending, as agreed for pending notifications on 2026-12-25. Otherwise [duplicate detection](../../configuration/dupe_detection.md), which ignores digits, would drop "4 min remaining" soon after "5 min remaining". Changed below for one that isn't pending. ([#488](https://github.com/rhizomatics/supernotify/pull/488))
* 2027-01-02: Mobile Push doesn't use the tracker as its tag, at least to begin with, since phones would start replacing notifications they now keep. `mobile_push_notification_tag` still does that. ([#488](https://github.com/rhizomatics/supernotify/pull/488))
* 2027-01-02: A tracked notification skips duplicate detection only where it replaces the last one with the same tracker, which changes the decision above that it always goes out. Otherwise a caller giving each event its own tracker, such as [Camera AutoNotify](https://camera-autonotify.rhizomatics.org.uk/) for each review, would repeat alerts on phones and speakers that are now skipped. `force_resend` still sends everywhere. Sending a *pending* notification again always goes out, as agreed on 2026-12-25. ([#PRNUM](https://github.com/rhizomatics/supernotify/pull/PRNUM))

## Questions for review

* Can SQLite meet the two conditions above, and is it worth it for the few notifications in flight at once? Home Assistant's backup includes an integration's own database file, but copies it while it's in use, so Supernotify would need to pause writes with the `async_pre_backup` and `async_post_backup` hooks, as the recorder does. The design also needs to say what happens to a damaged file at startup.
* Should installations be able to restrict household dismissal further?
* Should high-volume deployments have a configurable maximum number of active records? Without an expiry, records persist until cleared.
