---
tags:
  - usage
  - assist
  - voice
description: Keep notifications available for Assist, Companion app buttons and automations until somebody clears them.
---
# Pending notifications

A washer finishes while you're outside. Your phone gets a push and a light in the kitchen comes on. Later, ask **“Read my notifications”** and then **“Clear the laundry notification”**. Everyone sharing that notification sees it clear.

## Open the inbox

Open **Supernotify** in the Home Assistant sidebar or visit `/supernotify-inbox`. The panel uses the signed-in user's Home Assistant session. It shows personal and household messages, plus snoozed messages with their return times. **History** lists acknowledged, dismissed and expired messages for 30 days. Delivery archiving has its own settings. Home Assistant stores the inbox in plaintext in `.storage/supernotify.pending`. Protect backups accordingly.

## Send a reminder

As an administrator or from a system automation, use **Supernotify → Notify** and expand **Pending notifications**, or use this action in the washer automation.

```yaml
action: supernotify.notify
data:
  notification_id: laundry_finished
  title: Laundry
  message: The washing machine has finished.
  persistent: true
  pending_for: household
  clear_on_read: false
  expires_in: "04:00:00"
  mobile_ack: true
  default_snooze: "00:15:00"
```

* Choose a stable `notification_id` and a short, distinct title. Reusing the ID replaces the active message, resets its read flag and starts a fresh expiry period. Use different IDs for independent reminders.
* A reminder becomes pending after at least one successful live delivery. The usual routing, snooze and duplicate checks still apply. A simulation, suppressed duplicate or failed delivery leaves pending state unchanged. Use `force_resend: true` to send identical text again within the duplicate window.
* Omit `expires_in` to wait indefinitely. Supernotify stores the message, audience, read flag and deadline in Home Assistant storage. Restarting preserves the deadline. Overdue items expire on load.
* Set `clear_on_read: true` to acknowledge when a read response is generated. Assist cannot confirm that someone heard the audio. Leave this off for reminders that need explicit confirmation.
* For a Companion app push, `mobile_ack: true` adds **Acknowledge**, **Acknowledge & snooze** and **Dismiss**. Leave room for three buttons within the phone's action limit. Old buttons cannot clear a replacement. Swiping away a push does not dismiss the pending item.
* Existing archive settings control delivery history. Clearing a reminder leaves archived deliveries intact, with `pending_id` linking each delivery to its reminder. The archive and Home Assistant's own persistent notification panel have separate retention and dismissal controls.

To create a message without an initial delivery, use `inbox_only: true`. This implies persistence, needs no delivery configuration and generates a stable ID if omitted. The response contains `pending_id` and the current revision in `id`. Simulations leave the inbox unchanged.

```yaml
action: supernotify.notify
data:
  inbox_only: true
  notification_id: library
  pending_for: household
  title: Library
  message: Your book is ready.
  default_snooze: "00:10:00"
```

## Choose who can read and clear it

An untargeted reminder defaults to `household`. Any household request can read or clear it. For explicit delivery targets, supply `pending_for` to choose the audience deliberately.

Use `pending_for: person.alice` for a configured person. Link their Home Assistant user for account-based access. Without an explicit target this also targets Alice. An explicit delivery target controls initial delivery independently. Check your routing, especially for shared speakers. A list such as `pending_for: [person.alice, person.bob]` gives each person an independent copy. Each can snooze, read or acknowledge their own copy. One household message has one shared state. Use a new ID to change the audience or to send again to a group after some recipients have resolved their copies.

Personal reminders are visible to the matching user. Requests without a matching user, including unattended automations, see household items only. Assist requests with a satellite or device ID ignore the device account for pending notifications. They see household items unless you configure speaker matching below. Avoid connecting a shared client that omits device identity using a personal account. Personal titles and messages are omitted from lifecycle events. IDs and recipient entity IDs remain visible, so keep sensitive information out of IDs. Home Assistant administrators, traces, delivery channels and storage may still have access to the original content.

## Personal reminders on shared speakers

For a Dot used by several people, Supernotify can ask [Voice Match Speaker](https://github.com/dcshoes23/ha-voice-match-speaker) who spoke **this sentence**. The mapping belongs to the person and works across satellites.

1. Enroll each voice in Wyoming Voice Match and enable `TAG_SPEAKER=true`. Keep Whisper downstream. The standard proxy works without a pairing key.
2. Install a version of Voice Match Speaker that supports Home Assistant’s built-in conversation agent. Select your Wyoming STT source and **Home Assistant (built-in)**.
3. Select Voice Match Speaker for speech-to-text on the assistant used by the Dots. Keep **Home Assistant** as the conversation agent and enable **Built-in agent sentences** in Supernotify. No additional LLM is required.
4. Edit the Supernotify recipient for `person.alice`. Set **Voice Match Speaker** to the exact, case-sensitive enrolled label, for example `alice_office`. Clear the field to opt out. The equivalent recipient entry for YAML import is

    ```yaml
    recipients:
      - person: person.alice
        voice_match_speaker: alice_office
    ```

5. Send a test reminder using the action below. Ask “Do I have any notifications?” and “Read my notifications” from two Dots. Try another speaker before saying “Clear the library notification”.

    ```yaml
    action: supernotify.notify
    data:
      persistent: true
      notification_id: alice_library
      pending_for: person.alice
      title: Library
      message: Your library book is ready.
    ```

A unique match includes household reminders and that person's reminders, even for a person without a login. **Clear my notifications** clears both groups for everyone who can see those items, except critical alerts. An unknown, ambiguous, missing or disabled mapping gives household access only. A proxy configured to reject unknown speakers can stop the request before Assist runs.

Voice recognition can make mistakes or accept recordings. Anyone nearby can hear the response. Use this only for reminders suitable for the room. Supernotify never uses a spoken name or an AI-supplied identity to select a personal inbox. This mapping applies to built-in pending commands and the last notification check. It leaves AI tools, account-based actions, delivery routing and snoozes unchanged.

## Private EchoMuse indicators

Open **Supernotify → Recipients**, edit a person and expand **EchoMuse — Private indicators**.
Choose a controller from the searchable list, select **All Dots** or one or
more named Dots, then choose **Private notification color** and save.
Remove a Dot from the selection to stop showing the color there. Choose
**Disabled** to remove the link. Each recipient can have a different color.

This optional section appears when Home Assistant has an EchoMuse controller
registered through ESPHome. Use a controller supporting the private ring
action. Individual Dots must be registered at the same host as the controller.
All Dots also includes compatible Dots that join later. Bluetooth proxies
are excluded.

Only pending personal messages light the selected Dots. Multiple messages
for one person keep the color active until none are pending. Snoozed copies
return at their due time. A read message stays visible until acknowledged
unless it has `clear_on_read: true`. Household notifications remain separate.
Supernotify sends the priority, recipient color and Dot destinations.
EchoMuse maps Critical, High, Medium, Low and Minimum to the corresponding
editable notifications. Enable **Override recipient color** on a notification
to use its own colors for both phases. Equal ranks rotate. Higher ranks take
precedence. Anyone nearby can see the light and hear any enabled cues.
A Critical notification can sound an alarm. Older controllers receive
color-only indicators. No names or message contents are transmitted.
Voice Match Speaker is configured separately for reading private messages.

## Ask Assist

Enable **Built-in agent sentences** in [Assist settings](assist.md). English and Italian work locally. In English, “Check my notification” and “Check my notifications” both count active messages without marking them read or acknowledging them.

| English | Italian | Result |
| --- | --- | --- |
| Do I have any notifications? | Quante notifiche ho? | Counts visible items, including read ones |
| Read my notifications | Leggi le mie notifiche | Reads highest priority first, oldest first within a priority |
| Read my critical notifications | Leggi le notifiche critiche | Reads only critical items |
| Repeat the last notification | Ripeti l'ultima notifica | Uses the existing last delivery command |
| Clear the laundry notification | Cancella la notifica bucato | Dismisses one exact title or ID, with underscores spoken as spaces |
| Acknowledge the laundry notification | Conferma la notifica bucato | Confirms receipt and removes the item |
| Snooze the laundry notification | Posticipa la notifica bucato | Acknowledges temporarily using its default |
| Snooze the laundry notification for ten minutes | Posticipa la notifica bucato per dieci minuti | Overrides the default once |
| Read household notifications | Leggi le notifiche di casa | Reads shared messages only |
| Clear household notifications | Cancella le notifiche di casa | Clears shared non-critical messages |
| Clear my notifications | Cancella le mie notifiche | Dismisses visible non-critical items |

A name that matches multiple reminders clears none. Use a unique title or speak the ID. To clear a critical alert, name it explicitly. For AI agents, **Action tools** enables `supernotify__pending` with `list`, `read`, `acknowledge`, `snooze` (optional `minutes`), `dismiss` and `dismiss_all`. The agent can receive message content. Use a trusted provider.

## Acknowledge now or snooze

**Acknowledge** closes the message. **Acknowledge & snooze** records the acknowledgment time and temporarily removes the message from active counts, Assist and indicators. Choose **Default** in the sidebar or tap the phone's snooze button to use the notification's `default_snooze`. When omitted, Supernotify uses the configured `snooze_time` (one hour by default). Enter minutes in the sidebar to override it once. While a message is snoozed, mark-read requests leave it untouched, even with `clear_on_read` enabled. Expiry still wins if it comes first.

```yaml
action: supernotify.acknowledge_notification
data:
  notification_id: library
  snooze: true
```

For a 20-minute override, replace `snooze: true` with `snooze_for: "00:20:00"`. A duration implies snooze and can range from one second to 365 days. Omit both fields for permanent acknowledgment. Pass the optional current `revision` from the query to protect against stale actions.

A signed-in delivery client can instead call `supernotify.acknowledge` with the generated **send ID** from the initial delivery or a reminder. It takes the same two snooze fields. The caller must have access to the current copy. A supplied person label cannot grant access. The transport event is still emitted for unmatched IDs and unsigned calls. Use inbox events to drive indicators.

## Optional redelivery

Snoozing always schedules a return to the inbox. To also send an external reminder, set `reminder_delivery` to an enabled delivery name. To schedule a first reminder without waiting for a snooze, add `remind_in` before expiry.

```yaml
action: supernotify.notify
data:
  persistent: true
  notification_id: alice_library
  pending_for: person.alice
  message: Your book is ready.
  delivery: [office_mail]
  reminder_delivery: office_mail
  remind_in: "00:30:00"
  default_snooze: "00:10:00"
```

For a routed send the chosen reminder delivery must have succeeded initially. An inbox-only send can name an enabled route for a later reminder. Check the route and its fallbacks before use. The reminder keeps the original priority and uses fixed selection, the person target when present, and generic text “A message is waiting.” It supplies `instance_id` in delivery data. It creates no additional inbox item.

Snoozing replaces the current timer. Manual resume cancels the timer and returns the message silently. Replacement, dismissal, permanent acknowledgment or expiry cancels outstanding timers. A dispatched call cannot be recalled. After restart an overdue reminder runs once if still applicable. The stored result records `sent`, `failed` or `unconfirmed`. A send records a service outcome, without proof of receipt. Interrupted attempts are not automatically retried.

## Manage reminders from automations

| Action | Input | Response |
| --- | --- | --- |
| `supernotify.get_pending_notifications` | Optional `priority` and `include_snoozed` | `count` and `notifications`, without marking them read |
| `supernotify.mark_notification_read` | `notification_id` | Marks read and applies the clear-on-read setting |
| `supernotify.acknowledge_notification` | `notification_id`, optional `snooze` or `snooze_for` | Resolves or snoozes the item |
| `supernotify.snooze_notification` | `notification_id`, optional `snooze_for` | Acknowledges temporarily |
| `supernotify.resume_notification` | `notification_id` | Ends a snooze early |
| `supernotify.get_notification_history` | None | Returns visible resolved messages |
| `supernotify.dismiss_notification` | `notification_id` | Removes the item without confirming receipt |
| `supernotify.dismiss_all_notifications` | None | Removes active non-critical items, preserving snoozed items |

Use a response variable for the query. The other actions optionally return the number matched as `count`. For example, resolve a reminder when the washer door opens.

```yaml
action: supernotify.dismiss_notification
data:
  notification_id: laundry_finished
```

## Drive an EchoMuse ring through ESPHome

EchoMuse owns the patterns, priority and sound. Supernotify owns the inbox. This automation reconciles the generic ring switch against **all** active household messages, including read messages awaiting acknowledgment. It recovers on startup and when the controller comes back online. Confirm the switch name and pick a quiet pattern before testing. The generic switch can sound an alarm if the controller default is Critical.

```yaml
alias: EchoMuse household inbox
mode: restart
trace:
  stored_traces: 0
triggers:
  - trigger: event
    event_type: supernotify_inbox_changed
  - trigger: homeassistant
    event: start
  - trigger: state
    entity_id: switch.echomuse_controller_notification_ring
    from: "unavailable"
    to: ["on", "off"]
actions:
  - delay: "00:00:01"
  - action: supernotify.get_pending_notifications
    response_variable: inbox
  - variables:
      desired: "{{ 'on' if inbox.notifications | selectattr('person', 'none') | list | count else 'off' }}"
  - condition: template
    value_template: >-
      {{ states('switch.echomuse_controller_notification_ring') in ['on', 'off']
         and not is_state('switch.echomuse_controller_notification_ring', desired) }}
  - action: "switch.turn_{{ desired }}"
    target:
      entity_id: switch.echomuse_controller_notification_ring
```

`supernotify_inbox_changed` carries no message data. Query again on each event. Detailed lifecycle events use `supernotify_notification_` followed by `created`, `updated`, `read`, `snoozed`, `resumed`, `reminder_due`, `reminder_result`, `acknowledged`, `dismissed` or `expired`. Private message bodies and titles are omitted.

## Managed EchoMuse private indicators

Use the EchoMuse Controller device in Home Assistant’s ESPHome integration.
Supernotify calls the managed profiles and active actions directly with
source `supernotify`. There is no second pairing or notification API key.
Use a controller build that exposes source and profiles or active fields.
Older actions with a packet field are incompatible. Source names separate
requests by convention. Keep the controller on a trusted network.

Under Recipients → EchoMuse — Private indicators select the controller and
All Dots or individual Dots. Set an optional color and pending motion, ring
cycle, sound, volume and sound frequency. Inherited values follow the five
EchoMuse priorities. A priority can enforce its own color. Flash cycles
are limited to 800–1800 ms. A steady red ring is reserved for microphone mute.

Supernotify registers each recipient's display label and choices, then
renews opaque references for pending copies every 40 seconds. Leases expire
after 120 seconds. Acknowledgment, snooze, dismissal and expiry remove
the corresponding reference. Clearing an indicator in EchoMuse leaves the
message in the inbox. No notification body is sent to EchoMuse.
