from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.const import CONF_ACTION, CONF_OPTIONS, CONF_TARGET

from custom_components.supernotify.const import (
    ATTR_SPOKEN_MESSAGE,
    CONF_DATA,
    CONF_DELIVERY,
    CONF_INCLUSION,
    CONF_TRANSPORT,
    INCLUSION_DEFAULT,
    TRANSPORT_TTS,
)
from custom_components.supernotify.delivery import Delivery
from custom_components.supernotify.model import Target
from custom_components.supernotify.notification import Notification
from custom_components.supernotify.schema import EnvelopeOutcome
from custom_components.supernotify.transports.tts import TTSTransport
from tests.components.supernotify.hass_setup_lib import TestingContext, assert_clean_notification, register_mobile_app
from tests.components.supernotify.transports.schema_usage import SchemaCase, assert_schema_usage, sizes

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from custom_components.supernotify.common import CallRecord


async def test_transport_tts() -> None:
    ctx = TestingContext(
        deliveries={
            "all_speakers": {
                CONF_TRANSPORT: TRANSPORT_TTS,
                CONF_DATA: {"options": {"preferred_format": "wav"}},
                CONF_TARGET: ["media_player.kitchen_speakers"],
            }
        },
        services={"tts": ["speak"]},
    )
    await ctx.test_initialize()
    n = Notification(ctx, "testing 123", action_data={CONF_DELIVERY: "all_speakers", CONF_DATA: {"cache": False}})
    await n.initialize()
    await n.deliver()

    ctx.hass.services.async_call.assert_called_with(  # type: ignore
        "tts",
        "speak",
        service_data={
            "message": "testing 123",
            "cache": False,
            "options": {"preferred_format": "wav"},
            "media_player_entity_id": "media_player.kitchen_speakers",
        },
        blocking=False,
        context=None,
        target={"entity_id": "tts.home_assistant_cloud"},
        return_response=False,
    )


async def test_transport_spoken_msg_override() -> None:
    ctx = TestingContext(
        deliveries={
            "all_speakers": {
                CONF_TRANSPORT: TRANSPORT_TTS,
                CONF_TARGET: ["media_player.kitchen_speakers"],
            }
        },
        services={"tts": ["speak"]},
    )
    await ctx.test_initialize()
    n = Notification(ctx, "testing 123", action_data={CONF_DELIVERY: "all_speakers", ATTR_SPOKEN_MESSAGE: "yoo hoo"})
    await n.initialize()
    await n.deliver()

    ctx.hass.services.async_call.assert_called_with(  # type: ignore
        "tts",
        "speak",
        service_data={"message": "yoo hoo", "media_player_entity_id": "media_player.kitchen_speakers"},
        blocking=False,
        context=None,
        target={"entity_id": "tts.home_assistant_cloud"},
        return_response=False,
    )


def test_tts_transport_selects_targets() -> None:
    """Test on_notify_alexa."""
    context = TestingContext(deliveries={"announce": {CONF_TRANSPORT: TRANSPORT_TTS}})
    uut = Delivery("unit_testing", {}, TTSTransport(context, {}))

    assert uut.select_targets(Target(["switch.alexa_1", "media_player.hall_1"])).entity_ids == ["media_player.hall_1"]


async def test_override_to_legacy_action() -> None:
    ctx = TestingContext(
        deliveries={
            "all_speakers": {CONF_TRANSPORT: TRANSPORT_TTS, CONF_ACTION: "tts.say", CONF_INCLUSION: [INCLUSION_DEFAULT]}
        },
        services={"tts": ["speak"]},
    )
    await ctx.test_initialize()
    n = Notification(ctx, "testing 123", target="media_player.kitchen_speakers")
    await n.initialize()
    await n.deliver()

    # legacy `_say` actions take the media players as their target, with no tts entity
    ctx.hass.services.async_call.assert_called_with(  # type: ignore
        "tts",
        "say",
        service_data={"message": "testing 123"},
        blocking=False,
        context=None,
        target={"entity_id": ["media_player.kitchen_speakers"]},
        return_response=False,
    )


async def test_alt_tts_provider() -> None:
    ctx = TestingContext(
        deliveries={
            "all_speakers": {
                CONF_TRANSPORT: TRANSPORT_TTS,
                CONF_OPTIONS: {"tts_entity_id": "tts.google_ai_tts"},
                CONF_INCLUSION: [INCLUSION_DEFAULT],
            }
        },
        services={"tts": ["speak"]},
    )
    await ctx.test_initialize()
    n = Notification(ctx, "testing 123", target="media_player.kitchen_speakers")
    await n.initialize()
    await n.deliver()

    ctx.hass.services.async_call.assert_called_with(  # type: ignore
        "tts",
        "speak",
        service_data={
            "message": "testing 123",
            "media_player_entity_id": "media_player.kitchen_speakers",
        },
        blocking=False,
        context=None,
        target={"entity_id": "tts.google_ai_tts"},
        return_response=False,
    )


async def test_manual_android_tts_provider(hass: HomeAssistant) -> None:
    ctx = TestingContext(
        homeassistant=hass,
        deliveries={"phone_tts": {CONF_TRANSPORT: TRANSPORT_TTS}},
        viable_transport_types=[TTSTransport],
    )
    register_mobile_app(ctx.hass_api, device_name="jeans_phone", manufacturer="Apple")
    register_mobile_app(ctx.hass_api, device_name="bobs_phone", manufacturer="Xiaomi")
    await ctx.test_initialize()
    n = Notification(
        ctx,
        "testing 123",
        target=["mobile_app_bobs_phone", "mobile_app_jeans_phone"],
        action_data={"delivery": "phone_tts"},
    )
    await n.initialize()
    await n.deliver()

    assert_clean_notification(n, expected_deliveries={"phone_tts": 1})
    assert len(n.deliveries["phone_tts"][EnvelopeOutcome.SUCCESS][0].calls) == 1  # type: ignore
    # type: ignore
    call: CallRecord = n.deliveries["phone_tts"][EnvelopeOutcome.SUCCESS][0].calls[0]  # type: ignore
    assert call.domain == "notify"
    assert call.action == "mobile_app_bobs_phone"
    assert call.action_data == {"message": "TTS", "data": {"tts_text": "testing 123"}}


async def test_multiple_media_player_targets() -> None:
    ctx = TestingContext(
        deliveries={"all_speakers": {CONF_TRANSPORT: TRANSPORT_TTS, CONF_INCLUSION: [INCLUSION_DEFAULT]}},
        services={"tts": ["speak"]},
    )
    await ctx.test_initialize()
    n = Notification(ctx, "testing 123", target=["media_player.kitchen_speakers", "media_player.living_room"])
    await n.initialize()
    await n.deliver()

    ctx.hass.services.async_call.assert_called_with(  # type: ignore
        "tts",
        "speak",
        service_data={
            "message": "testing 123",
            "media_player_entity_id": ["media_player.kitchen_speakers", "media_player.living_room"],
        },
        blocking=False,
        context=None,
        target={"entity_id": "tts.home_assistant_cloud"},
        return_response=False,
    )


async def test_tts_with_language_option() -> None:
    ctx = TestingContext(
        deliveries={
            "all_speakers": {
                CONF_TRANSPORT: TRANSPORT_TTS,
                CONF_DATA: {"language": "fr-FR"},
                CONF_INCLUSION: [INCLUSION_DEFAULT],
            }
        },
        services={"tts": ["speak"]},
    )
    await ctx.test_initialize()
    n = Notification(ctx, "testing 123", target="media_player.kitchen_speakers")
    await n.initialize()
    await n.deliver()

    ctx.hass.services.async_call.assert_called_with(  # type: ignore
        "tts",
        "speak",
        service_data={
            "message": "testing 123",
            "language": "fr-FR",
            "media_player_entity_id": "media_player.kitchen_speakers",
        },
        blocking=False,
        context=None,
        target={"entity_id": "tts.home_assistant_cloud"},
        return_response=False,
    )


async def test_mobile_tts_with_media_stream(hass: HomeAssistant) -> None:
    ctx = TestingContext(
        homeassistant=hass,
        deliveries={"phone_tts": {CONF_TRANSPORT: TRANSPORT_TTS}},
        viable_transport_types=[TTSTransport],
    )
    register_mobile_app(ctx.hass_api, device_name="bobs_phone", manufacturer="Xiaomi")
    await ctx.test_initialize()
    n = Notification(
        ctx,
        "testing 123",
        target=["mobile_app_bobs_phone"],
        action_data={"delivery": "phone_tts", "data": {"media_stream": "alarm_stream"}},
    )
    await n.initialize()
    await n.deliver()

    assert_clean_notification(n, expected_deliveries={"phone_tts": 1})
    call: CallRecord = n.deliveries["phone_tts"][EnvelopeOutcome.SUCCESS][0].calls[0]  # type: ignore
    # the Companion App reads media_stream from inside `data`, and notify rejects it at the top level
    assert call.action_data == {"message": "TTS", "data": {"tts_text": "testing 123", "media_stream": "alarm_stream"}}


async def test_auto_android_tts_provider(hass: HomeAssistant) -> None:
    ctx = TestingContext(
        homeassistant=hass,
        deliveries={
            "phone_tts": {
                CONF_TRANSPORT: TRANSPORT_TTS,
                CONF_OPTIONS: {"device_discovery": True},
                CONF_INCLUSION: [INCLUSION_DEFAULT],
            }
        },
        viable_transport_types=[TTSTransport],
    )
    register_mobile_app(ctx.hass_api, device_name="jeans_phone", manufacturer="Apple")
    register_mobile_app(ctx.hass_api, device_name="bobs_phone", manufacturer="Xiaomi")
    await ctx.test_initialize()
    n = Notification(ctx, "testing 123")
    await n.initialize()
    await n.deliver()

    assert_clean_notification(n, expected_deliveries={"phone_tts": 1})
    assert len(n.deliveries["phone_tts"][EnvelopeOutcome.SUCCESS][0].calls) == 1  # type: ignore
    # type: ignore
    call: CallRecord = n.deliveries["phone_tts"][EnvelopeOutcome.SUCCESS][0].calls[0]  # type: ignore
    assert call.domain == "notify"
    assert call.action == "mobile_app_bobs_phone"
    assert call.action_data == {"message": "TTS", "data": {"tts_text": "testing 123"}}


async def test_tts_entity_defaults_to_first_found_without_nabu_casa() -> None:
    ctx = TestingContext(
        deliveries={"all_speakers": {CONF_TRANSPORT: TRANSPORT_TTS, CONF_INCLUSION: [INCLUSION_DEFAULT]}},
        services={"tts": ["speak"]},
    )
    ctx.hass.states.async_entity_ids = lambda domain=None: {  # type: ignore[method-assign,assignment]  # ty: ignore[missing-slot]
        "media_player": ["media_player.kitchen_speakers"],
        "tts": ["tts.piper", "tts.google_translate_en_com"],
    }.get(domain, [])
    await ctx.test_initialize()
    n = Notification(ctx, "testing 123", target="media_player.kitchen_speakers")
    await n.initialize()
    await n.deliver()

    assert ctx.hass.services.async_call.call_args.kwargs["target"] == {"entity_id": "tts.piper"}  # type: ignore


async def test_tts_skipped_with_no_tts_entity() -> None:
    ctx = TestingContext(
        deliveries={"all_speakers": {CONF_TRANSPORT: TRANSPORT_TTS, CONF_INCLUSION: [INCLUSION_DEFAULT]}},
        services={"tts": ["speak"]},
    )
    ctx.hass.states.async_entity_ids = lambda domain=None: {  # type: ignore[method-assign,assignment]  # ty: ignore[missing-slot]
        "media_player": ["media_player.kitchen_speakers"],
    }.get(domain, [])
    await ctx.test_initialize()
    n = Notification(ctx, "testing 123", target="media_player.kitchen_speakers")
    await n.initialize()
    await n.deliver()

    ctx.hass.services.async_call.assert_not_called()  # type: ignore


@sizes
async def test_schema_usage(hass: HomeAssistant, maximal: bool) -> None:
    case = SchemaCase(
        TTSTransport,
        ["media_player.kitchen_speakers"],
        {"tts.speak"},
        maximal_data={"language": "en-GB", "cache": False, "options": {"preferred_format": "wav"}},
    )
    await assert_schema_usage(hass, case, maximal)
