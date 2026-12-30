---
tags:
  - housekeeping
  - action
  - debugging
  - service
  - administration
description: Actions ( aka services ) exposed by Supernotify for administration, debugging or plain curiosity
icon: material/play-box-outline
---
# Actions

!!! note
Until 2025, *Actions* were known as **Services** in Home Assistant, and that is still commonly used. In this documentation, the new term 'Action' is always used. To avoid ambiguity, when the quite different actions in Actionable Notifications are referred to, it is always as "Mobile Actions"

Most of the actions are also usable via [Supernotify Cards](https://github.com/lollox80/supernotify-cards) which provides a rich UI for them.

## Available Actions

To use any of these, prefix with `supernotify.`. Try them out via [Tools](https://www.home-assistant.io/docs/tools/dev-tools/)

| Action                         | Description                                                                                                          |
|--------------------------------|----------------------------------------------------------------------------------------------------------------------|
| `notify`                         | The best way to send a notification. The UI has much more help on choosing options than calling `notify.supernotify` |
| `acknowledge` | Publish an acknowledgement for one Supernotify send. |
| `enquire_active_scenarios`       | Compute all the scenario conditions and list which apply right now                                                   |
| `enquire_archive`                | Search the archived notifications by date or status |
| `enquire_configuration`          | Retrieve the current config as YAML, merging any advanced YAML config with the Home Assistant UI managed config |
| `enquire_deliveries_by_scenario` | List the deliveries which will be used per configured scenario                                                       |
| `enquire_last_notification`      | Show the details, including debug info, for the last handled notification                                            |
| `enquire_implicit_deliveries`   | List all the configured default delivieries                                                                          |
| `enquire_occupancy`              | List all the recipients by whether in or out                                                                         |
| `enquire_scenarios`              | List all the configured scenarios                                                                                    |
| `enquire_snoozes`                | List all the active snoozes                                                                                          |
| `refresh_entities`               | Re-publish the current state of every SuperNotify entity                                                             |
| `reload`                         | Reload all the supernotify config yaml and restart the component with the fresh config                               |
| `reset_overrides`                | Put scenarios, recipients, deliveries and transports switched on or off back as configured, or only one `kind`       |
| `purge_archive`                  | Force the archive housekeeping to run immediately and remove old notification records                                |
| `purge_media`                    | Force the media storage housekeeping to run immediately and remove old media                                         |
| `snooze`                         | Snooze notifications for some minutes, see [Snoozing](snoozing.md#snoozing-from-a-script-or-dashboard)               |
| `silence`                        | Silence notifications until they are unsnoozed                                                                       |
| `unsnooze`                       | Remove a snooze or silence                                                                                           |
| `clear_snoozes`                  | Clear all active snoozes                                                                                             |
| `live_start`                     | Open a live activity on phones, see [Live Activities](live_activities.md)                                            |
| `live_update`                    | Update a live activity in place, quietly                                                                             |
| `live_end`                       | Show a live activity's final message, then close it                                                                  |
| `live_status`                    | What Supernotify holds for live activities under way or recently closed                                              |

!!! note "Administrators only"
    `enquire_configuration`, `enquire_archive`, `enquire_last_notification`, `reload`, `reset_overrides`,
    `purge_archive`, `purge_media` and `clear_snoozes` can only be called by an administrator, or by an
    automation or script. Home Assistant otherwise lets any user call any action, and these give back
    configuration and the content of notifications, or remove things. Passwords, tokens and API keys are
    left out of what they give back.

The same reset as `reset_overrides` with no `kind` is also available as the **Reset overrides**
button (`button.supernotify_reset_overrides`) on the SuperNotify device.

### Counts per day from the archive

`enquire_archive` with `verbosity: daily` gives totals for each local day instead of the notifications
themselves, for usage charts or a template sensor. Every notification in the range is counted unless a `limit`
is given, so a month is a few kilobytes however busy it was. Without a `limit`, each archive file is read
once and what the totals need of it is kept in memory, so asking again only reads the notifications archived
since; files removed by `purge_archive` drop out on the next ask.

```yaml
action: supernotify.enquire_archive
data:
  verbosity: daily
  period: last_month
```

```yaml
days:
  - date: "2026-10-04"            # local date, oldest first
    count: 121
    outcome: {success: 58, partial_delivery: 55, dupe: 6, no_delivery: 2}
    priority: {medium: 98, low: 23}
    hour: [3, 1, 0, 0, 0, 0, 2, 5, 9, 11, 8, 7, 9, 12, 10, 6, 5, 4, 3, 2, 1, 2, 1, 1]   # local hour
    deliveries:                   # in how many notifications each delivery sent or failed
      mobile_push: {success: 80, failed: 0}
      alexa_announce: {success: 41, failed: 1}
    scenarios: {afternoon: 40, evening: 22, multi_home: 101}
count: 3100
```

### Lighter lists from the archive

`priority` keeps only notifications with one of the given priorities, across the whole range - the filter
applies before `limit`. With `verbosity: summary`, each notification carries `missed`, the number of deliveries
that were asked for but could not go out (why a notification with no failure is a `partial_delivery`).
A summary leaves out `delivery_provenance`, why each delivery was enabled or disabled, which would be about half
of it: list many notifications as summaries, then read one with `id` at `standard` or `full` to see it.

```yaml
action: supernotify.enquire_archive
data:
  priority: [critical, high]
  period: last_month
  limit: 500
  verbosity: summary
```


## Acknowledging a notification

Each send has one generated ID. The notify action returns it as `id` and the
`supernotify_notification` event carries it as `notification_id`. To pass
it to a receiving action, use a delivery template in Supernotify configuration.
For example, a Generic delivery whose action accepts a notification ID can use:

```yaml
data:
  notification_id: "{{ notification_id }}"
```

Configure this on each delivery that needs the ID. Existing payloads stay
unchanged. The receiving action must accept the field. For a mobile action
group, use `action_template: "ACK_{{ notification_id }}"` and have a Home
Assistant automation validate the button event and call the following action
with the ID after the prefix. A button press alone does not call it.

```yaml
action: supernotify.acknowledge
data:
  notification_id: "01MA0AEEWJ0XBSGKAAPAZKRJ59"
  person: person.alice
  source: mobile_app
```

Each valid call fires `supernotify_acknowledged` with the ID and any supplied
`person` and `source`, preserving the action's Home Assistant context.
The ID must be a Supernotify ULID. A signed-in caller can resolve a matching
[pending notification](pending.md) or temporarily acknowledge it with
`snooze: true` or `snooze_for: "00:15:00"`. The latter overrides the duration
once. For snoozes, the event carries `snooze: true` and any supplied override
in seconds. A transport event alone is insufficient evidence of resolution.

Consumers should match outstanding IDs, verify the caller and ignore repeated
acknowledgements before acting. The optional fields are caller-provided labels.
A user ID, when available, comes from the event context. Automations may have
no user ID. Device receipt tracking remains independent.
