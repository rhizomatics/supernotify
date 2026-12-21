# RFC0019 - Transport Factory

| Raised | Status | Closed | Implementation |
|---|---|---|---|
|  | Draft |  |  |

## Motivation

Generic transport acts as a transport factory at present, with some mini-transports like `ntfy` and `script`.

> Arguably `chime` transport is a notify entity factory

Code is scrappy, from many iterations of giving it a little bit more flexibility, or a little bit more insight to certain integrations.

The simpler UI approach to Supernotify proposed in other RFCs and Projects downplays deliveries and makes transports the primary thing that notifications interact with, modified perhaps by a `pre-set`. This works for most transports, except Generic, which relies on being able to create each `delivery` as a very different mini `transport`.


## Appendix

>
From the work on HASS Agent support via generic

[#395](https://github.com/rhizomatics/supernotify/issues/395) showed that what a delivery can do is fixed by its transport,
though a Generic `mqtt.publish` delivery and a Generic `notify.<x>` delivery can do very different things.


### Generic as a Transport Factory

With deliveries overriding their transport's features ([#396](https://github.com/rhizomatics/supernotify/issues/396)), Generic sets sensible default features for each kind of action it knows about, from its domain or `handle_as_domain`.
A delivery can still override them, for example to put a title into `mqtt`.

| Handled as                                                    | Default features                           |
|---------------------------------------------------------------|--------------------------------------------|
| legacy `notify.*`, `notify.send_message`, `script`, any other | `MESSAGE` `TITLE`, as now                  |
| `hass_agent`                                                  | `MESSAGE` `TITLE` `ACTIONS`                |
| `notify_events`, `ntfy.publish`                               | `MESSAGE` `TITLE` `IMAGES`                 |
| `mqtt`, `input_text`                                          | `MESSAGE`                                  |
| `tts`                                                         | `MESSAGE` `SPOKEN`                         |
| `siren`                                                       | `SOUND`                                    |
| `switch`, `light`, `rest_command`                             | none                                       |

!!! note "Change in behaviour"
    Without `TITLE`, or with `SPOKEN`, the envelope uses the title as the message where there's no message. So `mqtt`,
    `input_text` and `tts` Generic deliveries send something for a notification with only a title, and `tts` uses a
    `spoken_message`.

`mqtt` and `tts` in Generic are deprecated, with a repair issue as for `ntfy.publish`, since the `mqtt` and `tts`
transports do everything Generic does for them, including `tts.<platform>_say`.

Domain handling for the others stays inside Generic. Any of them could become a transport of its own, with discovery,
if there's demand. Generic doesn't discover anything: the action is always given by the delivery.

## Related Features

Built as separate issues, started by [#395](https://github.com/rhizomatics/supernotify/issues/395):

- [#396](https://github.com/rhizomatics/supernotify/issues/396) Deliveries can override their transport's features, which Generic's defaults below rely on
- [#397](https://github.com/rhizomatics/supernotify/issues/397) Actions and action groups for any transport that declares `ACTIONS`
- [#398](https://github.com/rhizomatics/supernotify/issues/398) HASS.Agent handling in the Generic transport
- [#399](https://github.com/rhizomatics/supernotify/issues/399) Recipients can add and remove personal devices
