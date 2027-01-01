# People

Source: https://supernotify.rhizomatics.org.uk/latest/configuration/people/

While Home Assistant has both a `Person` and `User`, neither are directly useful or extensible for notifications and occupancy checks.

Supernotify adds a **People Registry** for notifications and occupancy, which builds on top of the Home Assistant entities ( and will be retired/adapted when Home Assistant does have this support). The term *Recipient* is used for what Supernotify manages, to distinguish from the Home Assistant terms.

Notifying a person in Home Assistant

The Home Assistant team is working on notifying a person rather than their devices, proposed in [architecture discussion #1552](https://github.com/home-assistant/architecture/discussions/1552): each person gets a list of their notify entities, and `notify.send_message` can be sent to a `person`. Supernotify will support this as soon as possible once it is released. See [Why Notifications Are Hard](https://supernotify.rhizomatics.org.uk/latest/quick_start/why_notifications_are_hard/#notifying-a-person-not-a-device).

With the `recipient` definition you can:

- Define an email address just once, and then refer to the target as `person.joe_soap` in notification calls
- The person entity_id will automatically be replaced by the e-mail address for deliveries that take e-mail
- Likewise for phone numbers, for SMS, and for mobile devices
- For mobile apps, with **automatic discovery**, the People Registry finds them for you, no config needed
- Also register custom targets, like Discord, Telegram etc IDs, that could be used in a *Generic* delivery
- Switch off a recipient, even if they were automatically discovered
- Set default targets for specific deliveries, so for example, an email address is always copied in on them
- Create a **Notify Entity** for that person, which will use any or all of the delivery transports enabled for them.
- The Notify Entity for Recipient can also be a member of a **Notify Entity Group**

## Adding or Changing a Recipient

Recipients are set up in the integration, not YAML. Go to *Settings → Devices & services → Supernotify*, where everyone [discovered](#automatic-recipient-discovery) is already listed as a recipient, and choose the cog by one to change it. Anything set there adds to, or overrides, what Supernotify discovers for them, so you only need to set what discovery can't find.

**Add recipient** is for someone who isn't discovered, usually someone who isn't a Home Assistant user at all, like a relative to be e-mailed. Give their **Name**, or pick a **Person** or **User** when [discovery](#automatic-recipient-discovery) is switched off. **User** only lists users with no Person, and isn't shown when every user has one. Someone with only a name has no mobile devices discovered, though [devices](#devices) can be added for them, and never counts towards occupancy.

The cog offers **How to reach them**, described here, and their [devices](#devices). When adding a recipient, or changing how to reach them:

1. Fill in how to reach them:
   - **E-mail address** and **Phone number**, used by e-mail and SMS deliveries
   - **Alias**, a name to use in place of the Person's
   - **Enabled**, to switch the recipient off without removing them
   - **Mobile Device Discovery**, to pick up devices newly registered for them
   - **Targets** and **Custom targets**, more places to notify them, chosen just as in the `supernotify.notify` action - entities, devices, areas, floors and labels from the selector, and anything else as text, one per line: an e-mail address, a phone number, or `category:value`, such as `telegram_chat_id:12345`. The form lists the known categories, and checks the value of one of those, so `email:` has to be followed by an e-mail address
1. Optionally, under **Advanced - Delivery Overrides**, set how individual deliveries treat them - see [Enabling, Disabling and Overriding Targets per Delivery](#enabling-disabling-and-overriding-targets-per-delivery).

Recipients from YAML

Recipients used to be set under `recipients:` in YAML. From version `2.18.0` those are imported into the integration when it starts, and a repair asks for them to be removed from the YAML, where they are ignored from then on. Until they are removed, a recipient deleted in the integration is imported again at the next restart.

## Automatic Recipient Discovery

The registry is automatically populated from all *Person* entities defined in HomeAssistant, unless you switch off **Recipient Discovery** in the integration's settings. And since each *Recipient* is automatically populated with all their mobile devices, there's a lot done without any configuration.

Everyone discovered is listed as a recipient in the integration. To leave one out, change their recipient, and untick **Enabled** - deleting a discovered recipient only has them listed again at the next restart.

## Devices

Each recipient's devices are listed under them in *Settings → Devices & services → Supernotify*, both those [discovered](#automatic-mobile-app-discovery) and those added by hand. Each is linked to the original device in Home Assistant, such as the phone's own from the Companion App, so is shown on that device's page too.

| Control                         | Use                                                                                                                                                                                                                        |
| ------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Notify**                      | Whether the device is notified at all                                                                                                                                                                                      |
| **In-use sensor**               | Which of the device's own binary sensors is `off` when nobody is using it. Not shown for a Mac or a Wear OS watch, whose sensor is found automatically, or for a device with no suitable binary sensors, such as an iPhone |
| **Notify even when not in use** | Whether to notify it all the same when its in-use sensor is `off`. Only shown once there's a sensor, chosen or found                                                                                                       |

See [Devices Not in Use](https://supernotify.rhizomatics.org.uk/latest/transports/mobile_push/#devices-not-in-use) for how the last two work.

These take effect at once, and can be used in automations and dashboards like any other switch or dropdown.

To add or share one, choose the cog by the recipient:

- **Add device** is for any personal device that Home Assistant has, such as a computer, or a phone that wasn't discovered. For one that isn't a phone, choose the [**Delivery**](#devices-that-arent-phones) that notifies it
- **Change a device** chooses **Secondary recipients**, who are reached on it as well as on their own devices, for something like a family tablet, or a different **Delivery**. Both are also on the form to add a device

A device belongs to only one recipient. Adding one that's already someone else's asks first, then moves it. That's the answer for a child's tablet logged in to Home Assistant as a parent, for example. For a device that's nobody's in particular, you could add a recipient for it, like *Family*, with only a name, and add the device to that.

To remove a device that was added, use *Delete* on it, as for any other device in Home Assistant. One that was discovered would only be back, so switch it off instead.

### Devices That Aren't Phones

Phones, tablets and Macs with the Home Assistant app are notified by *Mobile Push*. Any other device, such as a Windows PC with [HASS.Agent](https://supernotify.rhizomatics.org.uk/latest/transports/generic/#hassagent), needs a delivery of its own:

1. Set up a [*Generic*](https://supernotify.rhizomatics.org.uk/latest/transports/generic/index.md) delivery for the device's `notify` action
1. Choose the cog by the recipient, then *Add device*, and pick the device and that delivery

The delivery is then used whenever the recipient, or a secondary recipient of the device, is notified, with nothing to add to the notification. It's left out while the device's *Notify* switch is off, or the person is snoozed, and follows its own `occupancy`, `priority` and `conditions` as usual. With an **In-use sensor** chosen, it's also left out when nobody is using it, as long as the person is notified on a phone or other Home Assistant app instead. For HASS.Agent, see [Leaving Out an Idle PC](https://supernotify.rhizomatics.org.uk/latest/transports/generic/#leaving-out-an-idle-pc). The delivery isn't used if the notification chooses its own deliveries.

If the delivery is later renamed or removed, a repair is raised for the recipient.

In YAML, it's the `delivery` of a device in the recipient's `mobile_devices`, with the `device_id` from the end of the address of the device's page in Home Assistant:

```yaml
recipients:
  - person: person.bob
    mobile_devices:
      - device_id: 0123456789abcdef0123456789abcdef
        delivery: desk_pc
```

Without a delivery, a device that isn't a phone is only used by those that send to a Home Assistant device: *Chime*, or a *Generic* one whose `target_categories` include `device_id`.

## Automatic Mobile App Discovery

By default, all the mobile devices registered in Home Assistant are discovered and associated with the recipient.

A mobile app with no `notify` action is skipped, since it can't be notified. An Apple Watch is the usual case, it registers with Home Assistant as its own mobile app, but takes its notifications by way of the paired iPhone.

This can be switched off by default for everyone from the UI config:

or per recipient, with **Mobile Device Discovery** when adding or changing them.

It is also possible to have discovery off by default, then selectively re-enabled for the folk you want, as recipients.

### Users without Person entries

Home Assistant optionally supports *Person* entries, useful for device tracking, but these are not mandatory.

From version `2.9.0`, Supernotify will also discover users and mobile app devices that only have user accounts, and generate recipients for them if auto discovery is on. Its still better to have Person records, to take advantage of occupancy and location tracking across multiple devices, plus `person` entities can be selected from the [Target Selector](https://www.home-assistant.io/docs/blueprint/selectors/#target-selector).

Occupancy only counts People

Home Assistant uses the *Person* to say who is home or away, and Supernotify follows that. A recipient without a Person, such as the account a wall tablet logs in with, still gets notified, but never counts towards occupancy - it isn't home or away, so it can't make `ALL_AWAY` false, or make someone `LONE_HOME`. Being neither *in* nor *out*, it's always left out of `only_in` and `only_out` deliveries, which pick recipients by where they are. Deliveries whose occupancy is about everyone, like `all`, `any_in` or `all_out`, still include it whenever the People's occupancy lets them through.

### Disabling Auto Discovered Devices

Its usually easier to let Supernotify automatically find devices, and only intervene when there's one you don't want, or isn't working. Switch off **Notify** on the [device](#devices) under the recipient to stop it being used for notifications. It stays that way if the phone is renamed.

### Missing Mobile Apps

At start up, each enabled mobile device of a recipient is checked for a matching `notify.mobile_app_XXXX` action. If there isn't one, for example because the phone was replaced or the Home Assistant app removed from it, a repair is raised in Home Assistant. Delete the device from under the recipient, or switch it off as above, to clear the repair, or ignore the repair in Home Assistant if the device is only away for a while.

A notification that includes a device with no action still goes to all the other targets. The device is snoozed for a day, and the failed call is listed in the [archived notification](https://supernotify.rhizomatics.org.uk/latest/configuration/archiving/index.md).

## Sending Notifications

This means you can do multi-channel notification with a single reference to a `person` entity in a notification, and automatically the email, phone number, mobile app notification service, or whatever else is used as appropriate in each notification. This is all it takes:

Example Message to All Devices

```yaml
  - action: supernotify.notify
    data:
        title: Security Notification
        message: Something went off in the basement
```

Since by default everyone in the people list gets every notification, you don't even need to define targets at all in each automation/script/blueprint/appdaemon app.

If you want to pin it down to specific people, add a list of targets ( you can also mix and match this target list with email addresses, notify entities, or direct mobile actions ).

Example Message to Some People

```yaml
  - action: supernotify.notify
    data:
        title: Warning All Kids
        message: Something happened and we are unhappy
        target:
         - person.johnny_mctest
         - person.jeanie_mctest
         - person.jolly_mctest
```

## Entities

Each recipient has, listed under them in the integration, their [Notify Entity](#notify-entity) and a `switch.supernotify_recipient_XXXXX` entity, that is the recipient `enabled` flag. Turning it off ( by main UI, Developer Tools, automations, API or whatever ) disables the recipient, and turning it on enables them again. This lasts across restarts and reloads, until the recipient's **Enabled** setting is changed, or it is put back as configured using the `supernotify.reset_overrides` action - see [Overrides](https://supernotify.rhizomatics.org.uk/latest/configuration/deliveries/#overrides).

Deprecated

The recipient `binary_sensor.supernotify_recipient_XXXXX` is kept only for backward compatibility, and will be removed in a future version. It is read-only, mirroring the switch: writing its state no longer enables or disables the recipient. It is not created on a new install, and a repair is raised once in Home Assistant if you have it enabled.

To remove them now, switch off **Deprecated Entities** in the integration's *Housekeeping* options, which is only there while you have some. They can't be brought back afterwards.

This can be handy if someone should be temporarily switched off for notifications, or you want your own automation to determine which people get notified when.

The entity also exposes the recipient attributes, such as email, mobile devices, target, custom data etc.

## Notify Entity

Every recipient is also automatically exposed as its own `notify.recipient_XXXXX` entity - a real, callable [Notify Entity](https://www.home-assistant.io/integrations/notify/), not just the diagnostic sensor above. It can be targeted directly from any automation, script or Lovelace UI that expects a standard Home Assistant notify target:

Example Automation Action

```yaml
    - action: notify.send_message
      target:
        entity_id: notify.recipient_new_home_owner
      data:
        message: Your bin needs to go out!!!
```

This goes through the full Supernotify delivery pipeline - occupancy, scenarios, personal delivery overrides, de-dupe, snooze - exactly as `notify.supernotify` or `supernotify.notify` does, just scoped to that one recipient instead of the whole People Registry.

There is also a `notify.recipient_XXXXX` action of the same name, for anything that only takes the name of a `notify` action, like the `notifiers` of the [Alert](https://www.home-assistant.io/integrations/alert/) integration.

Because it's an ordinary Home Assistant Notify Entity, it can be added as a member of a Home Assistant **Notify Group** helper ( *Settings → Devices & Services → Helpers → Add Helper → Group → Notify Group* ), to combine several recipients - or a subset of them - under one target, without needing a Supernotify Scenario just for that. These can be a mix of Supernotify provided and other platform Notify Entities.

Note

Home Assistant restricts Notify Entity calls to only `message` and `title` - unlike `notify.supernotify`, there's no `data:` section for scenarios, priority, media, delivery selection etc. Use the main `supernotify.notify` action with an explicit `target:` if you need any of that for a specific recipient.

Current limitations

In the `target` of a delivery, scenario or another recipient, a recipient's notify entity is replaced by the recipient. Calling it, or a Notify Group containing it, while Supernotify is delivering a notification, such as from a script that a delivery runs, is ignored with a warning, so it can't make a loop. See [Scenario Notify Entity](https://supernotify.rhizomatics.org.uk/latest/configuration/scenarios/#notify-entity) for the details.

Notify Entities get updated on every notification by Supernotify for that person, regardless of whether the Notify Entity itself was used for it. This also adds context of the original automation, so you can track what happened for a person.

## Enabling, Disabling and Overriding Targets per Delivery

**Deliveries**, in the **Advanced - Delivery Overrides** section of the form for adding or changing a recipient, sets how individual deliveries treat that recipient, on top of whatever a *Scenario* or the delivery itself decides for everyone else. Every Supernotify has some deliveries, even with no configuration, and the form lists them.

It's YAML, keyed by delivery name, with any of these for each:

- `enabled`, `true` or `false`, switches the delivery on or off just for that recipient - leave it out to leave it as the delivery is set
- `target` adds targets used only for that recipient on that delivery
- `data` adds to the data the delivery sends for that recipient, for all of their targets. It wins over the same data from the delivery or a scenario, but not over the action call - see [Configuration Levels](https://supernotify.rhizomatics.org.uk/latest/configuration/levels/#priority-order-of-configuration-application)

```yaml
html_email:
  target: assistant@myhome.net
slack:
  enabled: true
  target:
    slack_channel: A20H2AN55DX
```

A made-up category like `slack_channel` needs this mapping form. Only the [target categories](https://supernotify.rhizomatics.org.uk/latest/usage/targets/#category-prefixes) Supernotify knows, such as `telegram_chat_id`, work as a `category:value` prefix.

A delivery left out isn't changed for the recipient, and emptying the field removes all the changes.

### Enabling a Delivery Just for One Recipient

A delivery doesn't need to be turned on for everybody to be useful to one person - setting **Enabled** for a delivery on a recipient switches it on for them alone, or conversely **Disabled** to switch it off just for that recipient.

Targets can also be set, independently of the enabled status, for only that recipient on that delivery. For example, a Slack delivery built with the [Generic Transport](https://supernotify.rhizomatics.org.uk/latest/transports/generic/#selecting-targets) that only Jane uses:

```yaml
delivery:
  slack:
    transport: generic
    action: notify.my_slack_service
    enabled: false
    options:
      target_categories: slack_channel
```

Then change Jane's recipient, and under **Advanced - Delivery Overrides** set **Deliveries** to:

```yaml
slack:
  enabled: true
  target:
    slack_channel: A20H2AN55DX
```

leaving out `enabled` if the slack delivery is usually enabled for everyone.

Nobody else is bothered by Slack messages, since `slack` was never enabled at the delivery level - only for Jane, and only because it was explicitly enabled for her.

### Disabling a Delivery for One Recipient

The opposite works too - a delivery that's already enabled for everybody can be switched off for one recipient, without touching the delivery itself:

```yaml
delivery:
  html_email:
    transport: email
    template: default.html.j2
```

Change `person.grumpy_teenager`'s recipient, and under **Advanced - Delivery Overrides** set **Deliveries** to:

```yaml
html_email:
  enabled: false
```

Everyone else still gets `html_email`; `person.grumpy_teenager` is left out of just that delivery, while still receiving anything else that applies to them (mobile push, other deliveries, and so on).

### Adding a Target for One Recipient

The same delivery change can add extra targets or data to a delivery that's already firing for everyone, rather than switching it on or off entirely - for example, CC'ing an assistant on the household's `html_email` delivery, with `target: assistant@myhome.net` for `html_email`.

`enabled`, `target` and `data` can be combined as needed - `enabled: false` always wins over any targets or data set alongside it, since a recipient who's opted out shouldn't still pick up delivery-specific extras.

## Devices Kept Out of Occupancy

Adding devices to the Person in Home Assistant affects the occupancy calculation that Home Assistant makes. So if you have devices, like an iPad or laptop, that you would like to have notifications on, but aren't always with you, adding them to Person might make it look as if you're home when its only an iPad sitting on a shelf.

Every mobile app device registered in Home Assistant for the recipient's user is discovered, whether or not it's one of the Person's trackers, and any other can be [added](#devices), so these can be notified without counting towards occupancy.

## References

- [Person Integration](https://www.home-assistant.io/integrations/person/)
