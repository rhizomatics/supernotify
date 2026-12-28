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
in *Settings > Helpers* with a form, the same scenarios can change other actions such as `light.turn_on`, and choosing a
delivery is kept apart from changing one.

The helpers come from a small separate integration. Supernotify asks it which scenarios apply, and supplies the
forms for changing a notification. Without it, Supernotify works as it does now.

[Presets](./0014-presets.md) stay in Supernotify, separate from scenarios. They give people a good part of the benefit with
nothing else to install, and a scenario can use one instead of spelling out its changes. [Rules](./0013-rules.md) are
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
| **What changes?** | Delivery `chime_person`: the Christmas tune | Also send to phones. Delivery `phones`: the motion sound | Priority critical, and a tidier message |

*When?* is Home Assistant's own condition editor. *What changes?* has three parts, all optional:

| Part | Fields |
|---|---|
| **Change the notification** | *Use these presets*, priority, message, *Also send by*, *Don't send by*, *Send only by*, action groups, camera, *Don't send it at all* |
| **Change how it's delivered**, one for each delivery | Which delivery, priority, message, chime tune, phone sound and volume, phone icon |
| **Change any other action** | That action's own form. Nothing to do with Supernotify |

Changing how something is delivered never selects that delivery, as
[Principle 14](../design_principles.md) says. So *Christmas* changes the chime when there is one, and never adds one.

With presets, *Christmas* could be just its dates and the preset "Christmas chimes".

Each scenario has a sensor, for whether it applies now, and a switch. `apply_scenarios` names one in a call, as it does now.

## How it works

Supernotify uses scenarios at two points (3 and 2 in [Where a scenario can act](#where-a-scenario-can-act)):

- **As the notification arrives**, before anything is selected. It asks once which scenarios apply, giving the
  [condition variables](../../configuration/conditions.md#condition-variables) that YAML scenarios get now, such as `notification_message`,
  `notification_priority` and `occupancy`, and applies the changes to the notification
- **For each delivery, once selected**, it applies the changes for that delivery, where a YAML scenario's delivery `data`
  is applied now

Asking only once means every scenario is checked against the notification as it was sent, so one scenario can't set off
another.

Supernotify describes its forms in a file that the helper looks for, as Home Assistant does for an integration's diagnostics.
The fields are shared with `supernotify.notify`, so that priority, for example, is defined once. This interface stays private
between the two until it has proved itself.

If the helper is missing, slow or fails, the notification goes out unchanged, and the problem is logged. Which scenarios
applied, and what each changed, goes in the archive and debug trace, as
[Principle 17](../design_principles.md) requires.

### Where a scenario can act

There are four places to change a notification, or stop it:

| | Where | Good for | Cost |
|---|---|---|---|
| **1** | Around the call to `supernotify.notify`, in the automation | Works with no change to Supernotify, as for any action | Each automation has to be wrapped. Conditions can't use what only Supernotify knows, such as `occupancy` |
| **2** | Inside Supernotify, building the data for each delivery | How it's sent: tune, sound, a delivery's own priority. What YAML scenarios do now | Supernotify has to describe the fields |
| **3** | Inside Supernotify, asking which deliveries to use | Where it's sent, or not at all | The notification waits for the answer, so it needs a time limit |
| **4** | Around the final call a transport makes, such as `notify.mobile_app_phone` | Anything the other integration's action accepts, in its own form, with nothing for Supernotify to describe | Supernotify's own terms are gone: a chime tune is by then a call for each device, and a priority is each phone platform's settings |

All four would be the most flexible, and the most complex. **Recommended:**

- **2 and 3 together**, from one request as the notification arrives. The answer holds both kinds of change, and the changes for
  a delivery wait until it's selected
- **1 needs nothing built here**, but a scenario mustn't be applied twice, once around the call and again inside. For an
  integration that asks for itself, the wrapper should leave the call alone
- **4 later, if someone needs it**, and switched on for each delivery. Most final calls are already made without waiting for
  a result, so it can be fire and forget. A delivery with a `fallback` does wait, to see errors, so there the wrapper must wait
  too and pass errors back

A scenario can decide against the call altogether at any of them: at 1 and 3 nothing is sent, and at 2 and 4 that delivery isn't
used. Either way it's recorded as stopped by that scenario, never as a failure, and at 4 a `fallback` isn't tried.

### When scenarios disagree

- *Don't send it at all* wins over everything
- *Don't send by* wins over *Also send by*, as `false` wins now
- *Also send by* and action groups from several scenarios are combined
- If two set the same field, such as priority, a rank decides. It's only needed for that
- A preset used by a scenario counts as that scenario's own changes. Fields filled in on the scenario win over its presets

What a call asks for itself needs a decision, see [Open questions](#open-questions).

### Keeping other products possible

Two ideas should stay open: a notification engine shared as a library ([RFC0018](./0018-shared-library.md)), and a simpler,
separately branded integration built on it, about discovery and defaults ([RFC0016](./0016-autonotify.md)). So:

- **The engine takes changes as plain data**, and never knows where they came from. Asking the helper is done by the
  integration around it. Presets and scenarios give the engine the same shape
- **Presets and the description of the forms belong to the engine**, so any integration built on it can offer them
- **A scenario's change is to "a notification"**, not to Supernotify by name, so it isn't lost by moving to the simpler
  integration, or when both are installed
- **The simpler integration has presets and doesn't need scenarios.** It would find the helper if it's there, as Supernotify does

## Moving from YAML

| In a YAML scenario | As a helper |
|---|---|
| A delivery with `enabled: true`, or no `enabled` | *Also send by*, and a delivery change if it has any `data` |
| `enabled: false` | *Don't send by* |
| Empty `enabled:` | A delivery change only |
| `.*` off, and some named deliveries on | *Send only by* |
| `.*` off, alone | *Don't send it at all* |
| Part of a name, such as `alexa_.*` | No equivalent: list the deliveries |
| `message_template` and `title_template`, such as for [Alexa whispering](../../recipes/alexa_whisper.md) | The message in a delivery change. Now several scenarios' templates apply in turn, each to the last one's result, and with a rank only one would |
| `notify_entity` | No equivalent |

Against one real set of 26 scenarios, checked on paper, 22 need only *Change the notification*, or no change at all, and
the other 4 need *Change how it's delivered*. None needs a YAML box, though many conditions are still templates.

YAML and helper scenarios work side by side while people move. YAML scenarios are deprecated only once both kinds of change
are released and there's a way to copy existing ones over.

## What has been tried

A throwaway helper and a changed copy of Supernotify, on Home Assistant 2026.12.3, with real `supernotify.notify` calls to a
stand-in chime and phone. Simplified versions of the four hardest scenarios, made with these forms, all reached the final call:

- A Christmas tune, only when the chime was already selected
- Low priority for the phone alone, with the chime still at medium
- A phone added, with its own sound
- A phone added at low priority with an icon, and the chime left out

Changing the message and priority, and stopping a notification, worked too. Not tried: *Send only by*, a message for one delivery, camera, volume, rank,
and Supernotify Cards.

Problems found:

- **A saved change is hard to read.** Home Assistant shows only its values, so adding phones and leaving out the chime
  reads "phones · chime_person". The form needs a plain summary of its own
- **Each scenario takes two rows** in the list of helpers, for its sensor and its switch
- **Supernotify's full notify form doesn't suit this.** It was tried first: it's long, and fills in *Delivery* and
  `dry_run` unasked, so a change of priority would have fixed the deliveries too. Hence the short forms
- **Conditions must be stored as typed**, since Home Assistant's condition selector gives back parsed templates, which can't be saved

## Effect on existing decisions

| Decision | Now | With this |
|---|---|---|
| [RFC0013 - Rules](./0013-rules.md) | A new UI alternative to scenarios | Withdrawn, replaced by this one. Handing the outcome to a script or AI Task moves to the new integration |
| [RFC0014 - Presets](./0014-presets.md) | Canned parts of a call, applied by a call or a rule | Stays. Applied by a call or a scenario |
| [RFC0016 - AutoNotify](./0016-autonotify.md) | Its second phase adds rules | Presets and groups only, with scenarios from the helper if it's installed |
| [Principle 3](../design_principles.md), and [Extended UI Configuration](../../help/roadmap.md) | Scenarios stay in YAML, as the full-power option | Scenarios move to the UI. Deliveries stay in YAML |
| [Principle 15](../design_principles.md) | Covers presets and rules. The call's own values win | Scenario helpers in place of rules, once the question about the call is settled |

The principles are to be changed when this RFC is accepted.

## Supernotify Cards

[Supernotify Cards](https://github.com/lollox80/supernotify-cards), by @lollox80, shows scenarios and switches them on and
off. It finds them by entity name, `switch.supernotify_scenario_*` and `binary_sensor.supernotify_scenario_*`, and asks
Supernotify for the detail with actions such as `enquire_active_scenarios`. Helpers have neither, so they'd be missing.

Proposed: `enquire_scenarios` and `enquire_active_scenarios` include the helpers, with the entity IDs of each one's sensor and
switch, and cards use those rather than names. To be agreed with @lollox80 before the first release.

## Phasing

1. **Presets**, in Supernotify, as [RFC0014](./0014-presets.md). Suggested first: useful without the new integration, wanted
   for AutoNotify too, and they settle the shape that scenarios give back
2. **Change the notification**: the helper with its sensor and switch, Supernotify using it as each notification arrives, the
   `enquire` actions, and the trace
3. **Change how it's delivered**
4. **Copy YAML scenarios over**, then deprecate them
5. **Prompts and scripts**: an AI Task or script answering *When?* or *What changes?*, with a time limit, and only for the
   fields the scenario allows. RFC0013 had a basic AI rule as its first phase, so this puts that later

Changing the final call (4 above) isn't in any phase yet.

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
  [Where a scenario can act](#where-a-scenario-can-act)

## Open questions

1. **Which of the four places?** Suggested: 2 and 3 first, 1 as it comes, and 4 only if needed
2. **When does the call win over a scenario?** Now, a delivery named in the call survives a scenario's `false`, and `data`
   in the call wins over a scenario's. *High risk* has to override the call's message and priority, or it does nothing.
   Suggested: a scenario wins for message and priority, the call wins for deliveries it names and `data` it gives, and *Don't
   send it at all* always wins. The test let scenarios win for deliveries too
3. **Can a preset change a delivery by name?** RFC0014 is mostly about transports. *Christmas* changes `chime_person` and not
   other chimes, so as a preset it would need to name a delivery
4. **Is losing partial wildcards and a scenario's own notify entity acceptable?**
5. **What about `require_scenarios` and `constrain_scenarios`?** They should cover helpers as well, but this hasn't been worked out
6. **Should message templates from several scenarios still be combined?** For example, whispering and a sound effect together
7. **What are the helper integration and its domain called?** "Scenario" is only settled as the word for each helper

## Decisions

- 2026-12-28: Presets stay separate from scenarios. They give people part of the benefit without a new integration, and
  scenarios can use them as a shortcut. So presets aren't replaced by scenarios with no conditions, as first recommended here
- 2026-12-28: Rules are replaced by the new integration, rather than built in Supernotify
- 2026-12-28: A shared engine library, and a separately branded, simpler alternative, are both kept possible. Neither is
  committed to
- 2026-12-28: A scenario can decide that the action isn't called at all
