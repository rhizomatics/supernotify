# Frequently Asked Questions

Source: https://supernotify.rhizomatics.org.uk/latest/help/faqs/

## Target Selection

**Q**: If I define a `label_id` and an `area_id`, and in that area I have 3 devices, is the `label_id` treated as an `AND`? (so it will send to just devices in `label_id` that have `label_id`), or an `OR`, (so it sends to all devices that are in `area_id`, as well as all devices in the system that have `label_id`?)

**A**: It works as an OR selector - give me all everything that is in area X OR has label Y, so all the `area_id`,`floor_id` and `label` targets all add up to one big list. This is part of the standard Home Assistant [target selectors](https://www.home-assistant.io/docs/blueprint/selectors/#target-selector) which happens outside of Supernotify, and works the same for all integrations.

**Q**: How do I send a notification to only 3 of my Alexa speakers and not the rest.

**A**: There are a few ways of doing this

Option 1 - Use the Home Assistant [Target Selector](https://www.home-assistant.io/docs/blueprint/selectors/#target-selector) on the `supernotify.notify` action to pick the speakers by their **Area**, **Floor** or **Label**.

Option 2 - Create a separate *Delivery* (YAML only at present) for these speakers, and list them as targets. Then when setting up notifications, pick this delivery from the list.

```yaml
alexa_inform:
    alias: Ask all the Alexas apart from bedrooms to speak the notification
    transport: alexa_devices
    target:
    - notify.kitchen_alexa_speak
    - notify.living_room_flex_speak
    - notify.studio_speak
```

## Deliveries

**Q**: A person gets the same notification by mobile push, Telegram and an announcement. Can Supernotify stop once one of them has worked, and only try the next if it fails?

**A**: Not for each person yet: that needs Supernotify to know which targets failed, which is on the [roadmap](https://supernotify.rhizomatics.org.uk/latest/help/roadmap/#other-clean-up). The closest now is a [fallback chain](https://supernotify.rhizomatics.org.uk/latest/configuration/deliveries/#fallback-for-one-delivery) on the mobile push delivery, with the others used only as its fallbacks, and [`confirm_receipt`](https://supernotify.rhizomatics.org.uk/latest/configuration/deliveries/#tracking) so a push that never arrives also counts as failed:

```yaml
delivery:
  mobile_push:
    transport: mobile_push
    fallback: [telegram, smart_announce]
    tracking:
      confirm_receipt:
        wait: 30
  telegram:
    transport: telegram
    inclusion: fallback
  smart_announce:
    transport: generic
    action: script.smart_announcement
    inclusion: fallback
```

If the push is sent and the phone confirms it in time, nothing else is sent. If it fails, or isn't confirmed, Telegram is tried, then the announcement if Telegram fails too.

Don't name `telegram` or `smart_announce` in the action's `delivery`: a delivery named there is always sent, whatever its `inclusion`, and the chain then skips it as already tried and goes on to the next one, so the person gets both.

It works for each delivery, not each person:

- A fallback goes to everyone its delivery reaches, not only the people the push didn't reach
- Someone with no phone only gets the announcement when the push fails
- Only Android phones confirm receipt. For iPhones, and other transports, the chain only moves on when the call itself fails

**Q**: I get a notification by mobile push and by an announcement, which is only there for someone without a phone. Can each person get it by just one delivery?

**A**: Not by itself yet: Supernotify sends by every delivery that has a target for a person, not only the first. For now, switch the others off for the people who don't need them. Change your recipient in **Settings** > **Devices & services** > **Supernotify**, and under **Advanced - Delivery Overrides** set **Deliveries** to:

```yaml
smart_announce:
  enabled: false
telegram:
  enabled: false
```

You then only get mobile push, and someone without a phone still gets the announcement. It works whether the notification names you as a target or not, and even when the action names `smart_announce` in its `delivery`. See [Disabling a Delivery for One Recipient](https://supernotify.rhizomatics.org.uk/latest/configuration/people/#disabling-a-delivery-for-one-recipient).

- It's a fixed choice for each person, not the first delivery that works
- It doesn't mix with a [fallback chain](#deliveries) to the same delivery. A delivery switched off for you isn't used as your fallback either, so it's one or the other: no repeats, or a fallback

Choosing deliveries for each person, with a fallback for each person, is asked for in [#423](https://github.com/rhizomatics/supernotify/issues/423).

## Cameras and Voice

**Q**: My mobile push notification has a camera snapshot, but tapping it just opens the Companion App. Is that how it's meant to work?

**A**: Not any more. Since v2.21.0, tapping a notification with a camera opens that camera in the Companion App. Before that, it opened the app at its default dashboard, unless a [notification level action](https://supernotify.rhizomatics.org.uk/latest/usage/mobile_actions/#notification-level-actions) said where to go, which still takes precedence, for example to open a cameras dashboard instead. See [Tap URL and Live View](https://supernotify.rhizomatics.org.uk/latest/transports/mobile_push/#tap-url-and-live-view).

**Q**: Pushover works, but the camera snapshot isn't attached, although it is in a mobile push. Why?

**A**: Before v2.21.0, Pushover, and some other transports such as Telegram and Discord, only attached an image when the delivery had an extra setting, such as `pushover_attach_image: true`. Now every transport that can show an image attaches the camera snapshot whenever the notification has one, as mobile push does.

To switch images off for one of these transports, configure the transport in the Supernotify integration, and under *Delivery Defaults - Advanced* add `pushover_attach_image: false` (or the same for the transport's own name, such as `telegram_attach_image`) to *Extra Data*. Home Assistant must also be allowed to read the Supernotify media folder, or the Pushover integration refuses the attachment - see [Pushover](https://supernotify.rhizomatics.org.uk/latest/transports/pushover/#add-pushover-to-home-assistant).

**Q**: I set up the TTS delivery with my living room speaker, but the notification is spoken by my phone. Why?

**A**: The TTS transport can speak through Android phones as well as speakers. When a notification is sent to a person, that replaces the speaker set on the delivery, so it's spoken by the person's phone. To use only the speaker, set the delivery's target usage to *fixed* - see [Speakers Only](https://supernotify.rhizomatics.org.uk/latest/transports/tts/#speakers-only).

## Scenarios

**Q**: My Christmas scenario changes the `chime_tune` on my `chime_person` delivery, but now the Christmas chime plays for other notifications too, such as when Home Assistant restarts. Why?

**A**: The scenario's `enabled` setting for that delivery is switching it on, so it's added to every notification while the scenario applies, rather than only changing it when something else has picked it. Each delivery in a scenario's `delivery` section can say one of three things:

- `enabled: true`, or no `enabled` at all - switch this delivery on for every notification while the scenario applies
- `enabled: false` - switch this delivery off
- `enabled:` with nothing after it - change this delivery only when it has already been picked, otherwise leave it alone

To only change the tune, leave `enabled` empty:

```yaml
scenarios:
  xmas:
    alias: Christmas season
    conditions:
      - "{{ (12,1) <= (now().month, now().day) <= (12,31) }}"
    delivery:
      chime_person:
        enabled:
        data:
          chime_tune: xmas_person
```

It's also worth checking the scenario's conditions. Under `condition: or`, any one condition is enough on its own, so adding something like "the alarm is disarmed" alongside the dates makes the scenario apply all year whenever the alarm is off. Put the date conditions in their own `or`, inside an `and` with the rest:

```yaml
    conditions:
      condition: and
      conditions:
        - condition: or
          conditions:
            - "{{ (12,1) <= (now().month, now().day) <= (12,31) }}"
            - "{{ (1,1) <= (now().month, now().day) <= (1,7) }}"
        - condition: state
          entity_id: alarm_control_panel.home_alarm_control
          state: [disarmed, armed_home]
```

At startup, Supernotify logs an `INFO` message naming the deliveries that each scenario switches on. The `supernotify.enquire_deliveries_by_scenario` action shows, for each scenario, which deliveries it switches on (`enabled`), switches off (`disabled`) and changes (`applies`). See [Overriding Delivery Selection and Configuration](https://supernotify.rhizomatics.org.uk/latest/configuration/scenarios/#overriding-delivery-selection-and-configuration), and the [Seasonal Greetings](https://supernotify.rhizomatics.org.uk/latest/recipes/seasonal_greetings/index.md) recipe for a ready-made Christmas package.
