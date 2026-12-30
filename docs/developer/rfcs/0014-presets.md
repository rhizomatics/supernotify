# RFC 0014 - Presets

| Raised | Status | Closed | Implementation |
|---|---|---|---|
|  | Draft |  |  |

>[Discussion Thread](https://github.com/rhizomatics/supernotify/discussions/355)

[RFC0022 - Scenario Helpers](./0022-scenario-helpers.md) replaces the rules mentioned here. Presets stay, and a scenario can use one. See [Decisions](#decisions) for what has changed here since.

A UI-first alternative to the `DELIVERY_CUSTOMIZE_SCHEMA` used by scenario, delivery and transport defaults, only with the delivery selection, media attachments and mobile action groups.

A **preset** is almost everything a user might select on a `supernotify.notify` call, canned and reusable for multiple future notifications. It can be the entire thing, or just one field. The analogy is to presets on radios or home appliances like microwaves.

These may have a subset of the full power available to the YAML based concepts where not feasible to deliver in ConfigFlow UI or complexity compromises usability.

They will also be selectable on `supernotify.notify` calls, so a user can select a single preset, a collection of presets, or one or more presets plus the regular fields (the latter taking precedence).

## Precedence

Presets have no rank other than the order of application, so a list of presets in an action call is has meaningful order. For rules, the rank is applied to the rule not the preset - for each rule, the presets are applied in the order provided inside the rule, with later presets overriding earlier ones.

One variation from the UI as presented by `supernotify.notify` is that it is explicit if a preset adds a transport, modifies one or suppresses it.


## What Will Not Do that Deliveries Do

- `action`
  - Where transports support or need a configurable action, this will be passed as an `option` instead
- `conditions`
  - Rules will be required for these, presets are passive config gobs
- `occupancy`
  - As per `conditions`
- `alias`
  - Only the usual HA ability to rename config entries
- `target_required`
  - Configurable only at transport level
  - Delivery in YAML if really needed
- `target_usage`
  - As per `target_required`
- `inclusion`
  - Only the default generated presets eligible for implicit inclusion
- `priority`
  - Presets can *set* and override priority but can't use it as a selection condition since they are passive gobs of config
  - Rule (or Delivery in YAML) needed
  - Delivery in YAML if really needed
- `rank`
  - Presets applied by order users add them
  - Rules will have rank

Deliveries continue as they are in YAML, with switch entities to control them.

## Use Cases

- Define what transports to use, and configuration for those transports
- Set up a list of targets that can be
  - This might be sufficient such that [RFC0008 - Target Groups](./0008-target_groups.md) can be shelved
- Set a priority
- Move a camera to a PTZ location and take a snapshot to attach to notification

## Example Call


```yaml title="Single Preset"
  - action: supernotify.notify
    data:
        title: Security Notification
        message: Motion at porch in night
        preset: red_alert
```

```yaml title="Multiple Presets"
  - action: supernotify.notify
    data:
        title: Security Notification
        message: Person at porch in night
        preset:
         - red_alert
         - snap_porch_cam
         - alexa_announce
         - parents
```

```yaml title="Presets with Config"
  - action: supernotify.notify
    data:
        title: Security Notification
        message: Person at porch in night
        priority: critical
        preset:
         - red_alert
        media:
          camera_entity_id: camera.porch
          camera_ptz_preset: zoomed_out
          camera_delay: 10
          jpeg_opts:
            progressive: true
            optimize: true
            quality: 50
```

## Concerns

### Relationship to Transport

Several angles to this:

#### Ambiguity of Multiple Presets

4 different presets could mean layer 4 different configs on top of each other, or 4 different envelopes generated or some combination.

RESOLVED: no nested presets, no fine grained merges

#### Presets on Presets

Transport could be a less confusing "base layer" for presets, rather than presets always being built on top of other presets.

RESOLVED: no default delivery presets, transports are selected directly inside notify calls and preset definitions

#### Multiple Transport Calls for 1 Notification

Personal example - HTML Email trials while maintaining plain email for some targets.

If a preset can only configure a transport, then this is lost.

If a preset configures a default generated preset then the latter is really still a 'delivery' object, in the original style of 'instance of transport'.

RESOLVED: preset can add a transport more than one time, with different parameters, in exactly same way that a notify action definition could. No default generated presets to replace existing auto deliveries (latter replaced by direct refernence to transport or by target groups, e.g. the alexa_devices_blah_all types)

### Auto Targets

Presently its not just deliveries that are implicitly selected if not explicitly defined - this also applies to targets, using recipients as the source of targets. Is this also an auto generated preset?

RESOLVED: target groups are auto generated in this case not presets

### GenAI

The proposed GenAI rules might really be GenAI presets. This is implied by being able to use any regular `supernotify.notify` fields if [RFC0012](./0012-prompted_notifications.md) implemented.

Similarly for scripts.

RESOLVED: the functionality belongs lower than presets or rules, in the handling of the proposed new fields that could be called in an action. Might however be cases for 'special' presets for some of the other AI cases.

### Granularity of Merging

If two presets collide, do individual entries like transport merge, or one complete thing win.

RESOLVED: Presume on simplicity, no fine grained merging (targets can merge, let's call that coarse grained).


### Extra Data Merging

This might have to remain a YAML delivery thing, combined with whittling away at all cases where its needed with higher level dedicated fields.

### Lost Switches for Multiple Deliveries

Alexa and Chime have convenience auto generated deliveries, and these get switches, so possible to switch off `alexa_announce_all` or `alexa_speak_all` from anywhere in HA.

Existing installs wouldn't be affected, since entities remain for these presets for a time, however new users (and people who clean up deprecated entities) lost that function. They can however add Deliveries back in via YAML (or via the Supernotify Cards helpers)

### Templates

#166 previously found issues with defining templates in ConfigFlow entries.

### Selecting versus Changing Deliveries

A scenario uses one entry per delivery for two different jobs, choosing deliveries and changing them. The job is decided by `enabled`: `true` or no key switches the delivery on, and a key with no value only changes it when something else has already selected it. Leaving the key out and leaving its value empty look almost the same in YAML, but do opposite things. In [#357](https://github.com/rhizomatics/supernotify/issues/357) this meant a Christmas chime tune was meant to change `chime_person`, but switched it on, so it chimed on every notification, including Home Assistant restarts.

Presets don't carry this over, and need a means to have similar choice but within the limitations of ConfigFlow and non-YAMLers.

Cases:

- A preset that configures each transport for emergency notifications, but doesn't itself select them
- A Xmas preset that overrides some deliveries with sleigh bells and Ho! Ho! Ho! but only if they are already selected in the notification
- A preset that adds an archive to email for every notification, even if there was no email on notification (and notifications with email already get an extra one)
- A preset that suppresses all notifications except critical
- A preset that has a list of email addresses, but only used if email selected

The ideal option would be ability to add a block to an action that has multiple fields in the way that the automation editor allows this (or as the Camera AutoNotify config entry allows plates to be added), so adding a delivery contains all the usual fields plus an extra box for force on/only if already on/disable. Failing that, delivery will need three boxes - one each for add and change that allows detailed config, and a simpler one for prevent which is a list of deliveries.

This could vary by field, e.g. one preset says priority is `critical` and another `low`.

## Design Impact

In [RFC0002](0002-deliveries_and_transports.md):

- Principle 1 said "Every Transport is also a Delivery", this is replaced by transports being directly configurable without delivery as an intermediate, which remains an advanced/legacy feature
- Principle 8 does not apply - Presets are not entities, they are just globs of config, transports can already be switched off
- Principle 9 will continue to handle  by transports

## Phasing

### Phase 1 - Actions

Implement `preset` as top level action keyword, taking a single value or list (no mapping supported).
Convert default auto-generated deliveries to presets, with backward compatibility when called from `delivery:` in `data:`
Add UI to edit Presets as config entries, including the default ones.

#### Concerns

It may be necessary to confine the scope of the full `supernotify.notify` schema to make a first release feasible.

### Phase 2 - Rules

Presets will used as part of [RFC0013 - Rules](./0013-rules.md) as the way to define what a rule does, for those rules that don't delegate this to a script or AI Task.

Move the [Alexa Whispering](../../recipes/alexa_whisper.md) and [Email CC](../../recipes/email_cc.md) recipes to the preset model

### Direction

They may prove able to do a sufficiently large amount of what the YAML `delivery` can do that they are all that's needed in Configflow, and `delivery`, like `scenario` remains supported as YAML-first full power options for experienced and motivated users.

## Questions

### Do the existing default deliveries, named after the transport, become "presets"? What about any `delivery` objects in YAML.

- Default deliveries are replaced by default presets, one per configured transport, and including the alexa_all type ones.
- The default presets are editable like any others, and could be deleted
  - soft-delete so not shown in UI or available in action calls, but also not auto-recreated.
- `delivery:` keyword remains for YAML deliveries
  - Will also accept though not show in UI the default presets for backward compatibility
  - Section of form will be hidden if no `delivery` YAML defined
- `preset:` only accepts user created presets and the auto-generated per transport presets
- Could be possible to offer migration of YAML deliveries if they are simple enough, user could accept or ignore

### Can presets refer to presets? And how deep would that go, and how cycles detected?

- Multiple levels
  - Red Alert
    - All Sirens (Default Preset)
    - Critical Mobile Push
      - Mobile Push (Default Preset)
    - Urgent Email
      - Email (Default Preset)
- Preset choice omits presets which call current one directly or transitively, plus self, obvs
  - In above example, you couldn't edit email and add Red Alert as a preset within it
- Presets are layered over each other in same way that multiple scenarios are now, with the difference that there's a defined nesting structure for the multiple levels
  - Multiple separate presets in a notification combine like multiple scenarios

## Considered Alternatives and Variations

### Single Level Presets

- Users may need multiple presets in one call, or forced to use rules where no real rule
- Biggest problem will be with default presets, since this leaves only bare transport calls which aren't supported at present

### Implicit Deliveries

The implicit deliveries (as a base, ignoring all scenarios that might be layered on top ) is now itself an auto generated preset, and can be edited like any other.

If no value is given for `preset:` in a notification call, the implicit delivery preset is the default. If `preset` is declared then this default is not applied, unless explicitly added to the list.

### Typed Presets

Have *Target Presets*, *Transport Presets*, *Media Presets*, *Action Presets*

- Might make it easier to apply more narrow multi-level use
- On other hand, a single requirement might take 4 presets, then every notification have to list the same 4
- Having the types of data included in the preset is still a useful UI hint
- Its likely that there will be some kind of preset type, for script or AI generated config

### Add/Change/Remove Delivery

 Choosing a delivery and changing one are separate fields:

- **Add deliveries** - deliveries to send through as well, whatever else selected them
- **Remove deliveries** - deliveries not to send through, even if something else selected them
- **Delivery changes** - data, targets and so on for named deliveries (or patterns), applied only when that delivery is selected by something else. A change never selects a delivery.

A preset that both adds a delivery and changes it, like a red alert siren with its own tune, lists it in both places. Nothing is implied by leaving something out, so there's no hidden default for a UI or a script to get wrong. In the ConfigFlow UI these are two delivery multi-selects and a list of changes, so the screen shows what the preset does.

Where a scenario is shown as, or converted to, a preset, `enabled: true` or no `enabled` key becomes **Add** plus **Delivery changes**, `enabled: false` becomes **Remove**, and an empty `enabled:` becomes **Delivery changes** only. The behaviour stays the same, and now shows on the screen.


## Possible Enhancements

- Support the [Seasonal Greetings](../../recipes/seasonal_greetings.md) pattern.
  - Consider alternative way of doing chime replacement that doesn't need change to underlying delivery
    - Allow direct swap of chime tune, e.g. `amzn_sfx_doorbell_chime_02` to `christmas_05`
    - Support randomization, possibly using HA `random` helper
      - Randomly select if override applied, with chosen % of calls
      - Randomly choose from a list of alternatives, so people not driven mad by sleigh bells
      - Combine those two random effects
- Validate presets, e.g. if two completely cancel each other out

## Decisions

- 2026-12-28: Presets customize transports, and don't name YAML deliveries, so *Add*, *Remove* and *Delivery changes* above are for
  transports. For example, a preset sets e-mail to HTML and applies a template. See
  [RFC0022](./0022-scenario-helpers.md#transports-and-presets-not-deliveries)
- 2026-12-28: Presets stay independent of scenarios, and useful without them
- 2026-12-28: One preset can be marked as the default for a transport, and takes the place of the transport's *Delivery Defaults*. It's one
  that somebody made and marked, so there are still no generated presets. See
  [RFC0022](./0022-scenario-helpers.md#presets-and-defaults), which also suggests [limits](./0022-scenario-helpers.md#limits) on
  combining presets, not yet decided
