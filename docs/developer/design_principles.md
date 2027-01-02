---
icon: material/compass-outline
description: The principles Supernotify is designed by
---

# Design Principles

The principles Supernotify is designed by. They build on the [Rhizomatics HQ policies](https://hq.rhizomatics.org.uk/policies/)
that every product follows, in particular [Home Assistant alignment](https://hq.rhizomatics.org.uk/policies/hass-alignment/),
which Principle 7 applies here.

1. There is no configuration unless configuration is necessary.

    If configuration can be reliably inferred, borrowed or defaulted then it should do so.
    Derive configuration from clear facts and rules wherever possible. This includes within the code, for example inclusion eligibility for transports based on their ability to define unique targets.

2. A do-nothing UI only configured integration should do something.

    If Home Assistant already configured for SMTP, or Mobile Apps configured, then by default an integration that has had zero options defined, and a notification that only has a `message` can do something sensible.

3. Keep the power of flexible configuration but don't let it get in the way

    Nobody needs to know about Delivery, Scenario or Transport until it solves a problem they have, or they like a Recipe that needs them.

    Recipients, Transports, Presets, Rules and Groups are set up only in the UI. Deliveries and Scenarios stay in YAML, with their full power, as the escape hatch for whatever the UI concepts don't do. Complicated things stay in YAML, and some duplication in the UI is accepted rather than bringing YAML's power into the forms.

4. Transports come in different categories, make those obvious and consistent

    a. Targets

    Some transports have unambiguous targets, like a phone number or email address, or a target that can could easily be made unambiguous, for example with a domain prefix, like `discord:123456789012345678`

    Other transports have no targets, like Persistent.

    Some transports have targets that are relatively fixed, like Alexa devices, while others are in theory unbounded, like email.

    Some transports have targets that are personal, like email or SMS, and others tied to a location, like a chime.

    Sometimes multiple transports can handle the same targets, like Alexa Media Player, TTS, Chime, Alexa Devices

    b. Configuration

    Some transports have everything needed configured in their own Home Assistant integration, other than perhaps which target to pick

    Chime and Generic are the extreme examples where they only make sense when explicitly configured within supernotify (although in theory
    something like sirens could be a notification target, and combined with floor/label etc).

5. The most natural way to select deliveries is to select targets.

    Rather than select a list of configuration items, if I send to "me@house.org,+439549582331,discord:554855344" I've made my intentions clear that I want to use email, SMS and Discord.

    On the other hand, no targets defined doesn't mean a notification should go to either ALL or NONE. It probably shouldn't target a persistent notification or a siren, on the other hand if there are email addresses and mobile apps defined for people, it makes sense to select them.

6. Home Assistant's native notifications, and custom add-ons, remain unsatisfactory

    There are many ways of doing the same thing, `notify.platform`,`notfiy.send_message`,`notify.mobile_app_my_old_macbook`,`assist_satellite.announce`,`alexa_devices.send_sound` etc, sometimes a dedicated action per target, sometimes a generic action, sometimes to an entity, sometimes to a device.

    Notify Entities regularize the interface but have very limited functionality, and the purist implementation means all email addresses must be pre-registered in config before use. (Some recognition of external entities with unambiguous name formats is overdue).

    v2.0.0 of Supernotify has started pulling away from the 'legacy' notification platform, with separate config, and a much easier to use notification automation UI.

7. Align with Home Assistant architecture and standards

    Make Supernotify more accessible to more users, including non-technical ones who will never use YAML. Supernotify should itself make HomeAssistant more accessible, for example by simplifying mobile push setup.

    Keep the Platinum quality scale level, self-assessed in `quality_scale.yaml`, with each new rule met as it is added

    Note the tension with Principle #6

8. Align with a likely vision of the future home automation

    AI will be increasingly used to drive automation, from advanced users using it for YAML to others who won't even touch ConfigFlow UI. Documentation on concepts and configuration will have agents as the primary audience.

    E-mail and SMS use are declining. Only 2% of known HA installs have the SMTP integration, SMS is much more marginal than that.

9. Don't lose intent

    If a user has marked a delivery `enabled: false` then don't confuse this in config or run time with a delivery that has incomplete configuration or not selected.

10. Entia non sunt multiplicanda praeter necessitatem.

    Minimize unnecessary concepts in config, and Home Assistant entities/devices/helpers.

11. Supernotify's own notify entities are handled inside Supernotify

    A notify entity or `notify` action that Supernotify exposes, for a recipient, scenario or delivery, is always short circuited to the
    recipient, scenario or delivery it stands for, wherever it turns up, and is never called through `notify.send_message` or the
    `notify_entity` transport. Each call to one of them starts a new notification, so going out through Home Assistant and back again
    loses the intent of the original notification at best, and loops forever at worst.

    Where one can't be short circuited, for example a scenario's notify entity in a delivery's target, too late in the notification
    for the scenario to be applied, it is dropped with a warning. As a backstop, any of them called while a notification is being
    delivered is ignored.

12. High Level Common Language Only

![Competing Standards](https://imgs.xkcd.com/comics/standards.png)

Best example of the possible dangers here are for `mobile_push`. The Home Assistant companion app doesn't genericize much across Android or Apple so many of the features need hand-crafted `data` sections to use them. Some of these features might need further tweaks based on manufacturer, model, age of OS etc.

The application of this principle in the `mobile_push` case is:

- Let people provide the documented android and apple `data` elements and make them work as Home Assistant document says
- Offer *higher level functionality* that is often not mobile specific
   - For example, priority, long-running notification, camera image
   - Translate that to high quality android or apple `data` elements, just as they would be for email or persistence
- Try to avoid slipping into a low level os-neutral schema
  - If Samsung phones need an extra field to make them work, then that's probably worth including, since they are a massively popular brand, though that remains a slippery slope

13. Trust the administrator, not the notification

    Supernotify runs inside Home Assistant with everything Home Assistant can do, so who and what it trusts is
    decided for each feature, not assumed.

    a. Administrators

    Whoever sets Supernotify up is trusted completely. Configuration, including its templates, is theirs.

    b. Other users, and whatever calls the actions

    Home Assistant lets any user call any action, so sending and snoozing notifications is open to the household.
    Anything that gives back configuration or the content of notifications, removes things, or reads files
    from the server, is for administrators, and Supernotify checks that itself.

    c. The content of a notification

    Message text, links and images often start outside Home Assistant, in an incoming message, a camera, a
    calendar or an AI agent, so nothing in a notify call is trusted. It isn't rendered as a template, used as
    HTML, read as a file path, or fetched from anywhere, without a check that fits, and the safer behaviour is
    the default.

    Where Home Assistant has a protection, such as `allowlist_external_dirs` or admin-only actions, use it rather
    than invent one (Principle 7). Where the safer behaviour would break existing installs, make it the default
    for new ones and put the rest on the [roadmap](../help/roadmap.md#security).

    Credentials are never given back, logged or archived. See [SECURITY.md](https://github.com/rhizomatics/supernotify/blob/main/SECURITY.md)
    for the measures in place.

14. Changing a delivery never selects it

    Choosing where a notification goes and changing how it goes there are separate, and are configured separately.
    A change, such as a different chime tune, a target or a message template, only applies to a delivery that
    something else has already selected. Leaving a setting out never sends a notification anywhere new.

    !!! note
        Scenarios have the flexibility to override this, and enable, disable or change deliveries. A scenario delivery with `enabled: true` or no `enabled` key switches the delivery on as well as changing it, and only an empty `enabled:` just changes it. That stays for existing installs, with a log line at startup naming what each scenario switches on.

    An action call is different from a scenario. A scenario is an abstract rule, which can apply to no notifications or to many, while a call states a specific intention for a single notification. So naming a delivery in a call is selecting it, and its `enabled` defaults to `true`, even over a scenario that switched it off. `enabled: false` switches it off, and an empty `enabled:` acts as it does in a scenario, and changes the delivery only if something else selected it.

    Presets, rules, and anything a script or AI Task returns, keep the two apart. Each transport entry in a preset says whether it forces the transport on, forces it off, or changes it only if something else selected it - see [Selecting versus Changing Deliveries](rfcs/0014-presets.md#selecting-versus-changing-deliveries).

15. Combine whole pieces, never merge inside them

    Presets, rules, groups, and anything a script or AI Task returns, each add whole entries: targets, media entries, mobile actions, transport entries. Nothing is merged inside an entry. Anything finer needs a Delivery or Scenario in YAML.

    - The call's own entries and values win over any preset
    - Presets are applied in the order listed, first to last, so where two conflict the one later in the list wins. Where two give the same transport, the later one's whole entry is used, with a warning when composing the notification if that changes the priority. The entry not used is recorded in the delivery provenance
    - A rule can be set so its entries aren't overridden this way
    - Media and mobile actions are added in order, the call's own first, then presets, then rules, and exact duplicates are dropped
    - Rules are matched against the call as made, before any preset or rule is applied
    - Implicit recipients are used only when nothing else gives a target
    - Scenarios apply last, with their own merge rules, except that a recipient's own `data` for a delivery wins over a scenario's

16. Updating what was already sent is not a new notification

    A live activity is started once, then updated and ended in place. Its updates and end go to the devices the start reached,
    and skip delivery selection, scenarios and the duplicate check, which are all for deciding whether and where to notify.
    A caller only says what has changed, and Supernotify keeps what is needed to update or close it, cleaning up whatever a
    caller leaves behind. See [RFC0005](rfcs/0005-supernotify-tracked-notifications.md).

    The same goes for retries, redeliveries after a snooze and anything else sent again for one notification. A notification
    is about reaching a person, not about the calls made to integrations, so it keeps one `notification_id` for its whole
    life, and each send is recorded on it as another delivery attempt.

    Calling `supernotify.notify` again with the same tracker is different. Each call is a notification of its own, decided
    afresh, and the tracker only lets a transport replace the last one. See [RFC0020](rfcs/0020-pending-notifications.md#decisions).

17. Every decision leaves a trace

    Whatever Supernotify decides, such as which deliveries, targets or devices are used and why others aren't, can be found
    afterwards. For a notification it's in the archive, and its debug trace. For what isn't archived, or not yet, like a
    live activity still running, it's in the log at `INFO`, once, when the decision is made, and not repeated for each call
    that changes nothing.

18. A transport says what it can do, a delivery says what it does

    A transport's features are only defaults. A delivery can switch any of them on or off, so a Generic delivery can
    take actions or camera snapshots, and a Mobile Push delivery can drop its buttons. Generic is a transport factory,
    with sensible defaults for each kind of action it knows, rather than one transport. Features that aren't tied to one
    platform, like mobile actions, live in shared code, and each transport decides what to do with them. See
    [RFC0019](rfcs/0019-transport-factory.md).

    Code that only makes sense for one transport lives in that transport's module, never in shared modules. Code for a
    feature can be shared, even if only one transport has that feature so far. Config flow should follow this too, though
    it's harder there, since the forms aren't split up by transport. Existing code that breaks this is to be fixed, not copied.

19. The archive is a record, not a working store

    A notification that is still in flight, such as one waiting for a receipt or an acknowledgment, or a live activity still
    running, is kept in Home Assistant's storage, updated as its state changes, and survives a restart. Once it's finished,
    it's passed to the archive once, and the archive never changes it after that. Anything that needs to keep working, like
    acknowledging, snoozing or ending a live activity, never depends on the archive, which is optional.

## How the design changes

- Major changes are planned as [RFCs](rfcs/index.md) ([design policy](https://hq.rhizomatics.org.uk/policies/design/)). They're
  listed with every other Rhizomatics product's on the [HQ RFCs page](https://hq.rhizomatics.org.uk/rfcs/).
- Expected work, large and small, is summarised in the [roadmap](../help/roadmap.md).
- Releases follow the [release policy](https://hq.rhizomatics.org.uk/policies/release/): semantic versions, immutable, built and
  published by GitHub Actions.
