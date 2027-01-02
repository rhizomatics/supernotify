---
icon: material/road-variant
description: Future plans and ideas for Supernotify
---

# Roadmap

See also [Principles](../developer/design_principles.md) for what guides development.

## Feedback

[Github Discussion #202](https://github.com/rhizomatics/supernotify/discussions/202)

## Rolling Architecture Review

Reviews of shared functionality and per transport, see [schedule](../developer/rolling_review.md)

## Home Assistant Version Compatibility

When the following versions fall out of the 6-month ago window for testing, here are the changes to make

### 2026.2 - DONE

Remove Py3.13 compatibility - testing dropped with the 2026.10 release, code workarounds such as `RecipientNotifyEntity` left for a cooling off period. Pillow >=12.1 (`get_flattened_data`) is done.

Still left for Py3.13: the Python 3.13 repair (`repairs.py`) and the Py3.13 compatibility import of `LLMTools` in `llm.py`

### 2026.8

Switch from `voluptuous` to `probatio`

### 2026.10

Test only with Home Assistant's own `pytest-home-assistant` package, which replaces `pytest-homeassistant-custom-component` from 2026.11 and is only published for 2026.11 on. The development dependencies and `uv.lock` already use it (December 2026); what's left is to drop `tests/components/supernotify/ha_testing.py` and the matching fallback in `conftest.py`, importing from `pytest_homeassistant` directly, and the CI pin step's install of the old package for older releases. The `serialize_form` test helper can then use `probatio` alone, and `conftest.py`'s `hass_config_dir` no longer needs to allow for a packaged `testing_config`

## Other Migration Cleanup

### v1.9.0 - Jan 2nd 2026

- Delivery
  - `target_include_re`
  - `data_keys_include_re`
  - `data_keys_exclude_re`
- Transport
  - `device_discovery`
  - `device_domain"
  - `device_model_include`
  - `device_model_exclude`

### v2.5.0
- Delivery
  - `selection`

## Notification Features

### Quick Selectors

Minimize need of scenarios and conditional logic.
[RFC0007](../developer/rfcs/0007-selectors.md)

### Presets and Groups

UI-only alternatives to scenarios and deliveries, for people who never write YAML, worked through in [discussion #355](https://github.com/rhizomatics/supernotify/discussions/355). They're designed together: [RFC0017 - Archive as Transport](../developer/rfcs/0017-archive-as-transport.md), [RFC0008 - Target Groups](../developer/rfcs/0008-target_groups.md) and [RFC0014 - Presets](../developer/rfcs/0014-presets.md). [RFC0016 - AutoNotify](../developer/rfcs/0016-autonotify.md) is then mostly packaging.

- **Groups**: a named list of mixed targets, set up in the UI and exposed as a notify entity, expanded early in the pipeline. A group is only a list. Fixed targets, ranks and merging belong to whatever applies the group. A generated group holds the implicitly added recipients, used only when nothing in the call, or its presets gives a target.
- **Presets**: canned parts of a `supernotify.notify` call, named in a `preset` field where `apply_scenarios` is used today, such as a `technical_info` preset for restart notices. One level, with no nesting, and several allowed in one call. Transports are the base, with their *Delivery Defaults*. Each transport added to a preset is its own entry, set to force on, force off, or change only if something else selected it ([Principle 14](../developer/design_principles.md)).
    - There are no generated per-transport presets. The generated `alexa_devices_announce_all`, `alexa_devices_speak_all` and `chime_siren_all` deliveries stay as they are, and so do implicit deliveries.
- **Scenario helpers**, in place of the rules once planned here: scenarios made in the UI, from a separate integration that can change any action. A scenario can use presets, and presets work without it. [RFC0022 - Scenario Helpers](../developer/rfcs/0022-scenario-helpers.md), still a draft
- **Combining them**: whole entries, never merged inside them ([Principle 15](../developer/design_principles.md)). Anything finer stays with Scenarios and Deliveries in YAML.

### Live Notifications - DONE

Supernotify owns the start, update, end and close of a Live Activity or Live Update, through four actions: `live_start`, `live_update`, `live_end` and `live_status`. Updates and ends go only to the devices the start reached, send no standard notification and aren't archived, and Supernotify closes any activity a caller leaves open. Its later phases are under [Notification Lifecycle](#notification-lifecycle).
[RFC0005](../developer/rfcs/0005-supernotify-tracked-notifications.md)

Related and still open: acknowledging a notification once and clearing it on every delivery that sent it ([#254](https://github.com/rhizomatics/supernotify/issues/254)).

### Notification Lifecycle

One lifecycle for everything Supernotify has sent and is still following up, worked through in [discussion #417](https://github.com/rhizomatics/supernotify/discussions/417) and [RFC0020 - Pending Notifications](../developer/rfcs/0020-pending-notifications.md) ([Principles 16 and 19](../developer/design_principles.md)).

- **Holding area**: one store for in-flight notifications, a Home Assistant Store unless SQLite meets the conditions in RFC0020, replacing the in-memory receipt waits of `tracking: confirm_receipt` and the `supernotify.live` Store of Live Activities. Each item is one notification with its delivery attempts, passed to the archive once when it's finished, so Live Activities get archived too. Existing live activities move over when it's released.
- **Pending notifications**: messages that stay available until read, acknowledged, dismissed, resolved or expired, built on the holding area, in the order agreed in discussion #417: pending state, actions and events; acknowledgment that clears other devices ([#254](https://github.com/rhizomatics/supernotify/issues/254)); Assist commands; reminders and redelivery; then the inbox, EchoMuse and speaker recognition separately.
- **Escalation**, later: sending again to other people or through stronger deliveries when nobody acknowledges in time, and stopping once someone does. It follows on from [#255](https://github.com/rhizomatics/supernotify/issues/255), the per-delivery fallback of [#256](https://github.com/rhizomatics/supernotify/issues/256) and receipt checks of [#341](https://github.com/rhizomatics/supernotify/issues/341), with acknowledgment as the trigger. Out of scope for RFC0020, but its data model should allow it.
- **More for Live Activities**, lower priority, from the [later phases of RFC0005](../developer/rfcs/0005-supernotify-tracked-notifications.md#later-phases): a `live:` shortcut in `supernotify.notify`, `extra_data` on the live actions, configurable defaults for the stale timeout and grace period, other transports starting with persistent notifications, and a choice of deliveries and scenarios if there's demand.
- **Possible, not planned**: writing in-flight items as JSON next to the archive, only to help a person debug very long-lived notifications. The holding area stays the working copy.


### Rate Limiting

Moving window quota per priority. Per delivery / scenario limits.

### Time Ranges

Time ranges for notifications.
 - See [Supernotify Bands Card](https://github.com/lollox80/supernotify-cards/blob/main/README.md#supernotify-bands-card)

### Per-delivery Priority

Setting `priority` in a delivery, target or scenario `data` block changes the priority of just that delivery, for example to downgrade one channel while the rest stay at the call's priority. It works, but is not documented, and only affects what the transport sees. Delivery selection by priority, snoozing and scenario conditions still use the priority of the original call.

The plan is to make this a documented, supported setting, and decide which of those should follow it. See also the priority ordering in [Overhaul use of `data` in pipeline](#overhaul-use-of-data-in-pipeline).

### Holiday Support

Randomization for greetings and sounds. Sleigh bells are nice on first notification, annoying after that if every announcement has same one.

### LLM Scenarios

Now proposed as a later phase of scenario helpers, in [RFC0022](../developer/rfcs/0022-scenario-helpers.md), giving back the same shape as a preset.

A scenario whose delivery and target configuration is generated for each notification by Home Assistant's own LLM integration, rather than written in YAML. It's selected the same as any other scenario - by its conditions, always on, or named in `apply_scenarios` - and then, given the notification's message, title, priority and data, and what's available to it (the deliveries and their transports, the recipients and their occupancy, the targets), asks the model what deliveries to use, enable or disable, and with what targets and data, in place of the scenario's fixed `delivery:` block.

- Use the `ai_task` integration's structured data generation, so the answer comes back in the shape of a preset, with deliveries to add or remove kept apart from changes to deliveries (see [Principle 14](../developer/design_principles.md)), validated against the same schema as YAML before it's applied - anything invalid, or no answer in time, falls back to the scenario's own configuration, or to applying nothing
- The scenario says which AI Task entity to use, with instructions of its own, for example "anything about the doors goes to whoever is home, by voice if it's late"
- Latency and cost: a model call per notification is slow next to the rest of delivery, so it suits scenarios that are selected occasionally, not every notification, and needs a timeout
- The prompt, the answer and what was applied go in the archive and the delivery explanations, so a surprising choice can be traced, and `dry_run` shows what would be done without sending

### Image Notes

Since v2.19.0 a `snapshot_url` that gives no image falls back to the next URL in its list, then to snapping `camera_entity_id`. The camera's live view is taken at send time, not when the event happened. In an e-mail read later, the car or person may be gone, or something else may be in view, and nothing in the notification says the picture isn't of the event. Camera Auto Notify asks for the notification to say so ([#331](https://github.com/rhizomatics/supernotify/issues/331) follow-up), and waits on this: it holds back passing `event_time` until Image Notes is scheduled:

- A note on the camera fallback, translated, such as "Camera view at 14:32, not the event". With an optional `media.event_time`, as epoch seconds or ISO, it could say "Camera view 6 minutes after the event" instead
- An optional `note` on an item of a `snapshot_url` list, the caller's own text, already translated, used only when that item supplies the image
- The archive records which source supplied the image, by its index in the list or as the camera

Supernotify doesn't add text to a caller's message anywhere at present, so this needs thinking through before it's built:

- **Templates**: the note, the source and how long after the event the image was taken should be template variables, for the HTML e-mail template, message templates and the `footer`. Then a template places the note itself, rather than Supernotify deciding where it goes. Decide what's shown when no template uses it
- **Plain e-mail**: no caption to put it in, so it goes in the body or the `footer`. Which one, and whether to rethink `footer` at the same time, see [Footer](#footer)
- **Other transports**: a caption where the transport has one, as with a Telegram photo, the e-mail image's alt text, or Discord and Matrix image messages. Otherwise a line added to the message, as for *Mobile Push*, ntfy, gotify and Pushover. Decide whether that's on by default, an option per delivery, or only through templates. Spoken transports would leave it out
- **Where Supernotify didn't choose the image**: a transport that passes `snapshot_url` on to the phone can't know whether the phone's fetch worked, so it can't say anything. Label only images Supernotify fetched or snapped itself
- **One note for each notification**: set once, when the image is chosen in `snap_notification_image()`, so every delivery says the same thing. It's in the language of Home Assistant, as recipients have no language of their own yet

### Extra Images on Other Transports

The images of a `media` list after the first ([#348](https://github.com/rhizomatics/supernotify/issues/348)) are sent only by *Email*, the one transport declaring `TransportFeature.EXTRA_IMAGES`. Telegram (a media group), Discord and Matrix can also send several images in one message, and could declare it too. The rest send only the first image, so a phone shows what it did before. `desc` is used only by *Email* so far, and could be the caption of a Telegram photo, or a Discord or Matrix image.

### Action Group Providers

Let other integrations, and people's own scripts, give the action groups that matter for each notification, and handle their buttons when tapped, with a switch for each group. Proposed in [RFC0021](../developer/rfcs/0021-action-group-providers.md). AutoArm is the first case: its *Disarm* and *Arm away* buttons belong on camera, PIR and door notifications it doesn't send.

### Other Features

- **Links** on a notification, each with a URL and description and optionally an id, icon and name, to show with it where a transport can. Not built: there was a `links` schema, but nothing read it, so it was removed rather than left looking supported
- Create a Frigate event for a notification ([#349](https://github.com/rhizomatics/supernotify/issues/349))
- Virtual PTZ ([#340](https://github.com/rhizomatics/supernotify/issues/340))
- Transport overrides for scenarios
  - Selecting by transport rather than by name.
    - Patterns only work if deliveries follow a naming convention. A scenario can't say "every delivery using the email transport", so user-named deliveries like plain_email, html_email and alerts_to_sue are only caught by luck. One option is a key such as transport: email, or a transport:email prefix, resolved against Delivery.transport.name.
  - Overriding more than enabled, target and data (see also ideas on `data` improvements)
    - A scenario can't change the delivery or transport settings that matter most in a scenario:
    - options (for example target_select, message formatting, chime tune mappings)
      - An `options` override in a scenario's delivery, for example a different email `sender_name` per scenario. Email's `sender`, `sender_name` and `default_title` are now read from the delivery's options when sending, so would follow such an override. Part of the [options overhaul](#transport-usage-of-extra-data).
    - the delivery's priority filter
    - target_usage
    - selection_rank
  - Switching a whole transport off.
    - Today this means a delivery pattern with enabled: false, which fails the same way as in point 1. The alternative is the transport's own switch, but that's global, not per scenario.

## Transports

### Alexa Media Player

- Support notify entities directly, so they get similar benefit of spoken notification tweaks. This would mean the transport is partly implicit, and partly explicit (media_player)

### Chime

- Chime Aliases should be targets in their own right, so a target list could call chime:doorbells.
  - Partly there: an alias entry with a `target` always chimes it, and an `alexa_devices` entry without one falls back to the delivery's discovered devices when the notification has none. Still to do is naming an alias as a target, e.g. `chime:doorbells`, and domain-only entries for entity domains (`switch`, `media_player`) still only tune targets already on the notification, since all entities of the domain would be far too broad.
  - Chime aliases are to become Supernotify notify entities, so they can have labels and areas like any entity, and be a target wherever a notify entity can. A `send_message` to one reaches Supernotify, which runs the chime and drops the message. This is also how AutoNotify ([RFC0016](../developer/rfcs/0016-autonotify.md)) offers chimes, without the Chime transport
  - They need to be created in the UI, with a first draft in [RFC0023](../developer/rfcs/0023-chimes.md). Retiring YAML scenarios depends on it, see [RFC0022](../developer/rfcs/0022-scenario-helpers.md#chimes)

### Email

#### HTML Email

Revisit the HTML template, review if more than 1 needed, and ways to make it more useful in bringing HA context into a notification

#### Footer

Rethink `footer`, which is a key in `data` that only plain emails use. For example an option for a generated footer, with a link to the notification's own archive entry.

### Generic

Make Generic a transport factory, as in [RFC0019](../developer/rfcs/0019-transport-factory.md), with default features for each kind of action it handles, and `mqtt` and `tts` in Generic deprecated. Started by [#395](https://github.com/rhizomatics/supernotify/issues/395), with the work in [#396](https://github.com/rhizomatics/supernotify/issues/396), [#397](https://github.com/rhizomatics/supernotify/issues/397), [#398](https://github.com/rhizomatics/supernotify/issues/398) and [#399](https://github.com/rhizomatics/supernotify/issues/399).

### HASS.Agent

A dedicated transport for [HASS.Agent](https://www.hass-agent.io/) on Windows PCs, if there's demand. Now it's a *Generic* delivery for each PC, with `handle_as_domain: hass_agent` ([#398](https://github.com/rhizomatics/supernotify/issues/398)), chosen for the recipient's device ([#399](https://github.com/rhizomatics/supernotify/issues/399)). What a transport would add is discovery: one delivery for every PC, and nothing to set up in YAML.

Lessons from those two, and from the source of the [current integration](https://github.com/hass-agent/HASS.Agent-Integration), version 2.1.2:

#### Finding the PCs

- Each PC is a `hass_agent` config entry, whose `unique_id` is the PC's serial number, with one device. That's the key to match on, as it survives renaming
- The `notify` action is named after the PC's **original** name, and keeps it when the PC is renamed in HASS.Agent. For a PC connected by MQTT, that's `original_device_name` in the config entry's data. One connected by the local API has no `original_device_name`, so there's only the device's name at the last restart to go by
- So go from device, to config entry, to action, and never match the action to the device's current name
- It's a legacy `notify` action, with no entity, so there's nothing for `notify_entity` to find, nor any link from the action back to the device. The integration never removes the action, so one existing doesn't mean the PC does
- Any name given to the device in Home Assistant (`name_by_user`) is not known to HASS.Agent
- It isn't a `mobile_app`, so there's no `user_id` to say whose PC it is. A recipient has to be given their PC, as with *Add device* now, even if the PCs are discovered
- A recipient could then be reached by `device_id`, with the transport turning it into an action, as Mobile Push does with `mobile_app_id`. Any `delivery` already chosen for a device has to keep working, or be migrated

#### Sending

- The payload is nearly the Companion App's: `message`, `title`, and `data` with `actions`, `image`, `duration`, `inputs` and others, so it can share the code for mobile actions
- Only `action`, `title` and `uri` of each action are used, and `uri` has to be a full URL, where the Companion App takes a path like `/lovelace/security`
- Windows won't show the notification at all with more than 5 buttons, so any more have to be left out
- `image` is a URL the PC itself fetches. The integration only adds an access token for a `/api/camera_proxy/` path, and only where Home Assistant has an external URL. Anything else has to be reachable without a login
- Passing the recipient's other targets on as `target` does no harm to HASS.Agent, but is noise, so the device's id and the person's addresses are left out

#### Knowing it Arrived

- There's no telling. By MQTT the message is published without being retained, so is lost if the PC is off or asleep. By the local API, the integration catches any error and only logs it. Both look like success, so a `fallback` never starts
- The integration has no availability for notifications. An idle PC can be left out as an idle Mac is, but only with a [template helper](../transports/generic.md#leaving-out-an-idle-pc), since HASS.Agent's *LastActive* is the time of last use and not a flag. A dedicated transport could work that out itself, given how many minutes count as idle
- *LastActive* only works from the tray app, not the Satellite Service, as it belongs to the session of whoever is logged in
- *LastActive* is about 49.7 days out once the PC has been up that long, in HASS.Agent 2.2.1 ([HASS.Agent #510](https://github.com/hass-agent/HASS.Agent/issues/510)), so a time that old can't be trusted to mean idle

#### Button Presses

- Presses are a `hass_agent_notifications` event, with `device_name` and `action`, fired over Home Assistant's API by the login HASS.Agent was given. Firing events needs an administrator's login
- With a login for each person, the event's user is enough for a per-person snooze, which works now. Where PCs share one login, the person has to come from `device_name`
- `device_name` is the PC's **current** name in HASS.Agent, the device's `name` in the registry, so unlike the action it has to be matched by the current name
- See [Snooze Events](#snooze-events) for what accepting another event opens up

#### Scope

- Not the older HASS.Agent Notifier integration
- The PC's `media_player` needs nothing, as the media player transports reach it already. It's only there for a PC connected by MQTT

### Herald

[Herald](https://github.com/iwinties/herald), which shows alerts and live camera video on TVs, is supported through *Generic*, calling `herald.show_card`, and not yet as a transport of its own. Generic has handling for the `herald` domain, as it has for other integrations, to set the card's `id` from the notification's tracker, and show its `camera_entity_id` as [live video](../transports/generic.md#herald) where the delivery has the `live_video` feature switched on. Decided in [#486](https://github.com/rhizomatics/supernotify/pull/486), following [discussion #454](https://github.com/rhizomatics/supernotify/discussions/454).

### HTML5

- Turn Supernotify's own [ad-hoc actions and action groups](../usage/mobile_actions.md) into browser buttons, as `actions` of `{action, title, icon}`, as Mobile Push does for the Companion App, using the shared actions code from [#397](https://github.com/rhizomatics/supernotify/issues/397). Only `html5_actions` are sent now, and a notification level action's `uri` as the click URL. Clicks come back as `html5_notification.clicked` events, not `mobile_app_notification_action`, so snooze actions would need their own handling
- Support `dir`, for right-to-left languages, perhaps set from the Home Assistant language as `lang` now is
- Support `timestamp`, for example from when a camera event happened rather than when the notification was sent

### LG webOS TV

The LG webOS TV integration still uses a legacy notify action for each TV, named after its config entry, so the `webostv` transport maps each TV's `media_player` entity to that action through its config entry, to reach TVs by area. If the integration moves to notify entities, as Home Assistant is doing for notify platforms, the `notify_entity` transport would cover the TVs, area included. Then the transport could be dropped, or kept only for skipping TVs that are off.

### ntfy

Before `ntfy.publish` is removed from Generic, where it's deprecated, the ntfy transport needs what Generic does with it and it doesn't:

- Send each `email` target as ntfy's `email`, and each `phone` target as `call`, with a publish for each, as Generic does. Now there's only a single `ntfy_email` from `data`, and no `call` at all
- A way to send `ntfy.publish` fields that have no `ntfy_*` key, which are dropped now, where Generic passes on any field the action accepts

### Alert

Review integration with `alert` - align live activities where possible with its behaviour and syntax, add recipe, make sure it works well with `notifiers`.

- A scenario or delivery can be exposed as a notify entity with `notify_entity`. Alert's `notifiers` are `notify` action names and not notify entities, so every notify entity also has a `notify` action of the same name.

## Delivery and Target Selection

### Inclusion Default

An advanced and very usable mode is to have all deliveries selected only explicitly/by scenario so nothing is notified unless asked for, rather than by
default everything. This works well to minimize noise. However it means every delivery has to have inclusion set to `scenario` or `explicit` manually - make an option in configflow UI to set a global default.

Sort out explicit/implicit/scenario. Two of these mean the same thing. There's a useful delivery mode which is effectively target driven - only consider the transport if there's a target that needs it. On other hand deliveries like Persistence that only make sense if explicit.

### Target-Driven Implicit Selection

A significant step landed here, but the item stays open - see "What's left" below.

Previously, whether a delivery was an implicit selection candidate (`select_deliveries()`) was decided purely by its transport's static `inclusion: default` flag, independent of what target was actually given in the call - `email`/`mobile_push`/`notify_entity`/`html5`/`alexa_devices` happened to be `default`, so a bare email address or a `notify.*` entity in `target:` "just worked" without naming a delivery, while a fully-qualified `target: {discord_channel: "x"}` went nowhere unless the call *also* named `discord` explicitly. The value didn't error - it just sat unclaimed, visible only via `unassigned_targets` in the archive.

Selection is now driven off three explicit category lists a transport declares on itself (`Transport.unique_target_categories`/`fallback_target_categories`/`other_target_categories`, `transport.py`): `unique` for a category shape/prefix or entity domain+platform nothing else could claim (`ATTR_EMAIL`, `discord_channel`, an html5-platform `notify.*` entity, ...), `fallback` for a category this transport only claims once nothing more specific did (`notify_entity`'s bare `notify.*` catch-all, after html5/alexa_devices' platform-scoped matches get first refusal), and `other` for categories a transport understands well enough to build a full envelope from but that are too ambiguous to drive auto-selection on their own (the `media_player` domain shared by kodi/tts/the `media` transport/alexa_media_player/chime). `Transport.inclusion_mode` is gone entirely - a transport's own base `inclusion` is now inferred from whether it declares any `unique`/`fallback` category at all (`default_inclusion()`, `transport.py`): `default` if it does, `explicit` if it doesn't, since a transport that can never definitively claim anything has no way to prove a given notification is relevant to it. `Notification.select_deliveries()` builds a per-notification "match pool" (the given target, each candidate delivery's own configured target, and each enabled recipient's own capabilities) and only actually enables a `default`-inclusion delivery once its transport's `unique`/`fallback` categories are found present in that pool (`_category_satisfied()`) - a cheap presence check, not full resolution. A delivery whose own config explicitly declares `inclusion: default` (`Delivery.explicit_inclusion`) is exempt from that check, so a fixed-target delivery with nothing in the call to match against (a permanent archive/BCC email, an mqtt delivery with a topic baked into its own `data:`) still fires as a deliberate, explicit choice - this is the "circular dependency" carve-out this section used to flag as unsolved.

This resolves the concrete bugs that motivated it: `discord`/`matrix`/`mqtt`/`telegram` now auto-select correctly off their own dedicated category (`discord_channel`/`matrix_room`/`topic`/`telegram_chat_id`), `notify_entity`'s "catch whatever html5/alexa_devices didn't" behaviour is now a real `fallback_target_categories` declaration instead of an informal `selection_rank` convention, and `kodi`/`tts`/the `media` transport/`alexa_media_player`/`chime` simply never auto-select (their shared `media_player`/entity domains are `other_target_categories` only) without needing a special case each. `OPTION_UNIQUE_TARGETS` (the old opt-in cross-delivery dedup) is gone - a fallback-category delivery now always excludes whatever an earlier-processed delivery already claimed (`Notification._is_fallback_only()`), unconditionally, since two different deliveries of the *same* transport competing for the same fallback-caught value was the only case it ever needed to guard against; two deliveries of a *unique*-category transport are never deduped, since a unique category already proves no other transport could have claimed the same value.

**What's left**: selection is still a cheap, approximate presence check, not full resolution - snooze filtering, `target_select` regexes and indirect (person/area/floor) resolution can still legitimately leave an implicitly-selected delivery with nothing to send, the same as before. `Notification._target_required()` (and the `implicit_only_deliveries` tracking, and the `missed`/`skipped` split both lean on) stays for exactly that residual gap - it's much less load-bearing now that most implicit selections have a real match by construction, but removing it would reopen the original noisy-warning failure mode on whatever slice of cases the cheap check still gets wrong. Closing that gap for good needs a bigger pipeline change - selection and target resolution genuinely unified into one pass - which is out of scope here.

Chime has a related problem one level down: it currently matches `switch`/`media_player`/`siren`/`script`/`rest_command` entities directly, borrowing other domains' shapes, rather than through its own named chime aliases. A further step is to make chime aliases into targets in their own right, so a chime delivery can be matched unambiguously by alias name instead.

Consider also typed dict, or classes, for the deliveries mapping carried around inside Notification so easier to verify by type the interactions across functions.

### Registered Custom Target Categories

A `category:value` custom target is only recognised by `Target` when the category is one of `TARGET_CATEGORY_VALUES`. The recipient form (`target_from_fields` in `config_flow.py`) checks the value of a listed category, such as `email:` needing an e-mail address. Any other slug prefix, such as `slack:C123`, is accepted as a custom category, because the generic transport relies on them and a recipient may already have one stored. So a typo like `telegram_chatid:12345` is saved as a custom category that nothing will ever claim.

Let a generic delivery register the custom categories it accepts, building on its existing `target_categories` option, so the known categories are `TARGET_CATEGORY_VALUES` plus those registered by the running deliveries. That enables a strict mode, where the recipient form, and later the `supernotify.notify` action, reject a prefix nobody claims, and list the registered ones alongside the built-in ones. Strict mode needs a migration path for recipients already holding an unregistered category, such as a repair naming them, rather than failing the form when they are next edited.

### Delivery Sequence

Might be scope for having 'real time' deliveries sequenced ahead of async ones, albeit email is as fast as mobile push for people and notifies similarly, and delivery times only really impacted by camera snapshots (although lacking metrics for some of the more obscure integrations).

## Setup and Configuration

### Extended UI Configuration

Second and further phases identified at [ConfigFlow](../developer/rfcs/0001-configflow_approach.md)

Storage model for deliveries, scenarios and transports, settled in [#166](https://github.com/rhizomatics/supernotify/issues/166):

- YAML stays the primary storage, with UI edits round-tripped to the file as automations do. Once there are many deliveries or scenarios, one file is far easier to manage and compare than hundreds of clicks. Config entries for these would at most be ephemeral, not the store
- Config subentries were prototyped and rejected as the store. The field typing from that prototype carries over to the form layer of the round-trip editor: a `SelectSelector` for transport, typed `enabled`/`priority`/`occupancy`/`selection`, and an `ObjectSelector` for transport-specific `data`/`options`/`conditions`, validated against `DELIVERY_SCHEMA` before writing back
- The backend for deliveries shipped in v2.20.0 ([#337](https://github.com/rhizomatics/supernotify/issues/337), from @lollox80): the `supernotify/delivery/get`, `validate` and `save` websocket commands (`delivery_editor.py`), which read deliveries as written and save only those changed, back to the YAML file. What's left is the dashboard form that uses them
- The UI covers the simpler cases, with guard rails and guidance, while the full YAML stays available for advanced use
- Anything stored in a config entry must be raw strings re-validated at load time, since validated config holds `Template` objects that are not JSON-serializable. Handled for now by the `CONFIG_ENTRY_SCHEMA` / `FULL_CONFIG_SCHEMA` split
- Update listeners from `entry.add_update_listener()` must be coroutine functions; a sync `@callback` fails at the first options save

Recipients moved off YAML entirely in v2.18.0, as config subentries, one per person or user (`RecipientSubentryFlow`, `config_flow.py`) - few per house and with no templates, none of #166's reasons against subentries apply. Each subentry's data is in `RECIPIENT_SCHEMA` shape, re-validated at load. YAML recipients are imported into subentries at every setup when missing, with a `yaml_recipients_imported` repair; one deleted in the UI while still in YAML comes back, accepted rather than tracking what was imported. The form deliberately has no free-form mobile device entry, since every device has to be set up in Home Assistant already.

Transports followed in v2.18.0, as config subentries too, one per transport (`TransportSubentryFlow`), keyed by transport name, as RFC 0001 already expected with at most one per transport class. Every transport in use gets a subentry at setup, as discovered recipients do, and **Add transport** offers those not in use whose integration is present. Unlike recipients, a transport's `delivery_defaults` can hold templates and time conditions, which validate to objects that can't be stored. Subentries hold the configuration as written instead, re-validated at load: the legacy repair stores the legacy YAML as it was, and the top-level YAML import, which only has the validated config, turns it back with `as_raw_config` (`schema.py`). The form types the common delivery defaults and leaves the rest, such as `conditions`, as YAML, all in a *Delivery Defaults* section, with a *Connection* section only for a transport with `uses_connection` - the same split the Delivery round-trip editor below is expected to use.

Presets and groups follow recipients and transports: UI only, stored the same way, with no YAML form, so the round-trip concerns of #166 don't arise for them. Scenarios and deliveries stay in YAML, as the full-power option and the escape hatch for anything that needs real merging or conditions. Some duplication between presets is accepted, rather than bringing YAML's power into the forms. They add to the list in [Managing Many Subentries](#managing-many-subentries).

Generic and Chime set-ups are to be shown to users as transports in their own right, perhaps called "channels" in AutoNotify, with their own subentry and switch each, while built from one transport class. That ends the one-subentry-per-transport-class assumption from RFC 0001.

Also raised there and still open, and more pressing once deliveries are edited in a form:

- `delivery:` as a map defaults to implicit selection, as a list to explicit, so the same key behaves differently by YAML shape. Expose the selection mode explicitly in the delivery form and decouple the default from the shape
- When two active scenarios disagree on a delivery's `enabled`, `false` wins silently. Document the rule, or let a scenario say it should win

### Deliveries Under Their Transport

Config subentries are one level deep, so a delivery can't be a subentry of its transport, and the integration page has no tree. Since v2.18.0 each delivery's switch is in its transport's subentry, so a transport's card lists its deliveries, which is as close to nesting as the page allows. The next step is editing a transport's deliveries from its own form, a step listing them, to add, change or remove one. Where those are stored follows the Extended UI Configuration decision above: written back to the YAML file by the round-trip editor, with YAML staying the store, rather than kept in the transport's subentry, which would be simpler but lose having many deliveries in one file to manage and compare. So this waits for the round-trip editor.

### Email Using Home Assistant's SMTP Entries

Home Assistant's SMTP integration is now configured in the UI, as a config entry per mail server, with recipients as its subentries (**Add recipient**) and a service device for the server - much the same shape as Supernotify's, which follows it for the transport service devices. The email transport keeps its own `connection` for sending directly, duplicating the host, port, encryption and login the SMTP integration already holds. Offer the SMTP config entries already set up in place of that, so the transport picks a mail server rather than repeating its settings, keeping `connection` only for a mail server with no SMTP entry.

### Managing Many Subentries

Recipients and transports are subentries, and every one discovered or in use is listed, so a house with many people, and many transports in use, has a long, flat list on the integration page, with no grouping, filtering or search. Ways to keep it manageable:

- An overview panel, built with the sidebar panel planned under Archive Viewer and Logbook Linkage below - deliveries grouped by transport, recipients, what's disabled or overridden at runtime - linking to each subentry's form, since the integration page isn't made for dozens of entries. This is the real answer at scale
- Listing a discovered recipient only once it's changed, with the rest summarised, at the cost of every recipient being visible on the integration page, which was chosen deliberately for v2.18.0
- Titles that keep each kind together, if Home Assistant orders subentries by title - to check in the preview once there are more of them
- Keeping deliveries and scenarios as YAML, which bounds how many subentries there can be

### Respond to Dynamic Home Assistant Changes

Listen out for changes to users, persons, integrations and change integrations

- User account added, auto-discover incl mobile devices
- Integration added, reassess viability and add if so ( or remove if integration no longer available )
- Same code running at supernotify startup and on listen events so consistent behaviour

## Observability

### Delivery Explanations

Better explain in the archived message, the basis on which any single delivery was added or suppressed, including if several methods selected it, and if the code that made the decision is felt to be in need of improvement. `delivery_provenance` (v2.8.0) now records which source enabled or disabled each delivery; suppression reasons and multiple selectors are still to do.

Something like automation traces would suit delivery selection best, since the rules get complicated fast and whatever they are will surprise someone, such as `fixed` being disabled by `enabled` but not by `priority` ([#166](https://github.com/rhizomatics/supernotify/issues/166)).

### Archive Viewer and Logbook Linkage

See also [RFC0009](../developer/rfcs/0009-notification_ids.md) for notification ids and a human-friendly reference.

The logbook shows a short `supernotify_notification` event per notification, with the full JSON kept out of the HA database in the file archive. There's no way to get from one to the other.

**Logbook to archive.** Logbook entries have no URL field and render the message as plain text, so a direct link from the Activity view isn't possible. Instead:

- Bundle a sidebar panel (`panel_custom`, JS served via `async_register_static_paths`) that lists recent archived notifications and opens one at `/supernotify?id=<notification_id>`, fetched by a websocket command limited to admins, since entries can hold diagnostics
- Put a short notification id in the logbook message, so it can be found in the panel
- Optionally let a mobile push carry `url: /supernotify?id=...`, so tapping the notification opens its own archive entry

**Archive to logbook and traces.** The archive's `original_context` holds only the raw context ids. Make it readable and linkable:

- The run in progress when a notification is made is recorded as `original_trace` (`key`, `run_id`), from `homeassistant.helpers.trace.trace_id_get()` (v2.16.0). Still to do:
  - Link it in the viewer as `/config/automation/trace/<id>?run_id=<run_id>`. The key holds the automation's config `id`, which the URL needs. Traces are only kept for the last 5 runs by default, so the link goes stale
  - Context vars are copied into tasks and event listeners, so an integration reacting to an event an automation fired inherits that automation's trace id, and HA never resets it when a run ends. So it is the run in progress, not proof of the sender. A stored trace's context id matches `original_context` when the run really made the call, so check the two in the viewer with the `trace/get` websocket command, not in Python: `hass.data[DATA_TRACE]` is internal, and its layout changed between 2026.10.1 and 2026.10.2
  - Consider replacing the best-effort state scan in `HomeAssistantAPI.sender_entity_ids()`, used for snoozing by sender, once it is known how often the inherited case happens
- Add a logbook link for the time of the notification, `/logbook?start_date=...&end_date=...`, narrowed to the sender entity when there is one. The logbook UI can't filter by context id, though the `logbook/get_events` websocket command can, so the panel above could show the related logbook entries itself, as the trace view does

### Notification Source

`source` (v2.22.0, [#293](https://github.com/rhizomatics/supernotify/issues/293)) records what sent a notification, or started a live activity, and what it's about, as given by the caller, and kept apart from Home Assistant's context. Still to do:

- Set it in Camera Autonotify and Appliance Autonotify, and show and filter by it in the cards
- Snooze or pause everything from a source, such as an integration, entity or external system, rather than by tag

### Error Handling

Dead letter queue for failed deliveries, so admin can get by email if preferred, with options to throttle / group / summarize

Similar to above but for cases where delivery went ahead with errors, like mis-configured delivery or unknown scenario.

### Telemetry

- Downloads, installs and clones are tracked on the [HQ site's Usage pages](https://hq.rhizomatics.org.uk/usage/)
- No obvious way to find out which transport or features are used, other than HA stats on underlying transport usage, e.g. hardly anyone uses SMTP

## Security

From the security review for v2.19.0, see [SECURITY.md](https://github.com/rhizomatics/supernotify/blob/main/SECURITY.md) for what is in place now.

### Templates from Callers

Home Assistant renders an automation's templates before the notify action is called, and its own notify actions take the message as plain text. Supernotify renders the message and `data` of a call again, so text that came from outside, like an incoming SMS, is rendered as a template: it can read any state, and a heavy loop holds up Home Assistant.

v2.19.0 made this the `caller_templates` setting, off for new installs and on for existing ones. Still to do:

- A repair, or a note in the release, to move existing installs to off, then remove the setting and the rendering
- Find out who relies on it, perhaps by logging once when a caller's template is rendered
- `action_template`, `title_template` and `uri_template` of a mobile action given in the call are still rendered, since their name asks for it
- A time limit on rendering the templates that are left, those in the configuration

### Media Access

Camera snapshots are served from `media_url_prefix` by a Home Assistant static path, which has no login. Only the id in the file name protects them, and the link goes to the services delivering the notification.

- Serve media from a view that needs a login, with signed paths that expire for links sent to other services, as Home Assistant does for its camera proxy
- Check what each transport needs: the Companion App sends its login for paths on the Home Assistant URL, e-mail and ntfy clients can't
- `snapshot_url` is limited to images of a size since v2.19.0, and to Home Assistant's own address, network and `allowlist_external_urls` where *Only Local Snapshot URLs* is on, as it is for new installs. Move existing installs to it, as for [Templates from Callers](#templates-from-callers)

### Snooze Events

A snooze from a mobile action arrives as a `mobile_app_notification_action` event, which any phone with the Companion App can fire with any content, as can anything else able to fire events. A snooze for one user is tied to the owner of the phone, but one for `EVERYONE` is taken from anyone.

- Decide whether an `EVERYONE` snooze should need the action to have been offered, by keeping the actions sent with recent notifications and only accepting those
- Or an option for who may snooze for everyone, as recipients have for themselves
- Show who made each snooze, from the event's user, in `enquire_snoozes`
- Each action event type taken for snoozes, such as `hass_agent_notifications` from [#398](https://github.com/rhizomatics/supernotify/issues/398), widens who can snooze for `EVERYONE`

### Stored Credentials

The SMTP password of a transport's `connection` is kept as Home Assistant keeps every config entry, in plain text in `.storage` and in backups. There is no Home Assistant secret store to move to.

- Prefer reusing the connection of Home Assistant's SMTP integration, so there is one copy, see [Email Using Home Assistant's SMTP Entries](#email-using-home-assistants-smtp-entries)
- Support OAuth for the providers that have it, so no password is kept
- A reauthentication flow when the SMTP server refuses the password, rather than editing the transport

## Ecosystem

### Packages

[RFC0016 - AutoNotify](../developer/rfcs/0016-autonotify.md) is a separate Marketplace integration built on the Supernotify library, with no YAML, deliveries or scenarios, where presets, rules and groups are aimed first. A separate brand is preferred over a simple/advanced toggle in one integration: it's easier to find, shares the AutoNotify idea that nothing needs configuring, and doesn't carry Supernotify's reputation for complexity.

### AutoNotify on TVs and Other Screens

Camera AutoNotify and Appliance AutoNotify already know most of what a TV could show, but some of it only reaches phones. This came up with the [Herald recipe](../recipes/herald_tv.md) ([#486](https://github.com/rhizomatics/supernotify/pull/486)). Steps, where only step 3 depends on another:

1. **Live camera video** (done): *Generic* passes the notification's `camera_entity_id` to Herald as its `video`. Camera AutoNotify already sends the camera, so needs no change. It's the `live_video` feature of the delivery, off by default and apart from `video`, which is a clip, since not everyone wants video for every alert, and live video is misleading for a late one.
2. **Replace the last message** (done): `supernotify.notify` takes a [`tracker_id` and `tracker_device_id`](../usage/notifying.md#updating-the-last-notification), as the live actions do, used for Herald's card `id`, HTML5, ntfy and persistent notifications. It's separate from pending notifications, is never a duplicate where it replaces the last one, and leaves Mobile Push as it is, as [decided in RFC0020](../developer/rfcs/0020-pending-notifications.md#decisions).
3. **AutoNotify sends a tracker**, once step 2 is released: the review for a camera, which waits for the release after v2.23.0, so as not to repeat alerts on phones and speakers, and the appliance's cycle for an appliance ([appliance_autonotify#178](https://github.com/rhizomatics/appliance_autonotify/pull/178)).
4. **Live Activities beyond phones**, such as a progress or countdown chip on a TV. This is the *other transports* item of [Notification Lifecycle](#notification-lifecycle), and stays at its lower priority until there's demand.

Nothing specific to Herald or TVs goes in either AutoNotify. They pass on what they know, and Supernotify decides how it's delivered.

### Notifying People in Home Assistant Core

Home Assistant is moving towards notifying a person rather than their devices, in architecture discussion [#1552](https://github.com/home-assistant/architecture/discussions/1552). Each person gets an optional `notify_entities` list, and `notify.send_message` takes `person.*` targets, which core expands to those entities. A frontend proposal for a notification action that shows the Companion App options was closed ([frontend#55722](https://github.com/home-assistant/frontend/pull/55722)), to wait for this to be done in core first. As of 24 November 2026 there is no core or frontend PR, and no release has been named.

The user docs say it will be supported as soon as possible once released, in [People](../configuration/people.md) and [Why Notifications Are Hard](../quick_start/why_notifications_are_hard.md#notifying-a-person-not-a-device). That page also catalogs the notification action styles in Home Assistant 2026.11, and its integration table needs checking each release as integrations move to notify entities.

Supernotify already works with this as it stands. A person's `notify.recipient_<name>` can go in their `notify_entities`, so `notify.send_message` to the person goes through Supernotify, as a Notify Group does today. When core supports this:

- Add a recipe for linking `notify.recipient_<name>` to the person
- Read a person's `notify_entities` as another way to discover their targets, alongside device trackers and mobile_app, and leave out Supernotify's own entities, as `_short_circuit_own_entities()` already does
- If `notify.send_message` gets a `data` field, it will need a feature flag, as `title` has. `RecipientNotifyEntity` and `ExposedNotifyEntity` could then accept it, with Companion App keys such as `tag` and `actions` mapped to `mobile_push`, and not read as Supernotify's own `data`

### Extensibility

- Other developers able to create add-ons, see also [Auto Notifier](../developer/rfcs/0003-auto_notifier.md)
- Notification plugins could expose themselves directly as Transports so no additional development or release needed for Supernotify
- Consider moving Generic transport to its own notification toolbox plugin

### AI Friendly

Make it easier for people to use an AI Agent to setup, maintain or debug notifications.

v2.10.0 shipped a first beta, see [Assist and AI Agents](../usage/assist.md). It's all switched on in the options, on the **Assist and AI agents** page, and off by default.

- **LLM tools** (`llm.py`) for conversation agents that use an AI model, and so for HA's MCP server. Action
  tools send and snooze. Diagnostic tools explain recent notifications, dry run a notification, list
  snoozes, and look up the documentation site (`llms-full.txt`, fetched at most daily).
- **Built-in agent sentences** (`sentences.py`) for the agent without AI, registered as conversation triggers: notify someone or everyone, snooze, silence, resume, and ask for the last notification.
- **Notify action descriptions**: examples on the fields, the scenario fields as dropdowns of the configured scenarios, and the configured deliveries as the delivery field's example.
- **Errors**: unknown delivery and scenario names in a call are logged with the configured names and kept as `unknown_names` in the archive. An unknown `apply_scenarios` or `constrain_scenarios` name is logged only at debug, so a component such as Auto Arm can name a scenario on every call for users to configure or not. A strict mode, to choose between silent, warn and fail, may follow. Repair issues list what's configured and include condition errors, and diagnostics include open issues.

Still to do:

- Gather beta feedback on how well agents choose and fill in the tools, and how often the sentences are understood, then decide what to keep and whether to leave beta.
- The `llm` platform arrived after HA 2026.2 (missing there, present in 2026.9), so on older HA, still
  allowed by the `hacs.json` minimum of 2026.8.0, the tools just don't appear. Pin down the release and
  say so in the docs.
- Sentences in other languages, registered for the language being spoken. Each needs wording from a native speaker, and the replies translated too.
- More sentences, if the feedback asks for them, such as snoozing one delivery or camera.
- The help tool searches the latest documentation, which can differ from the installed release. mike
  already publishes each release's docs under `/vX.Y.Z/`, so the tool could try the installed version
  first, and fall back to the latest when that release has no docs of its own.
- An agent can explain and test notifications, but not help set up Supernotify, since deliveries,
  scenarios and recipients are still YAML. A tool to check proposed YAML against the published JSON
  schemas would let an agent draft configuration safely. Packages with config flows reduce the need.
- The delivery field stays a free-form object, since it also takes a mapping that tunes deliveries. A
  dropdown would push that form into YAML.

## Internal Improvements

The internals of the code get more complex and harder to debug over time as functionality added, so continual need to go back over and force it to be simpler, while maintaining all reasonable backward compatibility.

### Overhaul use of `data` in pipeline

`extra_data` (and the older nested `data` of `notify.supernotify`) is currently merged into the same `data` that carries delivery, target and scenario data, all the way to the transports. That has some side effects:

- Supernotify's own transports read their options from it, for example `matrix_format` or `chime_tune`, so it is not purely data for the underlying integration
- `priority`, `message_html`, `spoken_message`, `force_resend` and `timestamp` are taken out of it by the envelope, so a value meant for the target integration, such as a mobile app push's own `priority`, never reaches it
- some transports, such as email and the generic `ntfy` and `notify_events` handling, read `media` and `actions`
  from that data rather than from the notification's own, which needs checking against the top level `media`
  and `actions` used by `supernotify.notify`

The plan is for `extra_data` to be passed through untouched, with Supernotify's own transport options and fields kept apart from it. Generic `data` mapping other than `extra_data` should terminate as soon as action handled. This also means finding another home or some other way of separating the data elements picked up by Supernotify transports. See also ideas on [extending options](#transport-usage-of-extra-data).

Consider simplifying or renaming the `data` section needed for `delivery` definitions and overrides. This could mean that the term `data` only ever appears at the top of an action notification, as Home Assistant standard, and nowhere else.

Overhaul the Envelope's use of pop and get to pick out data elements such as priority. For something like priority the order should be:

- Notification Level
  - Global defaults
  - Action Data
  - Scenarios
- Envelope Level
  - Target level overrides
  - Delivery Config level overrides
  - Delivery Action Data overrides

The `priority` on the action data would always win, _unless_ the action data also had a delivery override with a different priority. (Question - scenarios, deliveries etc should be able to override too, so does a delivery level config priority win over a notification level action priority? Probably should do so, and use delivery overrides in action to resolve that if the default behaviour doesn't suit)

#### Transport Usage of Extra Data

Its possible these are really the same thing as options, but lacking the documentation and passed a different way. Review and see if they can brought into the options setup, so there's automatic document generation for them, and they can be passed in `options` rather than `data`. Check if that completely removes Supernotify usage of `extra_data` and also review use of `options` from actions rather than static config.

(Analyzed for `v2.6.0-beta1`)

| Group                      | Keys                                                                                                                                     | Notes                                                                                                     |
|----------------------------|------------------------------------------------------------------------------------------------------------------------------------------|-----------------------------------------------------------------------------------------------------------|
| Prefixed transport options | `chime_*`, `discord_*`, `gotify_*`, `html5_*`, `kodi_*`, `lametric_*`, `matrix_*`, `mobile_push_*`, `ntfy_*`, `pushover_*`, `telegram_*` | Removed by their transport, only the remainder reaches the integration                                    |
| Email                      | `template`, `footer`, `action_url`, `action_url_title`                                                                                   | Supernotify's own, the rest is passed on flat, a legacy nested `data` moved up. `snapshot_url` comes from the notification's `media`, `data` only for compatibility |
| Alexa Media Player         | `volume`, `type`, `pause_music`, `restore_volume`, `tts_char_speed`, `volume_fallback`, `wait_for_tts`                                   | Unprefixed                                                                                                |
| Chime                      | `chime_tune`, `chime_volume`, `chime_duration`, `enqueue`, `announce`                                                                    | `enqueue` and `announce` are `media_player` fields                                                        |
| Generic                    | `variables`, `value`, `media`, `actions`, `token`, `level`                                                                               | `token` and `level` are for `notify_events`; `media` and `actions` are also top level notification fields |
| MQTT and persistent        | `topic`, `payload`, `notification_id`                                                                                                    |                                                                                                           |
| TTS                        | `language`, `cache`, `options`, `media_stream`                                                                                           | Fields of `tts.speak` selected by the transport, so borderline pass-through                               |
| Handled by the envelope    | `priority`, `message_html`, `spoken_message`, `force_resend`, `timestamp`                                                                | Taken out before the transports see the data, never passed to integrations                                |

#### Other clean-up

Fields like `message_html`,`spoken_message`,`priority` are treated inconsistently across notification and envelope. some belong to both objects as attributes, some to just one.

Add optional warnings to message bodies on missing attachments, identified where MESSAGE feature supported and either not SPOKEN or a new LONG_MESSAGE or RICH_MESSAGE feature supported, as in email

Entire missed deliveries are tracked but not missed targets. Most transports are fire and forget so don't know a target has failed - mobile_push is one that does if the `action` has gone away, and it is an important transport. This would include tracking in the logs and archived notification a list of failed targets, with reasons, and also flagging the entire delivery as 'partial' if an explicitly requested mobile_app couldn't be reached ( notification would be a `success` if multiple implicit targets generated and 1 of them failed)

A mobile_push to an Android phone that was accepted but never arrived can already be followed up, with `tracking: confirm_receipt` ([#341](https://github.com/rhizomatics/supernotify/issues/341)), which falls back when the phones don't confirm in time.

Scenarios can mess with targets but its complicated in config and in code, and not clear how you could use a scenario to a) add targets, b) suppress targets, c) set a fixed list of targets. Presently requires delivery level target add.

## Completed Roadmap

- [ConfigFlow](../developer/rfcs/0001-configflow_approach.md)
   - v2.0.0
   - Partially completed, basic YAML only
- [Deliveries and Transports](../developer/rfcs/0002-deliveries_and_transports.md)
   - v2.5.0
- Delivery provenance in the archive, the first part of [Delivery Explanations](#delivery-explanations)
   - v2.8.0
- Area, floor and label targets, expanded before envelope generation with dupes resolved
   - v2.9.0
   - [https://github.com/rhizomatics/supernotify/pull/188]
- MQTT Publish action
- Companion components from [Auto Notifier](../developer/rfcs/0003-auto_notifier.md), with the Supernotify changes in [Auto Notifier Support](../developer/rfcs/appendices/0003a-auto_notifier_support.md)
   - The [MVP](../developer/rfcs/0003-auto_notifier.md#mvp) shipped as [Appliance AutoNotify](https://github.com/rhizomatics/appliance_autonotify) 1.0
   - The [Frigate Auto Notifier](../developer/rfcs/0006-frigate_auto_notifier.md) shipped as [Camera Auto Notify](https://github.com/rhizomatics/camera_autonotify) 1.0
- Sharing dashboards without copying YAML from the [dashboard recipe](../recipes/notification_dashboard.md), and a recommended companion: [Supernotify Cards](https://github.com/lollox80/supernotify-cards) ships with a dashboard
- Scenario binary sensors show evaluated scenario state, refreshed on condition entity changes
   - [https://github.com/rhizomatics/supernotify/pull/171], from [#166](https://github.com/rhizomatics/supernotify/issues/166)

## Rejected Roadmap

### Native Area, Floor and Label Targets

Area, floor and label targets are always resolved to entities before any transport sees them. Support transports that understand them natively as an exception, rather than relying on `extra_data`.

No existing standard Home Assistant integrations do this, so its an edge case that can be handled by `extra_data` fine. Reconsider if that ever changes, though its likely that all 'well-behaved' Home Assistant integrations will continue to let the platform resolve these entity selectors.
