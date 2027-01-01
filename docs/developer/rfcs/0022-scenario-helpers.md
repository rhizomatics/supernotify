# RFC0022 - Scenario Helpers

| Raised | Status | Closed | Implementation |
|---|---|---|---|
| 2026-12-28 | Draft | | Throwaway test only, not in any branch |

By Jey Burrows.

See also [Issue 166](https://github.com/rhizomatics/supernotify/issues/166), on deliveries and scenarios in the UI, and the
[Action Modifier project](https://hq.rhizomatics.org.uk/projects/proposed/action-modifier/), for the parts that aren't only
about notifications.

## Summary

Make scenarios in the UI, as Home Assistant helpers, and in time retire the YAML ones.

A scenario keeps its name and its job: *in this situation, change the notification like this*. What's new is that it's made
in *Settings > Helpers* with a form, the same scenarios can change other actions such as `light.turn_on`, and it's about
transports and presets, not deliveries. YAML deliveries aren't carried over into it.

The helpers come from a small separate integration. Supernotify asks it which scenarios apply, and supplies the
forms for changing a notification. Without it, Supernotify works as it does now.

[Presets](./0014-presets.md) stay in Supernotify, separate from scenarios. They give people a good part of the benefit with
nothing else to install, by customizing a transport, such as HTML e-mail with a template. A scenario can use one instead of spelling out its changes. [Rules](./0013-rules.md) are
replaced by the new integration.

## Motivation

- Scenarios are the largest part of Supernotify that still needs YAML, and the most useful part for people who don't write any
- An entry under a scenario's `delivery:` does two jobs, told apart by whether `enabled` is there, empty or missing. That
  caught out a Christmas chime in [#357](https://github.com/rhizomatics/supernotify/issues/357), which then chimed for everything
- The situations aren't only about notifications. "Bedtime" is as useful to lights as to phones

## What people see

A scenario has a name and two questions:

| | Christmas | Motion | High risk |
|---|---|---|---|
| **When?** | 1 December to 7 January | Empty: only when a call names it | The message says "high risk" |
| **What changes?** | Instead of *Visitor chime*, use *Sleigh bells* | Mobile push, on: preset "Motion sound" | Priority critical, and a tidier message |

*When?* is Home Assistant's own condition editor. *What changes?* has three parts, all optional:

| Part | Fields |
|---|---|
| **The notification**, whatever it's sent by | *Use these presets*, priority, message, title, *Also send to*, *Instead of … use …*, action groups, camera, *Don't send it at all* |
| **A transport**, as many as needed | Which transport, or one use of it such as *E-mail: HTML*, *Use it*, and a preset for it. Its other settings are in the preset |
| **Any other action** | That action's own form. Nothing to do with Supernotify |

*Use it* is one more setting of the transport, with three choices:

| Use it | Means |
|---|---|
| **If it's already being used** (default) | Change it, but never add it |
| **On** | Send by it as well |
| **Off** | Don't send by it |

The default is always shown, never implied by something left out, so a preset for quiet phones at bedtime never sends to
a phone that wasn't being sent to ([Principle 14](../design_principles.md)). *Off for all others* turns off every transport not listed.

Each scenario has a sensor, for whether it applies now, and a switch. `apply_scenarios` names one in a call, as it does now.

### Transports and presets, not deliveries

Notifications pick transports, and presets customize them. There are no custom or default deliveries to know about. A preset
that sets e-mail to HTML with a template does what a second e-mail delivery does now.

- **Existing YAML deliveries keep working**, for those who have them, but scenario helpers and presets don't offer them
- **A change to a transport also applies to YAML deliveries that use it**, its default preset included, so that people can move a
  piece at a time
- **Several deliveries on one transport become presets**, except for chimes, below

### Presets and defaults

A transport works with defaults found automatically. Beyond those, a preset is the only configuration it has, and one can be
marked as the **default preset** for its transport, used whenever that transport is. So:

- The *Delivery Defaults* now on a transport's own form move to its default preset, leaving whether the transport is used and
  how it connects. Existing ones have to be carried over
- With no default preset, a transport works as it does unconfigured
- A default preset doesn't switch its transport on or off. That stays with the transport

### Chimes

This depends on chimes moving out of YAML, in [RFC0023](./0023-chimes.md). The [roadmap](../../help/roadmap.md#chime) has chime aliases becoming notify
entities, and there has to be a way to create them in the UI, each with its sounds and what plays them: a doorbell,
Santa's sleigh bells, a gong, *dive-dive-dive*.

A chime is then something to send to, and is picked like any other notify entity. That's how a scenario changes one chime
and not the others:

- *Also send to* adds a chime, such as the sheep chime when the message mentions sheep
- *Instead of … use …* swaps one, and does nothing if it isn't being sent to. It could swap any notify entity

Two details matter:

- **Swaps come last, and once.** One scenario may add the visitor chime, and *Christmas* then has to swap it. A swap's result
  is never swapped again
- **Adding a chime mustn't stop anything else.** Recipients are used by default only when nothing gives a target
  ([Principle 15](../design_principles.md)), so a chime added by a scenario must not count as one, or phones would go quiet

A swap changes every use of that chime, so a chime named for its purpose, *Visitor chime*, is easier to change than *Gong*.

### Using a transport more than once

One notification can use a transport in several ways, each with its own preset:

- **HTML mail for whoever is trying it out**, and regular mail for everybody else in the house
- **Generic**, where each preset calls a different action, so has nothing to do with the others

So a scenario can pick a transport, meaning every use of it, or one use, such as *Generic: garden lights*. Turning off the one leaves
the rest alone.

The rule for telling them apart (suggested): **nobody gets the same notification twice by one transport.**

- A preset with its own recipients is used for them, and the transport's usual settings for everyone else. That covers HTML mail
- Two presets for the same person or device don't make two messages. The one with the higher [rank](#rank) is used, so a preset for
  a motion sound replaces the usual one and doesn't send a second push
- Generic presets that call different actions are always separate. Generic has no default preset, as it does nothing without one

Choosing a preset on a recipient, in place of the YAML under their *Delivery Overrides*, would be another way to do the first.

### Limits

To keep both the code and the forms manageable (suggested):

- **Presets don't contain presets**, as [RFC0014](./0014-presets.md) says already, and scenarios don't set off scenarios
- **One default preset for each transport**, and it's only about that transport
- **One other preset for each person or device a transport sends to.** If several apply, one is used and the rest are recorded as not
  used
- **Two layers at most**, the default preset and the one chosen. A field in the chosen preset replaces the whole of that field

For YAML deliveries, where a change to a transport applies too:

- **The default preset takes the place of the transport's defaults**, so a delivery's own settings still win over it
- **A chosen preset can change only what a scenario can now**: `target`, `data`, and on or off
- **YAML scenarios are applied first, then the helpers**

So, from the weakest: automatic defaults, default preset, YAML delivery if there is one, chosen preset, the recipient's own
overrides, the call. That's [the order now](../../configuration/levels.md), with presets fitted in. A scenario's [rank](#rank) can
change where its own choices come.

## How it works

As the notification arrives, Supernotify asks once which scenarios apply, giving the
[condition variables](../../configuration/conditions.md#condition-variables) that YAML scenarios get now, such as
`notification_message`, `notification_priority` and `occupancy`. The answer has everything in it:

- **What's common to the notification** is applied first, before transports are selected
- **Each transport's *Use it*** then takes part in that selection
- **Swaps** are made once everything to send to is known
- **Each transport's other changes** are applied if it was selected

That order is Supernotify's business, and doesn't show in the form. Asking only once means every scenario is checked against
the notification as it was sent, so one scenario can't set off another.

Supernotify describes its forms in a file that the helper looks for, as Home Assistant does for an integration's diagnostics.
The fields are shared with presets and `supernotify.notify`, so that priority, for example, is defined once. This interface
stays private between the two until it has proved itself.

If the helper is missing, slow or fails, the notification still goes out, and the problem is logged, see
[By default or by exception](#by-default-or-by-exception). Which scenarios applied, and what each changed, goes in the archive and debug trace, as
[Principle 17](../design_principles.md) requires.

A scenario can decide that a transport isn't used, or that nothing is sent at all. Either is recorded as stopped by that
scenario, never as a failure, and no `fallback` is tried.

### Other places a scenario can act

Any action can be put inside the helper's wrapper, so two more places are possible. Neither is the usual way:

- **Around `supernotify.notify` in an automation: not recommended.** It gains nothing, as Supernotify asks for itself, and
  conditions there can't use what only Supernotify knows, such as `occupancy`. It will still happen, so the same scenario
  mustn't be applied twice: the wrapper leaves alone the actions of an integration that asks for itself
- **Around the final call a transport makes, such as `notify.mobile_app_phone`: for advanced use.** It's for people who want
  to change the call to another integration where Supernotify doesn't let them, or does it differently from how they'd like.
  The form is that action's own. Supernotify's own terms are gone by then: a chime tune is a call for each device, and a
  priority is each phone platform's settings. Off unless switched on for a transport, and explained in the
  [FAQ](../../help/faqs.md) and not in the main guide. Most final calls don't wait for a result, so it can be fire and forget,
  except with a `fallback`, where errors must be passed back

### By default or by exception

Houses work in one of two ways, set now by *Default inclusion*, and scenarios have to suit both:

| | Nothing asked for | Scenarios mostly | If no scenario applies |
|---|---|---|---|
| **By default** | Sent by the usual transports | Turn transports off, or change them | It's sent as usual |
| **By exception** | Not sent | Turn transports on | It isn't sent, and that's right |

By exception, a transport is only ever on because a scenario or the call says so. That makes two things matter more:

- **A failure mustn't look like silence.** If the helper is missing, slow or broken, no scenario turns anything on, and sending the
  notification "unchanged" would send nothing, an intruder alert included. So critical notifications need a fallback: with no
  answer, they're sent as if by default, and a repair is raised. Others follow the house's usual way, so by exception aren't sent
- **Blocking critical on purpose still works.** Some people have noisy critical notifications that they don't want. A scenario that turns
  one off is an answer, not a failure, so it's respected. Only when there's no answer could a blocked one get through.
  Suggested: a setting for what's sent without an answer, *critical* (the default), *everything* or *nothing*. Snoozing is
  Supernotify's own, so holds either way
- **Not being sent has to be explained.** The archive says whether no scenario applied, a scenario turned it off, or there was
  no answer

### Rank

A ranking scheme settles what happens when scenarios disagree with each other, or with the call. It covers turning transports on
and off as well as values. Suggested, with three levels to pick from and no numbers:

| Rank | Beats | For example |
|---|---|---|
| **Suggest** | Only the defaults | "Usually, announce it" |
| **Normal** (default) | Suggest | Most scenarios. The call still wins where it asks for something itself |
| **Insist** | Everything, the call included, unless the call is `fixed` | *High risk* setting the priority. *Red alert* turning on every transport |

- **Each thing is settled separately**: the priority, each use of a transport, its preset. A scenario can win on one and lose on
  another
- **On and off are ranked too.** Now, off always wins, and there's
  [no way for a scenario to say otherwise](../../usage/notifying.md#when-scenarios-disagree). With this, *Red alert* insisting on phones
  beats *Quiet* turning them off
- ***Don't send it at all*** is turning everything off, so it's ranked in the same way, and *Insist* on a transport beats a
  *Normal* one
- **At the same rank**, off beats on, as now, on beats *if it's already being used*, and the higher priority wins. For anything
  else the first by name is used, and a repair suggests changing a rank
- **Messages are the exception.** Every call has one, so a scenario that changes it always wins over the call, and rank only
  matters between scenarios
- **Lists are combined**, not ranked: action groups, and what's in *Also send to*
- **A preset has no rank.** It takes that of the scenario or call using it, and fields filled in on the scenario win over its presets
- **A transport's own priority or message** wins over the notification's, for that transport

This has to fit with what's there already, and isn't settled. `fixed` is used in two places now:

| Setting | Where | Means | With ranks (suggested) |
|---|---|---|---|
| `delivery_selection: fixed` | The call | Use only what the call names. No scenario or recipient adds or removes any | Stays, and beats *Insist* for which transports are used |
| `target_usage: fixed` | A delivery or transport | Send only to its own targets, whatever the call says | Stays, as a transport setting. Scenarios don't change it |

So `fixed` is a way to say "leave this alone", and rank decides between everything that isn't. A scenario could be given its own
`fixed` in place of *Insist*, but the word would then have a third meaning.

[RFC0008](./0008-target_groups.md) considered numbers from 1 to 100 for targets, with 60 for the call. The three levels could
be stored as numbers on that scale, so that one scheme does for both.

### Keeping other products possible

Two ideas should stay open: a notification engine shared as a library ([RFC0018](./0018-shared-library.md)), and a simpler,
separately branded integration built on it, about discovery and defaults ([RFC0016](./0016-autonotify.md)). So:

- **The engine takes changes as plain data**, and never knows where they came from. Asking the helper is done by the
  integration around it. Presets and scenarios give the engine the same shape
- **Presets and the description of the forms belong to the engine**, so any integration built on it can offer them
- **A scenario's change is to "a notification"**, not to Supernotify by name, so it isn't lost by moving to the simpler
  integration, or when both are installed
- **No YAML deliveries or chime transport in scenarios or presets**, as the simpler integration won't have them
- **The simpler integration has presets and doesn't need scenarios.** It would find the helper if it's there, as Supernotify does

## Moving from YAML

Deliveries come first: each custom one that a scenario uses becomes a transport with a preset, or a chime. Then, for the scenario:

| In a YAML scenario | As a helper |
|---|---|
| A delivery with `enabled: true`, or no `enabled` | Its transport *On*, with the preset, and any other changes |
| `enabled: false` | Its transport *Off*. That's all of the transport, so turning off one of several deliveries has no equivalent |
| A chime delivery | *Also send to* that chime |
| A different `chime_tune` | *Instead of … use …* |
| Empty `enabled:` | Its transport *If it's already being used*, with the changes |
| `.*` off, and some named deliveries on | Those transports *On*, and *Off for all others* |
| `.*` off, alone | *Don't send it at all* |
| Part of a name, such as `alexa_.*` | Often the transport itself, otherwise no equivalent |
| `message_template` and `title_template`, such as for [Alexa whispering](../../recipes/alexa_whisper.md) | The message for that transport, or a preset. Now several scenarios' templates apply in turn, each to the last one's result, and with a rank only one would |
| `notify_entity` | No equivalent |

One real set of 26 scenarios, checked on paper:

| Needs | Count | Running total |
|---|---|---|
| Nothing changed, only the sensor | 3 | 3 |
| Changes to the notification, and transports on or off | 11 | 14 |
| A preset as well | 3 | 17 |
| Chimes as notify entities | 9 | 26 |

None needs a YAML box, though many conditions are still templates. One loses its own notify entity. A third of them wait for
chimes. This house works by exception, so nearly all of them turn transports on.

YAML and helper scenarios work side by side while people move. YAML scenarios are deprecated only once transports, presets and
scenario helpers are all released, and there's a way to copy existing ones over.

## What has been tried

A throwaway helper and a changed copy of Supernotify, on Home Assistant 2026.12.3, with real `supernotify.notify` calls to a
stand-in chime and phone. This was before the change from deliveries to transports, so its forms named deliveries.
Simplified versions of the four hardest scenarios, made with those forms, all reached the final call:

- A Christmas tune, only when the chime was already selected
- Low priority for the phone alone, with the chime still at medium
- A phone added, with its own sound
- A phone added at low priority with an icon, and the chime left out

Changing the message and priority, and stopping a notification, worked too. Not tried: transports with presets, swapping a chime, turning off all
others, a message for one transport, camera, volume, rank, and Supernotify Cards.

Problems found:

- **A saved change is hard to read.** Home Assistant shows only its values, so adding phones and leaving out the chime
  reads "phones · chime_person". The form needs a plain summary of its own
- **Each scenario takes two rows** in the list of helpers, for its sensor and its switch
- **Supernotify's full notify form doesn't suit this.** It was tried first: it's long, and fills in *Delivery* and
  `dry_run` unasked, so a change of priority would have fixed the deliveries too. Hence the short forms
- **A form can't change with the transport picked.** The list control used has the same fields for every entry, so a chime tune
  is offered for e-mail too. It's one reason a transport's settings are only in presets, whose form can fit the transport
- **Conditions must be stored as typed**, since Home Assistant's condition selector gives back parsed templates, which can't be saved

## Effect on existing decisions

| Decision | Now | With this |
|---|---|---|
| [RFC0013 - Rules](./0013-rules.md) | A new UI alternative to scenarios | Withdrawn, replaced by this one. Handing the outcome to a script or AI Task moves to the new integration |
| [RFC0014 - Presets](./0014-presets.md) | Canned parts of a call, applied by a call or a rule | Stays. Applied by a call or a scenario, and customizes transports, not YAML deliveries |
| [RFC0016 - AutoNotify](./0016-autonotify.md) | Its second phase adds rules | Presets and groups only, with scenarios from the helper if it's installed |
| [Principle 3](../design_principles.md), and [Extended UI Configuration](../../help/roadmap.md) | Scenarios stay in YAML, as the full-power option | Scenarios move to the UI. YAML deliveries stay for those who have them, but the new scenarios and presets don't use them |
| [Principle 15](../design_principles.md) | Covers presets and rules. The call's own values win | Scenario helpers in place of rules, once the question about the call is settled |

The principles are to be changed when this RFC is accepted.

## Supernotify Cards

[Supernotify Cards](https://github.com/lollox80/supernotify-cards), by @lollox80, shows scenarios and switches them on and
off. It finds them by entity name, `switch.supernotify_scenario_*` and `binary_sensor.supernotify_scenario_*`, and asks
Supernotify for the detail with actions such as `enquire_active_scenarios`. Helpers have neither, so they'd be missing.

Proposed: `enquire_scenarios` and `enquire_active_scenarios` include the helpers, with the entity IDs of each one's sensor and
switch, and cards use those rather than names. To be agreed with @lollox80 before the first release.

## Phasing

1. **Presets that customize transports**, with a default for each, in Supernotify, as [RFC0014](./0014-presets.md). Now needed
   first, as scenarios rely on them in place of deliveries. Useful without the new integration, and wanted for AutoNotify too
2. **Chimes as notify entities**, created in the UI. Also useful alone, and wanted for AutoNotify. It can go alongside 1 or
   3, but YAML scenarios can't be retired without it. See [RFC0023](./0023-chimes.md)
3. **Scenario helpers**: the helper with its sensor and switch, changes to the notification and to transports together, the
   `enquire` actions, and the trace
4. **Copy YAML scenarios over**, then deprecate them
5. **Changing the final call**, for advanced use, with an FAQ entry
6. **Prompts and scripts**: an AI Task or script answering *When?* or *What changes?*, with a time limit, and only for the
   fields the scenario allows. RFC0013 had a basic AI rule as its first phase, so this puts that later

## Alternatives

- **Rules, as planned** in RFC0013. Nothing else to install, but a new idea next to scenarios, which stay in YAML, and no use to
  anything but notifications
- **Scenarios in place of presets too**, as a scenario with *When?* left empty. One idea fewer, but then nobody gets any of this
  without the second integration. Turned down, see [Decisions](#decisions)
- **Scenario forms inside Supernotify**, as config subentries. Also nothing else to install, and a fallback if a second
  integration proves too much to ask. Again only for notifications, and it adds to an already long integration page
- **A YAML editor in the UI**, as [#337](https://github.com/rhizomatics/supernotify/issues/337) did for deliveries. Good for
  people who already have YAML, but keeps `enabled` and its three meanings
- **Only changing the final call** to the phone or speaker. Not enough alone, see
  [Other places a scenario can act](#other-places-a-scenario-can-act)

## Open questions

1. **How do [ranks](#rank) fit with `fixed`**, and are three enough?
2. **Without an answer from the helper, is critical the right default** for what's still sent by exception?
3. **Is *nobody gets it twice by one transport* the right [rule](#using-a-transport-more-than-once)?** It means one person can't get both
   HTML and plain mail to compare, unless they have two addresses
4. **What happens to the parts of *Delivery Defaults* that aren't about how something is sent?** Its conditions, when it's included, and
   how its targets are used have no place in a preset. Suggested: they stay on the transport, under *Advanced*
5. **Is losing partial wildcards and a scenario's own notify entity acceptable?** For the notify entity, [#473](https://github.com/rhizomatics/supernotify/issues/473)
   suggests not. It asks for a notify target for alerts, with its own choice of transports, for integrations that can only call a notify
   target. Nothing here or in [RFC0014](./0014-presets.md) replaces it: such a caller can't name a scenario or preset, conditions
   can't see which notify entity was called, and a [target group](./0008-target_groups.md) is only a list of targets. Suggested:
   an optional notify entity on a preset, which sends with that preset, and needs no second integration
6. **What about `require_scenarios` and `constrain_scenarios`?** They should cover helpers as well, but this hasn't been worked out
7. **Should message templates from several scenarios still be combined?** For example, whispering and a sound effect together
8. **What are the helper integration and its domain called?** "Scenario" is only settled as the word for each helper
9. **Where do a delivery's `fallback` and `tracking` go?** They're set on YAML deliveries, and neither presets nor scenarios have an
   equivalent, so "push, and announce it if that fails", the other half of [#473](https://github.com/rhizomatics/supernotify/issues/473), still needs YAML

## Decisions

- 2026-12-28: Presets stay separate from scenarios. They give people part of the benefit without a new integration, and
  scenarios can use them as a shortcut. So presets aren't replaced by scenarios with no conditions, as first recommended here
- 2026-12-28: Rules are replaced by the new integration, rather than built in Supernotify
- 2026-12-28: A shared engine library, and a separately branded, simpler alternative, are both kept possible. Neither is
  committed to
- 2026-12-28: A scenario can decide that the action isn't called at all
- 2026-12-28: Changes are split into what's common to the notification and what's for one transport, with on or off as one more
  setting of the transport. Choosing deliveries and changing their data aren't separate steps, since a scenario for one transport
  usually does both
- 2026-12-28: YAML deliveries aren't brought into scenario helpers or presets. Notifications pick transports, and presets
  customize them, in place of custom and default deliveries
- 2026-12-28: Wrapping `supernotify.notify` isn't recommended, but can happen, since any action can be wrapped
- 2026-12-28: Changing a transport's final call is kept, as an edge case for advanced use, documented in the FAQ
- 2026-12-28: Chimes are to be notify entities created in the UI, in place of YAML chime aliases, and scenarios pick them as such.
  Retiring YAML scenarios depends on it
- 2026-12-28: A preset is the only configuration a transport has beyond its automatic defaults, and one can be marked as the
  transport's default. A scenario's own form has no transport settings
- 2026-12-28: A change to a transport, its default preset included, also applies to YAML deliveries that use it. How far these can
  be combined and nested is to be limited, to keep the code and the forms manageable
- 2026-12-29: A notification can use a transport more than once, such as HTML mail for one person and regular mail for the rest, or
  several unrelated uses of Generic
- 2026-12-29: A ranking scheme decides between scenarios and the call, and covers scenarios turning transports on and off. It has to suit
  houses that notify by default, and those that notify only when a scenario says so
- 2026-12-29: Critical notifications need a fallback for when scenarios can't be asked, without getting in the way of people who
  block noisy critical ones on purpose
