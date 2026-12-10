from typing import cast

import pytest
from homeassistant.const import (
    CONF_DEBUG,
)
from homeassistant.core import HomeAssistant, SupportsResponse
from homeassistant.exceptions import NoEntitySpecifiedError

from custom_components.supernotify.const import (
    CONF_DATA,
    CONF_DEVICE_DISCOVERY,
    CONF_INCLUSION,
    CONF_OPTIONS,
    CONF_TRANSPORT,
    INCLUSION_DEFAULT,
    TRANSPORT_CHIME,
)
from custom_components.supernotify.delivery import Delivery
from custom_components.supernotify.envelope import Envelope
from custom_components.supernotify.model import SuppressionReason, Target
from custom_components.supernotify.notification import Notification
from custom_components.supernotify.options import OPTION_DEVICE_DISCOVERY
from custom_components.supernotify.transports.chime import (
    ChimeTargetConfig,
    ChimeTransport,
    MediaPlayerChimeTransport,
    RestCommandChimeTransport,
    ScriptChimeTransport,
)
from tests.components.supernotify.doubles_lib import service_call
from tests.components.supernotify.hass_setup_lib import MockGroup, TestingContext
from tests.components.supernotify.transports.schema_usage import SchemaCase, assert_schema_usage, sizes


async def test_deliver() -> None:
    """Test on_notify_chime"""
    context = TestingContext(
        deliveries={"chimes": {CONF_TRANSPORT: TRANSPORT_CHIME}},
        devices=[("alexa_devices", "ffff0000eeee1111dddd2222cccc3333", False)],
    )

    uut = ChimeTransport(context, {CONF_DEVICE_DISCOVERY: True})
    await context.test_initialize(transport_instances=[uut])
    await uut.initialize()

    envelope = Envelope(
        Delivery("chimes", context.delivery_config("chimes"), uut),
        Notification(context, message="for script only"),
        target=Target([
            "switch.bell_1",
            "script.alarm_2",
            "media_player.living_room",
            "siren.lobby",
            "ffff0000eeee1111dddd2222cccc3333",
        ]),
        data={"chime_tune": "boing_01", "chime_duration": 10, "chime_volume": 1},
    )
    await uut.deliver(envelope)
    assert envelope.skipped == 0
    assert envelope.delivered == 1

    context.hass.services.async_call.assert_has_calls(  # type: ignore
        [
            service_call("switch", "turn_on", target={"entity_id": "switch.bell_1"}),
            service_call(
                "script",
                "turn_on",
                target={"entity_id": "script.alarm_2"},
                service_data={
                    "variables": {
                        "message": "for script only",
                        "title": None,
                        "priority": "medium",
                        "chime_tune": "boing_01",
                        "chime_volume": 1,
                        "chime_duration": 10,
                    }
                },
            ),
            service_call(
                "media_player",
                "play_media",
                target={"entity_id": "media_player.living_room"},
                service_data={
                    "media": {
                        "media_content_id": "boing_01",
                        "media_content_type": "sound",
                    }
                },
            ),
            service_call(
                "siren",
                "turn_on",
                target={"entity_id": "siren.lobby"},
                service_data={"duration": 10, "volume_level": 1, "tone": "boing_01"},
            ),
            service_call(
                "alexa_devices",
                "send_sound",
                service_data={"device_id": "ffff0000eeee1111dddd2222cccc3333", "sound": "boing_01"},
            ),
        ],
        any_order=False,
    )
    assert len(envelope.calls) == 5


async def test_deliver_alias() -> None:
    """Test on_notify_chime"""
    ctx: TestingContext = TestingContext(
        transports={
            TRANSPORT_CHIME: {
                "delivery_defaults": {
                    "target": [
                        "media_player.kitchen_alexa",
                        "media_player.hall_echo",
                        "ffff0000eeee1111dddd2222cccc3333",
                    ],
                    "options": {
                        "chime_aliases": {
                            "doorbell": {
                                "media_player_hall": {
                                    "tune": "home/amzn_sfx_doorbell_chime_01",
                                    "target": "media_player.hall_echo",
                                },
                                "media_player": "home/amzn_sfx_doorbell_chime_02",
                                "alexa_devices": "bell01",
                                "switch": {"target": "switch.chime_ding_dong"},
                                "script": {
                                    "target": "script.front_door_bell",
                                    "data": {"visitor_name": "Guest"},
                                },
                            }
                        }
                    },
                },
            }
        },
        viable_transport_types=[ChimeTransport],
        deliveries={
            "chimes": {
                CONF_TRANSPORT: TRANSPORT_CHIME,
                CONF_DATA: {"chime_tune": "doorbell"},
                CONF_INCLUSION: [INCLUSION_DEFAULT],
            }
        },
    )

    await ctx.test_initialize()
    n = Notification(ctx, message="for script only")
    await n.initialize()
    await n.deliver()

    envelope = n.delivered_envelopes[0]
    assert envelope.skipped == 0
    assert envelope.error_count == 0
    assert envelope.delivered == 1

    ctx.hass.services.async_call.assert_has_calls(  # type: ignore
        [
            service_call(
                "media_player",
                "play_media",
                target={"entity_id": "media_player.hall_echo"},
                service_data={
                    "media": {
                        "media_content_type": "sound",
                        "media_content_id": "home/amzn_sfx_doorbell_chime_01",
                    }
                },
            ),
            service_call("switch", "turn_on", target={"entity_id": "switch.chime_ding_dong"}),
            service_call(
                "alexa_devices",
                "send_sound",
                service_data={"device_id": "ffff0000eeee1111dddd2222cccc3333", "sound": "bell01"},
            ),
            service_call(
                "media_player",
                "play_media",
                target={"entity_id": "media_player.kitchen_alexa"},
                service_data={
                    "media": {"media_content_type": "sound", "media_content_id": "home/amzn_sfx_doorbell_chime_02"}
                },
            ),
            service_call(
                "script",
                "turn_on",
                target={"entity_id": "script.front_door_bell"},
                service_data={
                    "variables": {
                        "message": "for script only",
                        "title": None,
                        "priority": "medium",
                        "chime_tune": "doorbell",
                        "visitor_name": "Guest",
                        "chime_volume": None,
                        "chime_duration": None,
                    }
                },
            ),
        ],
        any_order=True,
    )
    assert len(envelope.calls) == 5


async def test_script_debug() -> None:
    context = TestingContext(
        transports={
            TRANSPORT_CHIME: {
                "delivery_defaults": {
                    "options": {
                        "chime_aliases": {
                            "doorbell": {
                                "script": {
                                    "target": "script.front_door_bell",
                                    "data": {"visitor_name": "Guest"},
                                },
                            }
                        }
                    },
                },
            }
        },
        deliveries={
            "chimes": {CONF_TRANSPORT: TRANSPORT_CHIME, CONF_DEBUG: True, CONF_DATA: {"chime_tune": "doorbell"}}
        },
        services={"script": [{"action": "turn_on", "supports_response": SupportsResponse.OPTIONAL}]},
    )

    await context.test_initialize()
    uut = context.transport(TRANSPORT_CHIME)

    envelope: Envelope = Envelope(context.delivery("chimes"), Notification(context, message="for script only"))
    await uut.deliver(envelope)

    context.hass.services.async_call.assert_has_calls(  # type: ignore
        [  # type: ignore
            service_call(
                "script",
                "turn_on",
                service_data={
                    "variables": {
                        "visitor_name": "Guest",
                        "message": "for script only",
                        "title": None,
                        "priority": "medium",
                        "chime_tune": "doorbell",
                        "chime_volume": None,
                        "chime_duration": None,
                    },
                },
                blocking=True,
                context=None,
                return_response=True,
                target={"entity_id": "script.front_door_bell"},
            )
        ],
        any_order=True,
    )


async def test_default_discovery_inheritance():
    ctx = TestingContext(
        transports={
            TRANSPORT_CHIME: {
                "delivery_defaults": {CONF_OPTIONS: {"chime_aliases": {"doorbell": {"alexa_devices": "bell01"}}}}
            }
        },
        deliveries={
            "chime_1": {
                CONF_TRANSPORT: TRANSPORT_CHIME,
                CONF_OPTIONS: {"chime_aliases": {"doorbell": {"media_player": "amzn_sfx_doorbell"}}},
            },
            "chime_2": {CONF_TRANSPORT: TRANSPORT_CHIME},
            "chime_3": {CONF_TRANSPORT: TRANSPORT_CHIME, CONF_DATA: {"chime_duration": 10}},
        },
        viable_transport_types=[ChimeTransport],
    )
    await ctx.test_initialize()
    # "chime_1"/"chime_2"/"chime_3" are explicit; "chime" is also auto-configured for the
    # same transport, explicit-only since the others already cover implicit selection
    assert len(ctx.delivery_registry.deliveries) == 4
    for delivery in ctx.delivery_registry.deliveries.values():
        assert delivery.option_bool(OPTION_DEVICE_DISCOVERY)
    assert (
        ctx.delivery("chime_1").transport_data["chime_aliases"]["doorbell"]["media_player"]["tune"]
        == "amzn_sfx_doorbell"
    )
    assert ctx.delivery("chime_2").transport_data["chime_aliases"]["doorbell"]["alexa_devices"]["tune"] == "bell01"


class MockSiren:
    def __init__(self) -> None:
        pass


async def test_deliver_to_group() -> None:
    """Test on_notify_chime"""
    context = TestingContext(
        deliveries={
            "chimes": {
                CONF_TRANSPORT: TRANSPORT_CHIME,
                CONF_DATA: {"chime_tune": "dive_dive_dive"},
            }
        },
        entities={
            "group.alexa": MockGroup(["media_player.alexa_1", "media_player.alexa_2"]),
            "group.chime": MockGroup(["switch.bell_1"]),
        },
    )

    uut = ChimeTransport(context, {CONF_DEVICE_DISCOVERY: True})
    await context.test_initialize(transport_instances=[uut])
    await uut.initialize()

    await uut.deliver(
        Envelope(
            Delivery("chimes", context.delivery_config("chimes"), uut),
            Notification(context),
            target=Target(["group.alexa", "group.chime", "script.siren_2"]),
        )
    )
    assert context.hass.services.async_call.call_count == 4  # type: ignore
    context.hass.services.async_call.assert_has_calls(  # type: ignore
        [
            service_call(
                "script",
                "turn_on",
                target={"entity_id": "script.siren_2"},
                service_data={
                    "variables": {
                        "message": None,
                        "title": None,
                        "priority": "medium",
                        "chime_tune": "dive_dive_dive",
                        "chime_volume": None,
                        "chime_duration": None,
                    }
                },
            ),
            service_call("switch", "turn_on", target={"entity_id": "switch.bell_1"}),
            service_call(
                "media_player",
                "play_media",
                target={"entity_id": "media_player.alexa_1"},
                service_data={
                    "media": {
                        "media_content_type": "sound",
                        "media_content_id": "dive_dive_dive",
                    }
                },
            ),
            service_call(
                "media_player",
                "play_media",
                target={"entity_id": "media_player.alexa_2"},
                service_data={
                    "media": {
                        "media_content_type": "sound",
                        "media_content_id": "dive_dive_dive",
                    }
                },
            ),
        ],
        any_order=True,
    )


async def test_deliver_rest_command() -> None:
    context = TestingContext(
        transports={
            TRANSPORT_CHIME: {
                "delivery_defaults": {
                    "options": {
                        "chime_aliases": {
                            "siren": {
                                "alexa_devices": "amzn_sfx_trumpet_bugle_04",
                                "switch": {"target": "switch.chime_sax"},
                                "rest_command": {
                                    "target": "rest_command.camera_siren",
                                    "data": {"alarm_code": "11"},
                                },
                                "rest_command_alt_1": {
                                    "domain": "rest_command",
                                    "target": "invalid_target_id",
                                },
                                "rest_command_alt_2": {
                                    "target": "rest_command.valid_target_id",
                                },
                            }
                        }
                    },
                },
            }
        },
        deliveries={"siren": {CONF_TRANSPORT: TRANSPORT_CHIME, CONF_DATA: {"chime_tune": "siren"}}},
        services={"rest_command": ["camera_siren"], "alexa_devices": ["send_sound"], "switch": ["turn_on"]},
    )

    await context.test_initialize()
    uut = context.transport("chime")
    await uut.initialize()

    await uut.deliver(
        Envelope(
            context.delivery("siren"),
            Notification(context),
        )
    )
    assert context.hass.services.async_call.call_count == 3  # type: ignore
    context.hass.services.async_call.assert_has_calls(  # type:ignore
        [
            service_call("switch", "turn_on", target={"entity_id": "switch.chime_sax"}),
            service_call("rest_command", "camera_siren", service_data={"alarm_code": "11"}),
            service_call("rest_command", "valid_target_id"),
        ],
        any_order=True,
    )


async def test_deliver_sound_sirens() -> None:
    context = TestingContext(
        entities={"siren.upstairs": MockSiren(), "siren.porch": MockSiren(), "siren.shed": MockSiren()},
        transports={
            TRANSPORT_CHIME: {
                "delivery_defaults": {
                    "options": {
                        "chime_aliases": {
                            "red_alert": {
                                "siren": {"tune": "emergency"},
                            }
                        }
                    },
                },
            }
        },
        deliveries={"siren": {CONF_TRANSPORT: TRANSPORT_CHIME, CONF_DATA: {"chime_tune": "red_alert"}}},
    )

    await context.test_initialize()
    uut = context.transport("chime")
    await uut.initialize()

    await uut.deliver(
        Envelope(
            context.delivery("siren"),
            Notification(context),
            target=Target(["siren.upstairs", "siren.porch"]),
        )
    )
    assert context.hass.services.async_call.call_count == 2  # type: ignore
    context.hass.services.async_call.assert_has_calls(  # type: ignore
        [
            service_call(
                "siren", "turn_on", target={"entity_id": "siren.upstairs"}, service_data={"tone": "emergency"}
            ),
            service_call("siren", "turn_on", target={"entity_id": "siren.porch"}, service_data={"tone": "emergency"}),
        ],
        any_order=True,
    )


async def test_documentation_example() -> None:
    """Kept in step with the Example section of docs/transports/chime.md"""
    ctx = TestingContext(
        transports="""
  chime:
    delivery_defaults:
        target:
        - media_player.kitchen_echo
        - media_player.bedroom
        - ffff0000eeee1111dddd2222cccc3333 # Alexa Devices device_id
        options:
            device_discovery: True
            device_model_select:
                exclude: Speaker Group
            chime_aliases:
                doorbell: #alias
                    alexa_devices: # integration domain or label ( if label then domain must be a key in the config )
                        tune: amzn_sfx_cat_meow_1x_01
                    media_player:
                        # resolves to media_player/play_media with sound configured for this path
                        tune: home/amzn_sfx_doorbell_chime_02
                        # entity_id list defaults to `target` of transport default or action call
                        # this entry can also be shortcut as `media_player: home/amzn_sfx_doorbell_chime_02`
                    media_player_alt:
                        # Not all the media players are Amazon Alexa based, so override for other flavours
                        tune: raindrops_and_roses.mp4
                        target:
                            - media_player.hall_custom # domain inferred from target
                    switch:
                        # resolves to switch/turn_on with entity id switch.ding_dong
                        target: switch.chime_ding_dong
                    siren_except_bedroom:
                        # resolves to siren/turn_on with tune bleep and default volume/duration
                        tune: bleep
                        domain: siren # domain must be explicit since key is label not domain and no explicit targets
                    siren_bedroom:
                        alias: Short and quiet burst for just the bedroom siren
                        domain: siren
                        tune: bleep
                        target: siren.bedroom
                        volume: 0.1
                        duration: 5
                    script:
                        alias: Run a Home Assistant script defined elsewhere in config
                        target: script.pull_bell_cord
                        data:
                            duration: 25
                    rest_command:
                        alias: call a rest api passing data to the templated URL
                        target: rest_command.api_call_to_camera_alarm
                        data:
                            alarm_tone: 14

                red_alert:
                    # non-dict defaults to a dict with a single key `tune`
                    alexa_devices: scifi/amzn_sfx_scifi_alarm_04
                    siren: emergency
                    media_player:
                    # tune defaults to alias ('red_alert')
""",
        deliveries={"chimes": {CONF_TRANSPORT: TRANSPORT_CHIME, CONF_INCLUSION: [INCLUSION_DEFAULT]}},
        viable_transport_types=[ChimeTransport],
    )
    await ctx.test_initialize()
    uut: Delivery = Delivery("chimey", {}, transport=ctx.transport("chime"))
    await uut.initialize(ctx)

    assert len(uut.transport_data["chime_aliases"]) == 2
    doorbell = uut.transport_data["chime_aliases"]["doorbell"]
    assert len(doorbell) == 8
    assert sum(1 for c in doorbell.values() if c.get("domain") or c.get("target")) == 8

    assert doorbell["alexa_devices"] == {"tune": "amzn_sfx_cat_meow_1x_01", "domain": "alexa_devices"}
    assert doorbell["media_player"] == {"tune": "home/amzn_sfx_doorbell_chime_02", "domain": "media_player"}
    assert doorbell["media_player_alt"]["tune"] == "raindrops_and_roses.mp4"
    assert "domain" not in doorbell["media_player_alt"]  # not a valid domain
    assert doorbell["media_player_alt"]["target"].entity_ids == ["media_player.hall_custom"]
    assert doorbell["switch"]["target"].entity_ids == ["switch.chime_ding_dong"]
    assert doorbell["switch"]["domain"] == "switch"
    assert doorbell["siren_except_bedroom"]["tune"] == "bleep"
    assert doorbell["siren_except_bedroom"]["domain"] == "siren"
    assert doorbell["rest_command"]["target"].entity_ids == ["rest_command.api_call_to_camera_alarm"]
    assert doorbell["rest_command"]["data"] == {"alarm_tone": 14}
    assert doorbell["script"]["target"].entity_ids == ["script.pull_bell_cord"]
    assert doorbell["script"]["data"] == {"duration": 25}
    assert doorbell["siren_bedroom"]["alias"] == "Short and quiet burst for just the bedroom siren"
    assert doorbell["siren_bedroom"]["target"].entity_ids == ["siren.bedroom"]
    assert doorbell["siren_bedroom"]["volume"] == pytest.approx(0.1)
    assert doorbell["siren_bedroom"]["domain"] == "siren"

    red_alert = uut.transport_data["chime_aliases"]["red_alert"]
    assert len(red_alert) == 3
    assert sum(1 for c in red_alert.values() if c["domain"]) == 3
    assert red_alert["media_player"] == {"tune": "red_alert", "domain": "media_player"}
    assert red_alert["siren"] == {"tune": "emergency", "domain": "siren"}
    assert red_alert["alexa_devices"] == {"tune": "scifi/amzn_sfx_scifi_alarm_04", "domain": "alexa_devices"}

    n = Notification(
        ctx, message="ding dong", action_data={"delivery": {"chimes": {"data": {"chime_tune": "doorbell"}}}}
    )
    await n.initialize()
    await n.deliver()
    calls = ctx.hass.services.async_call
    assert calls.call_count == 8  # type: ignore[attr-defined]
    calls.assert_has_calls(  # type: ignore[attr-defined]
        [
            service_call(
                "alexa_devices",
                "send_sound",
                service_data={"device_id": "ffff0000eeee1111dddd2222cccc3333", "sound": "amzn_sfx_cat_meow_1x_01"},
            ),
            service_call(
                "media_player",
                "play_media",
                target={"entity_id": "media_player.kitchen_echo"},
                service_data={
                    "media": {"media_content_type": "sound", "media_content_id": "home/amzn_sfx_doorbell_chime_02"}
                },
            ),
            service_call(
                "media_player",
                "play_media",
                target={"entity_id": "media_player.bedroom"},
                service_data={
                    "media": {"media_content_type": "sound", "media_content_id": "home/amzn_sfx_doorbell_chime_02"}
                },
            ),
            service_call(
                "media_player",
                "play_media",
                target={"entity_id": "media_player.hall_custom"},
                service_data={"media": {"media_content_type": "sound", "media_content_id": "raindrops_and_roses.mp4"}},
            ),
            service_call("switch", "turn_on", target={"entity_id": "switch.chime_ding_dong"}),
            service_call(
                "siren",
                "turn_on",
                target={"entity_id": "siren.bedroom"},
                service_data={"tone": "bleep", "volume_level": pytest.approx(0.1), "duration": 5},
            ),
            service_call(
                "script",
                "turn_on",
                target={"entity_id": "script.pull_bell_cord"},
                service_data={
                    "variables": {
                        "duration": 25,
                        "message": "ding dong",
                        "title": None,
                        "priority": "medium",
                        "chime_tune": "doorbell",
                        "chime_volume": None,
                        "chime_duration": None,
                    }
                },
            ),
            service_call("rest_command", "api_call_to_camera_alarm", service_data={"alarm_tone": 14}),
        ],
        any_order=True,
    )


def test_chime_target_config_no_entity_or_device() -> None:
    with pytest.raises(NoEntitySpecifiedError):
        ChimeTargetConfig()


def test_chime_target_config_device_id_only() -> None:
    cfg = ChimeTargetConfig(device_id="abc123", domain="alexa_devices")
    assert cfg.device_id == "abc123"
    assert cfg.domain == "alexa_devices"
    assert repr(cfg) == "ChimeTargetConfig(device_id=abc123)"


def test_chime_target_config_entity_id_repr() -> None:
    cfg = ChimeTargetConfig(entity_id="switch.bell_1")
    assert repr(cfg) == "ChimeTargetConfig(entity_id=switch.bell_1)"


def test_chime_target_config_unexpected_kwargs() -> None:
    cfg = ChimeTargetConfig(entity_id="switch.bell_1", unknown_kwarg="whatever")
    assert cfg.entity_id == "switch.bell_1"


def test_rest_command_mini_transport_no_entity_name() -> None:
    mini = RestCommandChimeTransport()
    result = mini.build(ChimeTargetConfig(entity_id="rest_command.foo"), entity_name=None)
    assert result is None


def test_script_mini_transport_no_entity_name() -> None:
    ctx = TestingContext(
        deliveries={"chimes": {CONF_TRANSPORT: TRANSPORT_CHIME}}, viable_transport_types=[ChimeTransport]
    )
    mini = ScriptChimeTransport()
    result = mini.build(
        ChimeTargetConfig(entity_id="script.foo"),
        entity_name=None,
        envelope=Envelope(Delivery("chimes", {}, ChimeTransport(ctx)), Notification(ctx, message="test")),
    )
    assert result is None


def test_media_player_mini_transport_with_enqueue_and_announce() -> None:
    mini = MediaPlayerChimeTransport()
    cfg = ChimeTargetConfig(entity_id="media_player.hall", tune="boing")
    result = mini.build(cfg, action_data={"enqueue": "add", "announce": True})
    assert result is not None
    assert result.action_data
    assert result.action_data["enqueue"] == "add"
    assert result.action_data["announce"]


async def test_analyze_target_no_entity_or_device() -> None:
    ctx = TestingContext(
        deliveries={"chimes": {CONF_TRANSPORT: TRANSPORT_CHIME}}, viable_transport_types=[ChimeTransport]
    )
    await ctx.test_initialize()
    uut = cast("ChimeTransport", ctx.transport(TRANSPORT_CHIME))

    envelope = Envelope(Delivery("chimes", ctx.delivery_config("chimes"), uut), Notification(ctx, message="test"))
    cfg = ChimeTargetConfig(entity_id="switch.bell_1")
    cfg.entity_id = None
    cfg.device_id = None
    result = uut.analyze_target(cfg, {}, envelope)
    assert result is None


async def test_analyze_target_unknown_domain() -> None:
    ctx = TestingContext(
        deliveries={"chimes": {CONF_TRANSPORT: TRANSPORT_CHIME}}, viable_transport_types=[ChimeTransport]
    )
    await ctx.test_initialize()
    uut = cast("ChimeTransport", ctx.transport(TRANSPORT_CHIME))

    envelope = Envelope(Delivery("chimes", ctx.delivery_config("chimes"), uut), Notification(ctx, message="test"))
    cfg = ChimeTargetConfig(entity_id="unknown_domain.entity_1")
    result = uut.analyze_target(cfg, {}, envelope)
    assert result is None


async def test_analyze_target_no_matching_mini_transport() -> None:
    ctx = TestingContext(
        deliveries={"chimes": {CONF_TRANSPORT: TRANSPORT_CHIME}}, viable_transport_types=[ChimeTransport]
    )
    await ctx.test_initialize()
    uut = cast("ChimeTransport", ctx.transport(TRANSPORT_CHIME))

    envelope = Envelope(Delivery("chimes", ctx.delivery_config("chimes"), uut), Notification(ctx, message="test"))
    cfg = ChimeTargetConfig(entity_id="input_boolean.test")
    result = uut.analyze_target(cfg, {}, envelope)
    assert result is None


async def test_deliver_exception_in_analyze_target() -> None:
    ctx = TestingContext(
        deliveries={"chimes": {CONF_TRANSPORT: TRANSPORT_CHIME}}, viable_transport_types=[ChimeTransport]
    )
    await ctx.test_initialize()
    uut = ctx.transport(TRANSPORT_CHIME)

    from unittest.mock import patch

    envelope = Envelope(
        Delivery("chimes", ctx.delivery_config("chimes"), uut),
        Notification(ctx, message="test"),
        target=Target(["switch.bell_1"]),
        data={"chime_tune": "boing"},
    )
    with (
        patch.object(uut, "analyze_target", side_effect=Exception("boom")),
        patch("custom_components.supernotify.transports.chime._LOGGER"),
    ):
        result = await uut.deliver(envelope)
    assert result is False


def test_chime_supported_features_and_extra_attributes() -> None:
    ctx = TestingContext(
        deliveries={"chimes": {CONF_TRANSPORT: TRANSPORT_CHIME}}, viable_transport_types=[ChimeTransport]
    )
    uut = ChimeTransport(ctx)
    from custom_components.supernotify.model import TransportFeature

    assert uut.supported_features == TransportFeature.SOUND
    attrs = uut.extra_attributes()
    assert "mini_transports" in attrs


async def test_deliver_with_unrecognized_domain() -> None:
    ctx = TestingContext(
        deliveries={"chimes": {CONF_TRANSPORT: TRANSPORT_CHIME}}, viable_transport_types=[ChimeTransport]
    )
    await ctx.test_initialize()
    uut = ctx.transport(TRANSPORT_CHIME)

    envelope = Envelope(
        Delivery("chimes", ctx.delivery_config("chimes"), uut),
        Notification(ctx, message="test"),
        target=Target(["input_boolean.my_flag"]),
        data={"chime_tune": "boing"},
    )
    result = await uut.deliver(envelope)
    assert result is False


async def test_deliver_without_targets_reports_no_target() -> None:
    """With nothing to ring, the skip says why, rather than leaving it UNKNOWN"""
    ctx = TestingContext(
        deliveries={"chimes": {CONF_TRANSPORT: TRANSPORT_CHIME}}, viable_transport_types=[ChimeTransport]
    )
    await ctx.test_initialize()
    uut = ctx.transport(TRANSPORT_CHIME)

    envelope = Envelope(
        Delivery("chimes", ctx.delivery_config("chimes"), uut),
        Notification(ctx, message="test"),
        target=Target(),
        data={"chime_tune": "high_alert"},
    )
    assert await uut.deliver(envelope) is False
    assert envelope.skip_reason == SuppressionReason.NO_TARGET


def test_build_aliases_with_empty_target() -> None:
    from custom_components.supernotify.transports.chime import build_aliases

    result = build_aliases({"doorbell": {"switch": {"target": []}}})
    assert isinstance(result["doorbell"]["switch"]["target"], Target)
    assert not result["doorbell"]["switch"]["target"].has_targets()


def test_build_aliases_with_exception_in_target() -> None:
    from unittest.mock import patch

    from custom_components.supernotify.transports.chime import build_aliases

    with patch("custom_components.supernotify.transports.chime.Target", side_effect=Exception("bad target")):
        result = build_aliases({"doorbell": {"switch": {"target": "switch.foo"}}})
    assert result == {}


def test_build_aliases_invalid_schema() -> None:
    from custom_components.supernotify.transports.chime import build_aliases

    result = build_aliases({"invalid_alias": {"media_player": {"volume": "loud"}}})
    assert result == {}


def test_build_aliases_unknown_domain_rejected() -> None:
    from custom_components.supernotify.transports.chime import build_aliases

    assert build_aliases({"doorbell": {"lights": {"domain": "light", "target": "light.hall"}}}) == {}


def test_build_aliases_label_without_domain_or_target_dropped() -> None:
    from custom_components.supernotify.transports.chime import build_aliases

    result = build_aliases({"doorbell": {"chimey": {"tune": "bong"}, "switch": {"target": "switch.bell"}}})
    assert list(result["doorbell"]) == ["switch"]


async def test_deliver_alias_with_empty_target_still_chimes_others() -> None:
    ctx = TestingContext(
        deliveries={
            "chimes": {
                CONF_TRANSPORT: TRANSPORT_CHIME,
                CONF_DATA: {"chime_tune": "doorbell"},
                CONF_OPTIONS: {
                    "chime_aliases": {"doorbell": {"switch": {"target": []}, "script": {"target": "script.bell"}}}
                },
            }
        },
        viable_transport_types=[ChimeTransport],
    )
    await ctx.test_initialize()
    assert await ctx.transport(TRANSPORT_CHIME).deliver(
        Envelope(ctx.delivery("chimes"), Notification(ctx, message="hi"))
    )
    assert ctx.hass.services.async_call.call_count == 1  # type: ignore
    assert ctx.hass.services.async_call.call_args.args[:2] == ("script", "turn_on")  # type: ignore


async def test_deliver_alias_target_group_expanded() -> None:
    ctx = TestingContext(
        deliveries={
            "chimes": {
                CONF_TRANSPORT: TRANSPORT_CHIME,
                CONF_DATA: {"chime_tune": "doorbell"},
                CONF_OPTIONS: {"chime_aliases": {"doorbell": {"switch": {"target": "group.chimes"}}}},
            }
        },
        entities={"group.chimes": MockGroup(["switch.bell_1", "switch.bell_2"])},
        viable_transport_types=[ChimeTransport],
    )
    await ctx.test_initialize()
    await ctx.transport(TRANSPORT_CHIME).deliver(Envelope(ctx.delivery("chimes"), Notification(ctx)))
    assert ctx.hass.services.async_call.call_count == 2  # type: ignore
    ctx.hass.services.async_call.assert_has_calls(  # type: ignore
        [
            service_call("switch", "turn_on", target={"entity_id": "switch.bell_1"}),
            service_call("switch", "turn_on", target={"entity_id": "switch.bell_2"}),
        ],
        any_order=True,
    )


async def test_repeat_deliveries_leave_alias_data_unchanged() -> None:
    aliases = {
        "doorbell": {
            "media_player": {"target": "media_player.hall", "data": {"media": {"media_content_type": "music"}}},
            "script": {"target": "script.bell", "data": {"visitor_name": "Guest"}},
        }
    }
    ctx = TestingContext(
        deliveries={
            "chimes": {
                CONF_TRANSPORT: TRANSPORT_CHIME,
                CONF_DATA: {"chime_tune": "doorbell"},
                CONF_OPTIONS: {"chime_aliases": aliases},
            }
        },
        viable_transport_types=[ChimeTransport],
    )
    await ctx.test_initialize()
    uut = ctx.transport(TRANSPORT_CHIME)
    delivery = ctx.delivery("chimes")

    await uut.deliver(Envelope(delivery, Notification(ctx, message="first"), data={"announce": True}))
    ctx.hass.services.async_call.reset_mock()  # type: ignore
    await uut.deliver(Envelope(delivery, Notification(ctx, message="second")))

    resolved = delivery.transport_data["chime_aliases"]["doorbell"]
    assert resolved["media_player"]["data"] == {"media": {"media_content_type": "music"}}
    assert resolved["script"]["data"] == {"visitor_name": "Guest"}
    ctx.hass.services.async_call.assert_has_calls(  # type: ignore
        [
            service_call(
                "media_player",
                "play_media",
                target={"entity_id": "media_player.hall"},
                service_data={"media": {"media_content_type": "music", "media_content_id": "doorbell"}},
            ),
        ],
        any_order=True,
    )


async def test_deliver_excludes_speaker_group_devices() -> None:
    ctx = TestingContext(
        deliveries={"chimes": {CONF_TRANSPORT: TRANSPORT_CHIME}},
        devices=[
            ("alexa_devices", "ffff0000eeee1111dddd2222cccc3333", False),
            ("alexa_devices", "aaaa0000bbbb1111cccc2222dddd3333", False),
        ],
        viable_transport_types=[ChimeTransport],
    )
    ctx.devices["ffff0000eeee1111dddd2222cccc3333"].model = "Speaker Group"
    ctx.devices["aaaa0000bbbb1111cccc2222dddd3333"].model = "Echo Dot"
    await ctx.test_initialize()

    await ctx.transport(TRANSPORT_CHIME).deliver(
        Envelope(
            ctx.delivery("chimes"),
            Notification(ctx),
            target=Target(["ffff0000eeee1111dddd2222cccc3333", "aaaa0000bbbb1111cccc2222dddd3333"]),
            data={"chime_tune": "bell_02"},
        )
    )
    ctx.hass.services.async_call.assert_called_once()  # type: ignore
    assert (
        ctx.hass.services.async_call.call_args.kwargs["service_data"]["device_id"] == "aaaa0000bbbb1111cccc2222dddd3333"
    )  # type: ignore


async def test_deliver_skips_unavailable_alexa_device() -> None:
    """Issue #377: an Echo switched off at the plug still takes send_sound, but plays nothing, so it's
    skipped while all its entities are unavailable"""
    from unittest.mock import Mock

    from homeassistant.helpers.entity_registry import RegistryEntry

    ctx = TestingContext(
        deliveries={"chimes": {CONF_TRANSPORT: TRANSPORT_CHIME}},
        devices=[
            ("alexa_devices", "ffff0000eeee1111dddd2222cccc3333", False),
            ("alexa_devices", "aaaa0000bbbb1111cccc2222dddd3333", False),
        ],
        viable_transport_types=[ChimeTransport],
    )
    await ctx.test_initialize()
    for entity_id, device_id, state in (
        ("switch.kitchen_dnd", "ffff0000eeee1111dddd2222cccc3333", "unavailable"),
        ("notify.kitchen_announce", "ffff0000eeee1111dddd2222cccc3333", "unavailable"),
        ("switch.bedroom_dnd", "aaaa0000bbbb1111cccc2222dddd3333", "off"),
    ):
        ctx.entity_registry.entities[entity_id] = Mock(spec=RegistryEntry, entity_id=entity_id, device_id=device_id)
        ctx.hass.states.async_set(entity_id, state)

    await ctx.transport(TRANSPORT_CHIME).deliver(
        Envelope(
            ctx.delivery("chimes"),
            Notification(ctx),
            target=Target(["ffff0000eeee1111dddd2222cccc3333", "aaaa0000bbbb1111cccc2222dddd3333"]),
            data={"chime_tune": "bell_02"},
        )
    )
    ctx.hass.services.async_call.assert_called_once()  # type: ignore
    assert (
        ctx.hass.services.async_call.call_args.kwargs["service_data"]["device_id"] == "aaaa0000bbbb1111cccc2222dddd3333"
    )  # type: ignore


def test_build_aliases_generic_exception() -> None:
    from unittest.mock import patch

    from custom_components.supernotify.transports.chime import build_aliases

    with patch(
        "custom_components.supernotify.transports.chime.CHIME_ALIASES_SCHEMA", side_effect=Exception("unexpected")
    ):
        result = build_aliases({"alias": {"media_player": "tune"}})
    assert result == {}


SCHEMA_CASES: dict[str, SchemaCase] = {
    "switch": SchemaCase(ChimeTransport, ["switch.bell_1"], {"switch.turn_on"}),
    "siren": SchemaCase(
        ChimeTransport,
        ["siren.lobby"],
        {"siren.turn_on"},
        maximal_data={"chime_tune": "alarm", "chime_duration": 10, "chime_volume": 0.8},
    ),
    "script": SchemaCase(
        ChimeTransport,
        ["script.doorbell"],
        {"script.turn_on"},
        maximal_data={"chime_tune": "ding", "chime_duration": 10, "chime_volume": 0.8},
    ),
    "script_debug": SchemaCase(
        ChimeTransport,
        ["script.doorbell"],
        {"script.turn_on"},
        delivery={CONF_DEBUG: True},
        maximal_data={"chime_tune": "ding", "chime_duration": 10, "chime_volume": 0.8},
    ),
    "media_player": SchemaCase(
        ChimeTransport,
        ["media_player.living_room"],
        {"media_player.play_media"},
        data={"chime_tune": "https://my.home/sounds/bell.mp3"},
        maximal_data={"announce": True},
    ),
    "alexa_devices": SchemaCase(
        ChimeTransport,
        ["ffff0000eeee1111dddd2222cccc3333"],
        {"alexa_devices.send_sound"},
        data={"chime_tune": "bell_02"},
        context={"devices": [("alexa_devices", "ffff0000eeee1111dddd2222cccc3333", False)]},
    ),
    "rest_command": SchemaCase(
        ChimeTransport, ["rest_command.doorbell"], {"rest_command.doorbell"}, data={"chime_tune": "ding"}
    ),
}


@sizes
@pytest.mark.parametrize("case", SCHEMA_CASES.values(), ids=SCHEMA_CASES.keys())
async def test_schema_usage(hass: HomeAssistant, case: SchemaCase, maximal: bool) -> None:
    await assert_schema_usage(hass, case, maximal)
