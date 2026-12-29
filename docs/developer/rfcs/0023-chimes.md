# RFC0023 - Chimes

| Raised | Status | Closed | Implementation |
|---|---|---|---|
| 2026-12-28 | Draft | | |

By Jey Burrows.

This has been an aspiration on the [roadmap](../../help/roadmap.md#chime), not a plan. This draft is a first attempt at one, from reading
the code. Nothing here has been tried, and most of it is a suggestion. What's agreed is under [Decisions](#decisions).

## Summary

Make a **chime** something people create in the UI and then send to, like a phone: *Doorbell*, *Visitor chime*, *Sleigh bells*,
*Gong*, *Dive-dive-dive*. Each is a notify entity with a simple name, which stands for whatever that means in this house. *Doorbell* may
be a wireless 433MHz bell, a sound on every Echo, and a script, each doing something quite different.

It replaces YAML chime aliases, and chime deliveries for anyone starting afresh.

## Motivation

- Chimes are one of the parts of Supernotify that can't be set up without YAML
- [Scenario helpers](./0022-scenario-helpers.md#chimes) depend on it. They pick transports, not deliveries, so "chime" alone
  can't say *the visitor chime and not the doorbell*. In one real set of 26 scenarios, 9 need this
- [AutoNotify](./0016-autonotify.md) is to have chimes, and no Chime transport
- An alias is found by the name of a tune, and so has to be typed. A notify entity can be picked from a list, and has an area,
  labels and an icon

## What there is now

An alias, such as `doorbell`, maps one name to a sound for each kind of device:

```yaml
chime_aliases:
  doorbell:
    alexa_devices: amzn_sfx_doorbell_chime_02
    switch:
      target: switch.chime_ding_dong
```

A notification then needs a chime delivery, and `chime_tune: doorbell` in its data. What plays it depends on the entry:

| The alias entry has | It plays on |
|---|---|
| A `target` | Just that |
| No target, for Alexa Devices | The Alexa devices in the notification, otherwise all of them |
| No target, for anything else | Whatever of that kind is in the notification or the delivery |

So an alias can be only half of a chime, with the delivery holding the rest.

A YAML chime delivery can already be a notify entity, with `notify_entity`. That shows the idea works, but it selects the
delivery and leaves the default recipients in place, so sending to it reaches phones too.

## What people see

**Add chime**, on the Supernotify integration page, next to *Add recipient* and *Add transport*:

1. **Name**, such as *Visitor chime*
2. **What plays it**: one or more speakers, sirens, switches or scripts of the same kind
3. **What it plays**, with a form to suit:

    | Plays on | Choose |
    |---|---|
    | Alexa Devices | A sound from Alexa's list, or type another |
    | Siren | One of its tones if it has any, volume, duration |
    | Media player, including Alexa Media Player | Something from the media browser, or type an address or sound name |
    | Switch | Nothing. Often each switch is one melody |
    | Script | Values to pass to it. It also gets the message, title and priority |

4. **Add something else that plays it**, or finish

So *Doorbell* can be a sound on every Echo and a wireless bell as well. It appears as `notify.doorbell`.

### What chimes are for

| Use | Example | What's needed |
|---|---|---|
| **Instead of a message** | A gong when the washing's done, and nothing said | Send to the chime alone |
| **To draw attention to one** | The doorbell, and "someone's at the front door" | Send to both. Which is heard first isn't controlled, see [Sound, then speech](#sound-then-speech) |
| **To make a noise** | An intruder: sirens, bells and Echos, with phones and e-mail too | Everything at once, and nothing held back |

### Using one

- **In a notification**, as a target, alone or with others: `target: [person.sam, notify.doorbell]`
- **In a scenario**: *Also send to* Sheep chime, or *Instead of* Visitor chime *use* Sleigh bells
- **In anything that takes a notify entity**, such as `notify.send_message`

The message isn't spoken or shown, and only a script gets it. To hear a chime, send it any message.

## How it works

- **Stored** as a config subentry, as recipients and transports are, with no YAML form
- **Recognized as Supernotify's own** when it's a target, and played directly, never by calling the entity
  ([Principle 11](../design_principles.md)). Recipients' entities are handled that way now
- **Played by the code that chimes now.** Each kind of device already has its own small builder in `chime.py`, and only where the
  settings come from changes
- **Recorded** in the archive by name, with each call made ([Principle 17](../design_principles.md))
- **Unavailable** as an entity only when nothing that plays it is available. One Echo being off doesn't stop the rest
- **Part of the shared engine**, if there is one ([RFC0018](./0018-shared-library.md)), so that AutoNotify has the same chimes

### Chimes and other targets

Recipients are used by default only when nothing else gives a target. For chimes that depends on who asked:

| The chime comes from | Default recipients |
|---|---|
| The call, with no other target | Not used. Only the chime was asked for |
| A scenario | Still used, as [RFC0022](./0022-scenario-helpers.md#chimes) needs |

The first differs from a YAML delivery's notify entity now. To add a chime to the usual recipients from a call, list them both. The group
for the default recipients, planned in [RFC0008](./0008-target_groups.md#auto-generated), would make that easy.

### Sound, then speech

Everything in a notification is sent at the same time, so a chime and an announcement can overlap, or come in either order.
Chimes won't try to control that: the devices are too different, and most don't say when a sound has ended.

Where the order matters, the sound goes inside the spoken message, using the voice assistant's own markup (SSML). The assistant then
gets the timing exactly right. That's a matter for the spoken transports and not for chimes, and works now for Alexa, with a
message template as in the [Alexa Whispering](../../recipes/alexa_whisper.md) and
[Seasonal Greetings](../../recipes/seasonal_greetings.md) recipes. In time the template can be in a preset for the transport
([RFC0014](./0014-presets.md)). It only covers sounds the assistant itself can play, so not a wireless bell.

### Repeats and snoozing

- **A chime is never suppressed as a duplicate**, unless somebody chooses that. Two rings of a doorbell are often two visitors. An
  announcement sent with it still follows the [usual rules](../../configuration/dupe_detection.md), so the second ring may
  be heard with nothing said
- **An irritating chime can be snoozed** by name. Snoozing now covers deliveries, transports, priorities, cameras and tags, so a chime
  has to be added to those, and to the `snooze` and `silence` actions
- **Snoozing everything** stops chimes too, and snoozing one person doesn't

## What a chime includes

A chime is both the sounds and what plays them, so that one name is all anyone needs to know, whatever is behind it. It isn't
a sound to be sent somewhere, nor one device.

For a sound in several places, *What plays it* can be all Alexa devices, as now. The same sound in two places, to be used
separately, is two chimes. Playing a chime only in some areas could come later.

## Moving from YAML

A repair offers to copy aliases to chimes. YAML ones keep working, and stay the only kind that `chime_tune` looks up.

| In YAML | Becomes |
|---|---|
| An alias where every entry has a `target`, or is for Alexa Devices | A chime |
| An entry with neither | Needs the delivery's targets, so is filled in from the delivery that uses it. If several do, there's a chime for each |
| A chime delivery with a fixed tune | The chime itself |
| `chime_siren_all` | Stays for YAML. A chime with every siren does the same, but doesn't pick up new ones |
| `rest_command` | A script that calls it, rather than another form |

The Chime transport stays for YAML deliveries. It isn't offered in presets or scenario helpers.

## Phasing

1. **Create chimes in the UI**, and use them as targets, never suppressed as duplicates, and snoozed by name
2. **Copy YAML aliases over**
3. **Scenario helpers** adding and swapping them, as part of [RFC0022](./0022-scenario-helpers.md)

Later, if wanted:

- **A choice of sounds**, picked at random, so that nobody is driven mad by sleigh bells
- **Only some of the time**, for the same reason
- **Only in some areas**

1 is useful without RFC0022, and needs nothing from presets, so could be built first.

## Alternatives

- **Holding back speech until a chime has sounded**, by a pause or an estimate. Tricky to get right across devices, and markup does it
  exactly. Turned down
- **A chime as a sound only**, with the call saying where. Fewer chimes in a big house, but the call needs two things that have to
  match, as aliases do now, and the entity can't do anything alone. Turned down
- **A chime for each device and sound**, such as *Doorbell in the kitchen*. Simple to build, but far too many entities, and no one name
  for different devices. Turned down
- **A form for aliases on the Chime transport.** The least work, but still needs a delivery to use one, so it doesn't help scenario
  helpers or AutoNotify
- **A preset for each chime.** One idea fewer, but a preset changes how a transport is used, and isn't something to send to. A
  scenario would again need to say which use of the transport it means
- **A separate chime integration**, made in *Settings > Helpers*. It would work without Supernotify, but be one more thing to
  install, and Supernotify would see only a notify entity, not what was played or why it failed
- **Home Assistant scripts**, one for each chime. Works today with nothing new, for people happy to write one, but a script
  isn't a notify entity, and there's no help with finding sounds. Still the way to do anything unusual

## Open questions

1. **Is a longer list of subentries acceptable?** Ten chimes make ten more on a page that's
   [already long](../../help/roadmap.md#managing-many-subentries)
2. **Can the Alexa sound list be read from Home Assistant?** It's in that integration's action description, which isn't meant as an
   interface. The alternative is our own copy, which goes out of date
3. **What about sounds Amazon drops** when too many are sent, as in
   [#379](https://github.com/rhizomatics/supernotify/issues/379)? Chimes that play on every Echo make it more likely, and never
   suppressing repeats does too

## Decisions

- 2026-12-28: Chimes are to be notify entities created in the UI, in place of YAML chime aliases, and scenarios pick them as such.
  From [RFC0022](./0022-scenario-helpers.md#decisions)
- 2026-12-29: What plays a chime is part of its definition. The point is one simple name for very different devices, with very
  different results
- 2026-12-29: Chimes have three uses: instead of a message, to draw attention to one, and to make a noise in an emergency
- 2026-12-29: Chimes aren't suppressed as duplicates by default. There's no right answer for everyone, and an irritating one can be snoozed
- 2026-12-29: Chimes aren't timed against speech, as it's too tricky to be worth it. A sound that has to come before the words goes in
  the voice assistant's markup, so isn't a chime at all
