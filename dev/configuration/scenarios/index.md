# Scenarios

Source: https://supernotify.rhizomatics.org.uk/latest/configuration/scenarios/

## What and Why

Scenarios can be defined both as a set of conditions which switch on the scenario and/or as a set of overrides to apply if the scenario is active.

For example, a scenario could be defined by conditions such as alarm panel arm state, occupancy and time to indicate when notifications should be minimized, and then different chime sounds could be selected or deliveries switched off.

Scenarios can override specific delivery configurations, general media configuration (such as setting a camera, or specifying which alert sound to use for a mobile push ) and disable implicit deliveries. Scenarios can be as small or as large as you want - it could define an entire set of deliveries, or patch a single value.

## Usage Modes

### Minor

- Couple of scenarios added to a minimal Supernotify configuration to redirect notifications based on occupancy, priority etc

### Medium

- Scenarios used to factor out common code from multiple `delivery` configs in Supernotify, or complicated automations, sequences, scripts, appdaemon apps etc.

### Major

- Fully scenario driven configuration
  - All `delivery` configurations have `inclusion: scenario` or `inclusion: explicit` set so they are not enabled by default
  - From v2.10.0 there's a quick switch in *Delivery Control* options to do this in the UI for all deliveries
  - Notifications that don't match a scenario get dropped
    - Alternatively, a fallback delivery can be selected if every message goes somewhere
  - This is a good option when you're comfortable with the integration and its configuration, and you have noisy notifications, which should be either dropped, or result only in a chime ringing or an Alexa sound playing.
  - Even if no notification occurs, there can still be an archive notification, to file system or MQTT as a record, for example if you are experimenting with tuning out noise, see [Archive](https://supernotify.rhizomatics.org.uk/latest/configuration/archiving/index.md).

#### Switching on Fully Scenario Driven Configuration

In these example settings, a fully scenario driven configuration has been chosen by setting default Delivery Inclusion to "Delivery Must Be Selected in Action or Scenario" ("Delivery Must Be Selected in Scenario" would also work, but wouldn't have option to override in actions)

Its also possible to use the same Delivery Control options to have a fully Action Driven Configuration, but this means remembering to put a list of deliveries in every single action notification, whereas scenarios can do that once for all automations, and you only have to change it in one place.

## Conditions

For more on the conditions, see the [Home Assistant Conditions documentation](https://www.home-assistant.io/docs/scripts/conditions/) since the conditions are all evaluated at time of notification by the standard Home Assistant module.

Supernotify also adds more context variables to use in conditions, see the full list on the [Condition Variables](https://supernotify.rhizomatics.org.uk/latest/configuration/conditions/#condition-variables) section. You can use these to switch on scenarios based on the notification priority, or even patterns of words in the message or title - see [Content Escalation Recipe](https://supernotify.rhizomatics.org.uk/latest/recipes/content_escalation/index.md) for an example.

Tip

There's a [Scenario Schema](https://supernotify.rhizomatics.org.uk/latest/developer/reference/schemas/Scenario_Definition/index.md) defined for the configuration, and [debugging hints](https://supernotify.rhizomatics.org.uk/latest/configuration/conditions/#debugging-conditions)

## Examples

This scenario could be used to select more obtrusive notifications, like email or Alexa announcements, from a combination of conditions, hence simplifying separate notification calls, and providing one place to tune multiple notifications.

```yaml
more_attention:
  alias: time to make more of a fuss
  conditions:
    condition: and
    conditions:
      - not:
          - condition: state
            entity_id: alarm_control_panel.home_alarm_control
            state: disarmed
      - condition: time
        after: "21:30:00"
        before: "06:30:00"
```

In this example, selecting the scenario by name in a notification call switches on a set of deliveries, which saves repetitive declaration in many notification calls. A scenario adds to the deliveries the notification would have had, so it doesn't switch off any others that would have applied.

```yaml
scenarios:
  red_alert:
      delivery:
        chime_red_alert:
        upstairs_siren:
        downstairs_siren:
      media:
        camera_entity_id: camera.porch
```

## Entities

Each scenario has a `switch.supernotify_scenario_<name>` entity, on the **SuperNotify** device, to enable or disable the scenario at run-time, for example from a dashboard or an automation. A disabled scenario never applies to a notification. This lasts across restarts and reloads, until the scenario's `enabled` value in the configuration is changed, or it is put back as configured using the `supernotify.reset_overrides` action - see [Overrides](https://supernotify.rhizomatics.org.uk/latest/configuration/deliveries/#overrides).

The scenario's configuration is available as attributes of its `switch.supernotify_scenario_<name>`. Whether the scenario's conditions currently hold is shown by its `binary_sensor`, see [Scenario Sensors](#scenario-sensors).

### Notify Entity

A scenario can also be given a notify entity of its own, so it can be used from anywhere Home Assistant asks for a notify entity. Add `notify_entity` with the name to go after `notify.`

Sending a message to it is like a `supernotify.notify` with only a message and title, and `apply_scenarios` set to this scenario, so it goes to the default recipients and the scenario's overrides are applied. Other scenarios still select themselves by their conditions.

In this example, anything sent to `notify.its_raining_again` becomes a low priority mobile push with a rain icon. The `.*` switches off every other delivery, which would otherwise be sent as well, since a scenario adds to the deliveries a notification would have had - see the [Rain Alert Recipe](https://supernotify.rhizomatics.org.uk/latest/recipes/rain_alert/#why-the-is-needed).

Scenario with its own notify entity

```yaml
scenarios:
  rain:
    alias: Its raining again
    notify_entity: its_raining_again
    delivery:
      mobile_push:
        data:
          priority: low
          notification_icon: mdi:weather-pouring
      .*:
        enabled: false
```

Using it in an automation

```yaml
  - action: notify.send_message
    target:
      entity_id: notify.its_raining_again
    data:
      message: Bring the washing in
```

The entity can also be one of the targets of a `supernotify.notify`, where it isn't notified itself, but has its scenario applied to that notification - or for a delivery, has its delivery added to those selected.

The entity is named by the scenario's `alias`, or its name if there's none. If `notify.its_raining_again` already exists, as an entity or a `notify` action, from another integration or another `notify_entity`, the entity isn't created and a repair is raised - choose another value, or rename the other entity. Changing `notify_entity` renames the entity, and taking it away removes it.

There is also a `notify.its_raining_again` action of the same name, for anything that asks for the name of a `notify` action and not a notify entity. Unlike the entity, it takes `target` and `data`, as [notify.supernotify](https://supernotify.rhizomatics.org.uk/latest/usage/notifying/#notify-entities-and-legacy-notify-platform-compatibility) does.

Current limitations

Supernotify's own notify entities and actions - for a scenario, a delivery or a recipient - are always handled inside Supernotify, and never sent to through `notify.send_message`, since each call would start a new notification, which could call it again in a loop. For now, this limits how they can be used:

- In the `target` of a delivery, scenario or recipient, a recipient's notify entity is replaced by that recipient, but a scenario's or delivery's is dropped with a warning in the log. By the time those targets are worked out, it's too late in the notification to apply a scenario or select a delivery. Use the scenario's or delivery's own name in `apply_scenarios` or `delivery` instead.
- Any of them called while Supernotify is delivering a notification is ignored with a warning, for example from a script run by a [chime](https://supernotify.rhizomatics.org.uk/latest/transports/chime/index.md), a `generic` delivery's action, or a Notify Group that contains one of them. This may also catch an automation triggered by something a delivery did, if it calls one of them straight away.

#### With the Alert Integration

Home Assistant's [Alert](https://www.home-assistant.io/integrations/alert/) integration repeats a notification while a problem lasts. Give it the scenario's `notify_entity` as a notifier, and every alert is sent as the scenario says.

configuration.yaml

```yaml
alert:
  rain:
    name: Its raining again
    entity_id: binary_sensor.rain
    repeat: 60
    notifiers:
      - its_raining_again
```

See the [Rain Alert Recipe](https://supernotify.rhizomatics.org.uk/latest/recipes/rain_alert/index.md) for the two together, and [A Separate Notify Target for Alerts](https://supernotify.rhizomatics.org.uk/latest/recipes/alert_notify_target/index.md) for using one from any integration.

## Overriding Delivery Selection and Configuration

Each delivery section within scenario has an `enabled` value, which defaults to `true`.

- `true` - This delivery will be enabled even if it is not an implicit delivery
- `false` - This delivery will be disabled, whether it is an implicit one, or selected by another scenario
- *Empty* - The delivery configuration will only be used to override the definition of a delivery that has already been selected, and if not, will be ignored when the scenario applied. Especially useful with [Wildcard Deliveries](#wildcard-deliveries).

If two active scenarios disagree on the same delivery, `false` always wins over any number of scenarios saying `true` - see [When Scenarios Disagree](https://supernotify.rhizomatics.org.uk/latest/usage/notifying/#when-scenarios-disagree) for the full explanation and the one way to override it.

See the [Seasonal Greetings Recipe](https://supernotify.rhizomatics.org.uk/latest/recipes/seasonal_greetings/index.md) for an example where the null value of `enabled` is useful.

Lists and single values can also be used, if the only need is to switch on deliveries. These all do the same, so it is kinder on everyone who sometimes gets their YAML styles mixed up.

Alternate Delivery Definition Styles

```yaml
scenarios:
  style_1:
    alias: Switch on email
    delivery:
      email:
  style_1b:
    alias: Configure email if already enabled, but don't switch it on
    delivery:
      email:
        enabled:
        data:
          priority: high

  style_2:
    alias: Switch on email
    delivery:
      - email
  style_3:
    alias: Switch on email
    delivery: email
```

## Scenario Selection at Notification

Conditions aren't essential for scenarios, since they can also be switched on by a notification.

For example in this case, where the `home_security` and `garden` scenarios are explicitly triggered by using `apply_scenarios`, and so any overrides declared in those scenarios will be applied. Other scenarios may also select themselves based on condition logic.

The `constrain_scenarios` prevents any scenario other than `unoccupied` or the ones explicitly applied here ( to switch off all other scenarios, use `NO_SCENARIO`). Constraining a scenario doesn't actually select it, only permits it if otherwise selected by a condition, and it doesn't affect scenarios explicitly switched on in the same data block by `apply_scenarios`.

```yaml
  - action: supernotify.notify
    data:
        title: Security Notification
        message: '{{state_attr(sensor,"friendly_name")}} triggered'
        priority: high
        apply_scenarios:
          - home_security
          - garden
        constrain_scenarios:
          - unoccupied
```

## Overriding Content

Individual deliveries can be overridden, including the content of the messages using `message_template` and `title_template`. The templates are regular HomeAssistant `jinja2`, and have the same context variables available as the scenario conditions (see below ). In the example below, Alexa can be made to whisper easily without having to mess with the text of every notification, and this scenario could also have conditions applied, for example to all low priority messages at night.

```yaml
  scenarios:
    emotional:
      delivery:
        alexa_devices_speak_all:
          data:
            message_template: '<amazon:emotion name="excited" intensity="medium">{{notification_message}}</amazon:emotion>'
```

`message_template` gets the message so far as `notification_message`, and `title_template` the title so far as `notification_title`.

## Using Scenarios to Suppress Notifications

Using `require_scenarios`, a notification can be generated that will only be delivered if one of the listed scenarios has an active condition.

```yaml
  - action: supernotify.notify
    data:
        title: Hallway PIR
        message: Somebody in the hall
        require_scenarios:
          - nobody_home
```

## Multiple Scenarios

Multiple scenarios can be applied, in the order provided, and each template will be applied in turn to the results of the previous template. So in the example below, you could apply both the *whisper* and *emotion* Amazon Alexa markup to the same message, or add in some sound effects based on any of the conditions.

A blank `message_template` or `title_template` can also be used to selectively switch off one of those fields for a particular delivery, for example when sending a notification out via email, push and Alexa announcement.

## Wildcard Deliveries

Delivery names can use regular expressions rather than literal names. For example, to suppress notifications by disabling all deliveries:

```yaml
scenarios:
  red_alert:
    delivery:
      .*:
       enabled: False
```

Any valid regular expression can be used, so for example if there are many "chime" deliveries:

```yaml
scenarios:
  red_alert:
    delivery:
      chime_.*:
       enabled: False
```

Regular expressions can be mixed and matched with literal delivery names, where there is a clash the literal name will work, where 2 regular expressions resolve to the same delivery, the last one to be applied is used.

All deliveries are enabled by default (unless overridden in the **Delivery Control** integration settings ) - which makes regular scenarios easier to use - though can mean that a wildcard switches on more deliveries than might be the intention. A wildcard pattern on its own does not mean deliveries are selected, use an explicit `enabled: true` to do this, and note that only the delivery `enabled` flag can be overridden, not the underlying transport (if transport is switched off, its completely off).

For example, to override the priority for deliveries, without affecting deliveries that would otherwise not be selected.

```yaml
scenarios:
  red_alert:
    delivery:
      .*:
       enabled:
       data:
        priority: critical
```

## Scenario Sensors

Each scenario is exposed as `binary_sensor.supernotify_scenario_<name>`, reporting whether its conditions currently hold: `on` or `off`. Scenarios can be prevented from being exposed this way using `expose_state: false` in their configuration.

This is separate from whether the scenario itself is enabled, which is what the scenario's `switch` shows and controls. A scenario switched off will always have a binary_sensor that's off, whereas a scenario that's switched on will have a binary_sensor that's on or off depending on the condition. A scenario that only applies on a couple of days a year has a switch that stays `on` all year, and a `binary_sensor` that is `on` only on those days.

Scenarios with conditions have `binary_sensor` that are read-only: writing its state does not enable or disable the scenario. Scenarios without conditions can be externally controlled by your own automations, dashboard toggles etc and have read/write binary sensors. This can be useful if the condition would be too complex to write in Home Assistant conditions logic.

Manual control of scenarios via `binary_sensor` only affects which ones get automatically selected for deliveries. If a notification names scenarios in `apply_scenarios`, then those scenarios will be selected regardless of manual setting.

### Live Scenarios

The state is kept current in two ways. A change to an entity referenced by a scenario's conditions re-evaluates the scenarios that depend on that entity, immediately. A periodic sweep then covers what no entity change can announce: time windows, sun position, and templates whose dependencies could not be determined statically.

Evaluating conditions costs whatever those conditions cost, which for template-heavy scenarios on small hardware is worth controlling, so the section below is needed to switch it on. Until it is, the `binary_sensor` of a scenario with conditions is `unknown`, since nothing would keep its state current.

```yaml
scenario_control:
  refresh: true        # false subscribes to nothing and starts no timer
  refresh_interval: 60 # seconds; 0 keeps the reactive path and drops the sweep
```

An individual scenario can be kept out of it, which is useful for one expensive template among otherwise cheap scenarios:

```yaml
scenarios:
  everything_open:
    expose_state: false
    conditions:
      - condition: template
        value_template: "{{ states.binary_sensor | selectattr('state','eq','on') | list | count > 3 }}"
```

Such a scenario still works normally for notifications; it simply has no `binary_sensor`.
