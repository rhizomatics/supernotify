# RFC0021 - Action Group Providers

| Raised | Status | Closed | Implementation |
|---|---|---|---|
| 2026-12-21 | Draft | | |

By Jey Burrows.

>[Discussion Thread](https://github.com/rhizomatics/supernotify/discussions/428)

## Motivation

The buttons worth offering on a notification depend on what's true when it's sent. A *Disarm* button is no use when the alarm is already disarmed. The integration that knows this best is usually not the one sending the notification.

Now there are three ways to put buttons on a notification, all chosen by whoever sends it or configures it:

- `actions` in the `supernotify.notify` call, worked out by the caller
- [Action groups](../../usage/mobile_actions.md#action-groups) in YAML, named in the call or added by a scenario, with templates for each action, but no say over whether the group applies
- Nothing else. When a button is tapped, whoever owns its `action` has to listen for `mobile_app_notification_action` itself

AutoArm shows the gap. It drops the buttons that would do nothing, such as *Disarm* when disarmed, and it handles the button presses itself. But it can only do this for the notifications it sends. A notification from a camera, a PIR or a door sensor about an intruder is where *Disarm* or *Arm away* matters most. Those notifications come from Camera AutoNotify, Frigate, a blueprint or the user's own automation, and none of them know about AutoArm. Today a user can only get those buttons by copying AutoArm's state logic into a YAML scenario with templated actions.

## Proposal

An **action group provider** gives Supernotify action groups for each notification: only the actions that matter right now, and it handles them when they're tapped.

### Kinds of provider

| Provider | Gives | Handles taps |
|---|---|---|
| YAML action groups, as now | Fixed or templated actions, plus new optional `conditions` on the group | No, as now |
| Another integration, such as AutoArm | Groups worked out in Python for each notification | Yes, through Supernotify |
| A script, for people's own providers | Groups from the script's response, like a delegated rule in [RFC0013](0013-rules.md) | The script, or an automation, as now |

An integration provides groups through a Home Assistant [integration platform](https://developers.home-assistant.io/docs/creating_platform_index/), a `supernotify.py` module in its own package, found with `async_process_integration_platforms`, as `diagnostics.py` and `system_health.py` are. The provider doesn't import Supernotify. Like the AutoNotify integrations now, it only depends on it through actions, entities and plain data. If Supernotify isn't installed, the module is never loaded.

### What a provider is given

For each notification, Supernotify gives the provider a read-only summary, built from what scenario conditions already get (`ConditionVariables`):

- priority, message and title
- `source`, from 2.22.0, saying what sent the notification and what it's about
- the camera in `media`, if any
- the scenarios that apply
- the recipients

The provider returns its groups, or none. It's called with a short timeout. If it fails or runs out of time, it's logged and skipped, and the notification goes out without its groups.

### Attaching and switching off

- A provider returns only the groups that apply, and Supernotify attaches them, unless the group is switched off
- Every group, from any provider, has a switch, `switch.supernotify_action_group_<name>`, so a group can be turned off without changing config or uninstalling anything
- The call, a scenario or a rule can still name a group to add it, or leave it out, as now
- The archive records which provider gave each group, as `delivery_provenance` does for deliveries

### Handling taps

A provider registers a handler for its own actions, by prefix. Supernotify passes the tap to that handler, with the person who tapped it and the notification's id ([RFC0009](0009-notification_ids.md)). It does this for every way a tap comes back: `mobile_app_notification_action`, the `action_event` of a Generic delivery, Telegram callbacks and, later, HTML5 clicks. A provider then works on every transport that shows buttons without handling each one itself. Providers that listen for `mobile_app_notification_action` today keep working.

## Examples

| Provider | Groups | When |
|---|---|---|
| AutoArm | *Disarm*, *Arm away*, *Reset* | Each one only where it would change the alarm's state, and only on notifications whose `source` is a camera, motion, door or window sensor. It would also take over AutoArm's own action handler |
| Camera AutoNotify | Camera on, off, PTZ presets | On notifications with that camera in `media`, using what the camera can do |
| Appliance AutoNotify | *Return to dock*, *Pause* for a robot vacuum | On that appliance's notifications, using what it supports |
| A user's script | Anything | Whenever the script says so |

### The AutoNotify integrations need little change

Camera and Appliance AutoNotify only add buttons to the notifications they send, so the existing interface already covers them: `actions` in the call, worked out from what the device can do, and a listener for `mobile_app_notification_action`. Becoming providers would give them a switch for each group, taps from Telegram and Generic for free, and their buttons on other notifications about the same camera or appliance. None of that is needed to start, so they can move over later, or not at all.

AutoArm is the case that needs this. Its buttons belong on notifications from many causes and many senders, and only it knows which ones apply.

## Alternatives

- **YAML only**: a scenario with conditions on the alarm state and templated action groups. This works now for those who write YAML, but repeats the provider's logic in every install, and can't be set up from the UI
- **Rules**: a rule from [RFC0013](0013-rules.md) can already give back action groups. A provider could be one more kind of delegated rule, but rules are set up by the user, where a provider comes with its integration
- **Events**: Supernotify fires an event asking for groups and waits for replies. This needs no Python contract, but adds a round trip to every notification and has no clear end to the wait

## Questions for review

- Should groups be worked out once for each notification, or for each recipient? AutoArm only takes button presses from some users, so offering *Disarm* to a guest's phone is wrong. Working them out for each recipient fixes that, at a cost on a busy notification
- How should button limits be shared, such as Telegram's 5, and what order should groups from different providers go in?
- How should a provider's action names be kept apart from others', and from `SUPERNOTIFY_` actions? AutoArm's `ALARM_PANEL_DISARM` is also the example name in Supernotify's docs
- Should a provider's groups be switched on as soon as it's installed, or wait for the user to switch them on? A *Disarm* button suddenly appearing on every camera notification is a surprise, if a useful one
- How should the platform contract be versioned, since the provider can't import a Supernotify type to check against?
- `mobile_app_notification_action` can be fired by anything that can fire events ([Snooze Events](../../help/roadmap.md#snooze-events)). Should Supernotify check the tap against the notification it was sent on before passing it to a provider?
