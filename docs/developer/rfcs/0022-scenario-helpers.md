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
| **Change the notification** | Priority, message, *Also send by*, *Don't send by*, *Send only by*, action groups, camera, *Don't send it at all* |
| **Change how it's delivered**, one for each delivery | Which delivery, priority, message, chime tune, phone sound and volume, phone icon |
| **Change any other action** | That action's own form. Nothing to do with Supernotify |

Changing how something is delivered never selects that delivery, as
[Principle 14](../design_principles.md) says. So *Christmas* changes the chime when there is one, and never adds one.

Each scenario has a sensor, for whether it applies now, and a switch. `apply_scenarios` names one in a call, as it does now.

## How it works

Supernotify uses scenarios at two points:

1. **As the notification arrives**, before anything is selected. It asks once which scenarios apply, giving the
   [condition variables](../../configuration/conditions.md#condition-variables) that YAML scenarios get now, such as `notification_message`,
   `notification_priority` and `occupancy`, and applies the changes to the notification
2. **For each delivery, once selected**, it applies the changes for that delivery, where a YAML scenario's delivery `data`
   is applied now

Asking only once means every scenario is checked against the notification as it was sent, so one scenario can't set off
another.

Supernotify describes its forms in a file that the helper looks for, as Home Assistant does for an integration's diagnostics.
The fields are shared with `supernotify.notify`, so that priority, for example, is defined once. This interface stays private
between the two until it has proved itself.

If the helper is missing, slow or fails, the notification goes out unchanged, and the problem is logged. Which scenarios
applied, and what each changed, goes in the archive and debug trace, as
[Principle 17](../design_principles.md) requires.

### When scenarios disagree

- *Don't send it at all* wins over everything
- *Don't send by* wins over *Also send by*, as `false` wins now
- *Also send by* and action groups from several scenarios are combined
- If two set the same field, such as priority, a rank decides. It's only needed for that

What a call asks for itself needs a decision, see [Open questions](#open-questions).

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

This isn't a small addition. If accepted, it changes these:

| Decision | Now | With this |
|---|---|---|
| [Principle 3](../design_principles.md), and [Extended UI Configuration](../../help/roadmap.md) | Scenarios stay in YAML, as the full-power option | Scenarios move to the UI. Deliveries stay in YAML |
| [Principle 15](../design_principles.md) | Covers presets and rules. The call's own values win | Needs a line for scenario helpers, once the question below is settled |
| [RFC0013 - Rules](./0013-rules.md) | A new UI alternative to scenarios | Its conditions and fixed outcomes are what a scenario helper does. Scripts and AI Tasks would become other ways to answer *When?* or *What changes?* |
| [RFC0014 - Presets](./0014-presets.md) | Canned parts of a call, named in `preset` | A scenario with *When?* left empty, named in `apply_scenarios`. Its *Add*, *Remove* and *Delivery changes* are the same split as here |

**Recommended:** one idea, scenarios, in place of scenarios, rules and presets
([Principle 10](../design_principles.md)). RFC0014 would be withdrawn in favour of this one, and RFC0013 cut down to AI Tasks
and scripts. Target groups ([RFC0008](./0008-target_groups.md)) aren't affected.

What that gives up: presets and rules were to be set up inside Supernotify, with nothing else to install, and a preset could
hold targets and configure a transport without a delivery. Neither is covered here yet.

## Supernotify Cards

[Supernotify Cards](https://github.com/lollox80/supernotify-cards), by @lollox80, shows scenarios and switches them on and
off. It finds them by entity name, `switch.supernotify_scenario_*` and `binary_sensor.supernotify_scenario_*`, and asks
Supernotify for the detail with actions such as `enquire_active_scenarios`. Helpers have neither, so they'd be missing.

Proposed: `enquire_scenarios` and `enquire_active_scenarios` include the helpers, with the entity IDs of each one's sensor and
switch, and cards use those rather than names. To be agreed with @lollox80 before the first release.

## Phasing

1. **Change the notification**: the helper with its sensor and switch, Supernotify using it as each notification arrives, the
   `enquire` actions, and the trace
2. **Change how it's delivered**
3. **Copy YAML scenarios over**, then deprecate them
4. **Prompts**: an AI Task answering *When?* or *What changes?*, with a time limit, and only for the fields the scenario allows

## Alternatives

- **Rules and presets as planned**, in RFC0013 and RFC0014. Nothing else to install, but two new ideas next to scenarios, which
  stay in YAML, and no use to anything but notifications
- **Scenario forms inside Supernotify**, as config subentries. Also nothing else to install, and a fallback if a second
  integration proves too much to ask. Again only for notifications, and it adds to an already long integration page
- **A YAML editor in the UI**, as [#337](https://github.com/rhizomatics/supernotify/issues/337) did for deliveries. Good for
  people who already have YAML, but keeps `enabled` and its three meanings
- **Changing the final call** to the phone or speaker. Doesn't work: by then a chime tune is separate calls for each device,
  and priority is each phone platform's own settings

## Open questions

1. **Do scenarios replace rules and presets**, as recommended above?
2. **Is a second integration acceptable?** People would install it from HACS to get scenarios in the UI
3. **When does the call win over a scenario?** Now, a delivery named in the call survives a scenario's `false`, and `data`
   in the call wins over a scenario's. *High risk* has to override the call's message and priority, or it does nothing.
   Suggested: a scenario wins for message and priority, the call wins for deliveries it names and `data` it gives, and *Don't
   send it at all* always wins. The test let scenarios win for deliveries too
4. **Is losing partial wildcards and a scenario's own notify entity acceptable?**
5. **What about `require_scenarios` and `constrain_scenarios`?** They should cover helpers as well, but this hasn't been worked out
6. **Should message templates from several scenarios still be combined?** For example, whispering and a sound effect together
7. **What are the helper integration and its domain called?** "Scenario" is only settled as the word for each helper

## Decisions

None yet for this RFC.
