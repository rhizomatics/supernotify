# RFC 0008: Target Groups

| Raised | Status | Closed | Implementation |
|---|---|---|---|
| 2026-10-06 | Ready for Review |  |  |

2026-10-06 · Jey Burrows

## Problem

Supernotify features the ability to supply a mixed list of targets and work out what goes where. However repeated notifications might need the same mixed list of targets causing duplication and targets to be missed. There is also no easy way from Home Assistant context that expect a notify entity to use that list of targets.

The group functionality in Home Assistant isn't useful since it expects and homogeneous set of entity_ids, and Supernotify may have a mix of email addresses, phone numbers, entity ID from different platforms and custom IDs.

## Solution

A new Config Entry in the UI, with no YAML counterpart, that looks as much like a HA group as possible but without the constraint on what can be added.

Instead the UI and validation is geared towards the transports active for this installation, and any address types or prefixes they may have.

Target Groups become notify entities, and can be referenced in notify calls like any other entity, and get expanded as early as possible in pipelines, since they may have targets across multiple transports.

Target Groups will be designed primarily for the proposed simpler world of [RFC0016 - AutoNotify](./0016-autonotify.md)

### Auto Generated

Target group created for the implicitly added recipients, so easy to supplement these rather than replace.

Supernotify already does something similar with Alexa if configured, an `alexa_devices_speak_all` which is really a target group disguised as a delivery.

### Lifecycle

Target groups update themselves if entities within them are subsequently removed from Home Assistant.

### Enhancements

Wildcard target groups, that auto expand based on wildcarded entities

It seems unlikely that a statically maintained AI target group has much value, since there will likely be a very constrained set of notify entities to choose from, and a very unconstrained set of external identifiers like email or telegram.

There might be scope for a dynamic AI target group, which generates targets based on a static prompt and the current entity/condition variable context.

### Complications

#### Self-describing vs incomplete groups

Some target types have a 1:1 relationship with a transport (though not necessarily with a delivery, but not worse than 1:M). So given a target group, it is directly computable what deliveries to make.

Other target types may be ambiguous, and match multiple transports, so only make sense in context of a set of transports, implicit or otherwise.

So for example, a target group with a telegram channel in it could mean that telegram added to deliveries even if its not implicit, since its in the first category, whereas other targets would be ignored if they don't happen to match a delivery.

#### Priority, Merging, Rank

An earlier proposal centred around use of scenario, and need for 'target usage' and 'target priority'.

The current proposal is simply a list of targets, to make repeated calls easier.

Any complication on fixed targets, or other merge/override/ranking concerns, belongs in rules or scenarios that apply groups (and would apply equally to any non-group targets they provided).

#### Example

In this example, notifications are restricted to the 3 targets. Other targets will get ignored because of the `fixed` and if there's another `fixed` set of targets it will get ignored if rank less than `100`.

```yaml
scenarios:
   parents_only:
      targets:
        - person.mum
        - person.dad
        - notify.dads_study_alexa_announce
       target_usage: fixed
       target_rank:  100
```

## Alternatives Considered

### Scenario Targets

Add a target keyword to scenario which allows the same set of target definitions as used on an action and elsewhere. Since scenarios can also be Notify Entities,this means it becomes very easy to target that whole group from any automation, Alert, script, etc.

#### Complications

If there are multiple scenarios with targets or the scenario is applied to an action and/or delivery they may also have targets. To resolve that a scenario, we also have a **Target Priority**, which is a new concept introduced for this change, and the existing **Target Usage**

A **Target Rank** is a number from `1` to `100` with the default being `40` for `delivery` configurations and `60` for action data. which applies to regular actions and deliveries scenarios can be made with a rank anywhere in that range to determine which ones in a replace or merge scenario.

If two or more scenarios are ambiguous, raise a repair and suggest tuning so one has rank raised or lowered.

The target rank mechanism would be extended to all other target sources, e.g. if a delivery conflicted with an action.

#### Quandaries

- What if one thing is `target_usage: fixed` and another is `target_usage: merge_always`?
  - Could be 2 scenarios clashing, or scenario and delivery, or scenario vs delivery vs action (service) data
  - What if the `merge_always` out-prioritizes the `fixed`?
  - Use case
    - bcc delivery that adds an email address to an archiving mailbox, and this is the only thing with target priority 100.
    - delivery has `merge_always` with max rank, which merges onto the fixed

Should the priority and usage be in the scenario or rule rather than the group? So group is a pure group?

### HA Groups

Provide a Supernotify implementation of the modern [Group Integration](https://www.home-assistant.io/integrations/group/)

Groups appear to be too restrictive in only allowing entities.

## Reference

- `no_action` - Only uses the Delivery target if there's no target on the notification action call
- `no_delivery` - Only uses the Delivery target if there's no target applicable to this delivery
- `merge_delivery`- Combines the targets in the Delivery with any on the action call, only where delivery already has a target
- `merge_always` - Combines the targets in the Delivery with any on the action call, or if there's
  no target on the notification, it defaults to the Delivery target
- `fixed` - Only ever delivers to the targets in the Delivery config, ignoring any direct or indirect (for example `person_id`) in the action call


| Low Rank/High Rank | no_delivery | no_action | fixed       | merge_always | merge_delivery         |
| ------------------ | ----------- | --------- | ----------- | ------------ | ---------------------- |
| no_delivery        | *combine*   | *combine* | fixed(high) | *combine*    | *combine*              |
| no_action          | *combine*   | *combine* | fixed(high) | *combine*    | *combine*              |
| fixed              | fixed(low)[1]  | fixed(low)[1] | fixed(high) | *combine*    | *combine*              |
| merge_always       | *combine*   | *combine* | fixed(high) | *combine*    | *combine*              |
| merge_delivery     | *combine*   | *combine* | fixed(high) | *combine*    | *combine*              |

[1] fixed vs higher rank `no_delivery` or `no_action` is a no-op combine, i.e. there's no need for the back up no_delivery/no_action targets because targets provided by the `fixed` list
