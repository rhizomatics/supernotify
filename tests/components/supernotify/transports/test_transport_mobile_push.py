from __future__ import annotations

import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, LiteralString, cast
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.components.notify.const import DOMAIN as NOTIFY_DOMAIN
from homeassistant.core import State
from homeassistant.setup import async_setup_component

from custom_components.supernotify import DOMAIN
from custom_components.supernotify.const import (
    ATTR_PRIORITY,
    CONF_MOBILE_APP_ID,
    CONF_MOBILE_DEVICES,
    CONF_PERSON,
    CONF_PRIORITY,
    CONF_TRANSPORT,
    PRIORITY_CRITICAL,
    PRIORITY_HIGH,
    PRIORITY_LOW,
    PRIORITY_MEDIUM,
    PRIORITY_MINIMUM,
    PRIORITY_VALUES,
    TRANSPORT_MOBILE_PUSH,
)
from custom_components.supernotify.delivery import Delivery
from custom_components.supernotify.device import TrackedDeviceDetails
from custom_components.supernotify.envelope import Envelope
from custom_components.supernotify.hass_api import HomeAssistantAPI
from custom_components.supernotify.model import QualifiedTargetType, RecipientType, Target
from custom_components.supernotify.notification import Notification
from custom_components.supernotify.schema import DeliveryOutcome, EnvelopeOutcome
from custom_components.supernotify.snoozer import Snooze
from custom_components.supernotify.transports.mobile_push import MobilePushTransport
from tests.components.supernotify.doubles_lib import service_call
from tests.components.supernotify.hass_setup_lib import TestingContext, register_mobile_app
from tests.components.supernotify.transports.schema_usage import SchemaCase, assert_schema_usage, sizes

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.typing import ConfigType
    from pytest_httpserver import HTTPServer

    from custom_components.supernotify.common import CallRecord
    from custom_components.supernotify.context import Context


async def test_on_notify_mobile_push_with_media(
    uninitialized_unmocked_config: Context, mock_hass: HomeAssistant
) -> None:
    """Test on_notify_mobile_push."""
    ctx = TestingContext(deliveries={"media_test": {CONF_TRANSPORT: TRANSPORT_MOBILE_PUSH}})

    await ctx.test_initialize()
    uut = ctx.transport(TRANSPORT_MOBILE_PUSH)

    with patch("custom_components.supernotify.media_grab.snap_camera", return_value=None):
        await uut.deliver(
            Envelope(
                Delivery("media_test", ctx.delivery_config("media_test"), uut),
                Notification(
                    ctx,
                    message="hello there",
                    action_data={
                        "media": {
                            "camera_entity_id": "camera.porch",
                            "camera_ptz_preset": "front-door",
                            "clip_url": "http://my.home/clip.mp4",
                        },
                        "actions": [{"action": "URI", "title": "My Camera App", "url": "http://my.home/app1"}],
                    },
                ),
                target=Target({"mobile_app_id": ["mobile_app_new_iphone"]}),
            ),
        )
    ctx.hass.services.async_call.assert_called_with(  # type:ignore
        "notify",
        "mobile_app_new_iphone",
        service_data={
            "message": "hello there",
            "data": {
                "actions": [
                    {"action": "URI", "title": "My Camera App", "url": "http://my.home/app1"},
                    {
                        "action": "SUPERNOTIFY_SNOOZE_EVERYONE_CAMERA_camera.porch",
                        "title": "Snooze notifications from camera.porch",
                        "behavior": "textInput",
                        "textInputButtonTitle": "Minutes to snooze",
                        "textInputPlaceholder": "60",
                    },
                ],
                "push": {"interruption-level": "active"},
                "group": "camera.porch",
                "entity_id": "camera.porch",
                "video": "http://my.home/clip.mp4",
                # tapping opens the camera, not the app's default dashboard - both, as the platform isn't known
                "url": "/?more-info-entity-id=camera.porch",
                "clickAction": "/?more-info-entity-id=camera.porch",
            },
        },
        blocking=False,
        context=None,
        target=None,
        return_response=False,
    )


async def test_on_notify_mobile_push_with_invalid_actions_dict(caplog: pytest.LogCaptureFixture) -> None:
    """A dict passed for data.actions (instead of a list) must not crash delivery."""
    ctx = TestingContext(deliveries={"media_test": {CONF_TRANSPORT: TRANSPORT_MOBILE_PUSH}})
    await ctx.test_initialize()
    uut = ctx.transport(TRANSPORT_MOBILE_PUSH)

    await uut.deliver(
        Envelope(
            Delivery("media_test", ctx.delivery_config("media_test"), uut),
            Notification(ctx, message="hello there"),
            target=Target({"mobile_app_id": ["mobile_app_new_iphone"]}),
            data={"actions": {"action_category": "vehicle"}},
        ),
    )
    ctx.hass.services.async_call.assert_called_with(  # type:ignore
        "notify",
        "mobile_app_new_iphone",
        service_data={
            "message": "hello there",
            "data": {"push": {"interruption-level": "active"}},
        },
        blocking=False,
        context=None,
        target=None,
        return_response=False,
    )
    assert "data.actions must be a list" in caplog.text


async def test_on_notify_mobile_push_no_targets() -> None:
    ctx = TestingContext(deliveries={"media_test": {CONF_TRANSPORT: TRANSPORT_MOBILE_PUSH}})
    await ctx.test_initialize()
    uut = ctx.transport(TRANSPORT_MOBILE_PUSH)

    result = await uut.deliver(
        Envelope(
            Delivery("media_test", ctx.delivery_config("media_test"), uut),
            Notification(ctx, message="hello there"),
            target=Target({}),
        )
    )
    assert result is False


async def test_on_notify_mobile_push_with_explicit_target() -> None:
    """Test on_notify_mobile_push."""
    ctx = TestingContext(deliveries={"media_test": {CONF_TRANSPORT: TRANSPORT_MOBILE_PUSH}})
    await ctx.test_initialize()
    uut = ctx.transport(TRANSPORT_MOBILE_PUSH)

    await uut.deliver(
        Envelope(
            Delivery("media_test", ctx.delivery_config("media_test"), uut),
            Notification(ctx, message="hello there", title="testing"),
            target=Target({"mobile_app_id": ["mobile_app_new_iphone"]}),
        )
    )
    ctx.hass.services.async_call.assert_called_with(  # type:ignore
        "notify",
        "mobile_app_new_iphone",
        service_data={
            "title": "testing",
            "message": "hello there",
            "data": {"push": {"interruption-level": "active"}},
        },
        blocking=False,
        context=None,
        target=None,
        return_response=False,
    )


async def test_on_notify_mobile_push_with_person_derived_targets() -> None:
    """Test on_notify_mobile_push."""
    ctx = TestingContext(
        recipients=[
            {"person": "person.test_user", "mobile_devices": [{"mobile_app_id": "mobile_app_test_user_iphone"}]}
        ]
    )
    await ctx.test_initialize()
    uut = ctx.transport(TRANSPORT_MOBILE_PUSH)
    delivery = Delivery("dummy", {}, uut)

    n = Notification(ctx, message="hello there", title="testing")
    await n.initialize()

    recipients: list[Target] = n.generate_targets(delivery)
    assert len(recipients) == 1
    assert len(recipients[0].mobile_app_ids) == 1
    assert recipients[0].mobile_app_ids[0] == "mobile_app_test_user_iphone"


async def test_on_notify_mobile_push_with_critical_priority() -> None:
    """Test on_notify_mobile_push."""
    ctx = TestingContext(
        recipients=[
            {"person": "person.test_user", "mobile_devices": [{"mobile_app_id": "mobile_app_test_user_iphone"}]}
        ],
        deliveries={"default": {CONF_TRANSPORT: TRANSPORT_MOBILE_PUSH}},
    )
    await ctx.test_initialize()
    uut = ctx.transport(TRANSPORT_MOBILE_PUSH)

    with patch("custom_components.supernotify.media_grab.snap_camera", return_value=None):
        await uut.deliver(
            Envelope(
                Delivery("default", ctx.delivery_config("default"), uut),
                Notification(
                    ctx, message="hello there", title="testing", action_data={CONF_PRIORITY: PRIORITY_CRITICAL}
                ),
                target=Target({"mobile_app_id": ["mobile_app_test_user_iphone"]}),
            )
        )
    ctx.hass.services.async_call.assert_called_with(  # type:ignore
        "notify",
        "mobile_app_test_user_iphone",
        service_data={
            "message": "hello there",
            "title": "testing",
            "data": {
                "push": {"interruption-level": "critical", "sound": {"name": "default", "critical": 1, "volume": 1.0}},
                "ttl": 0,
                "priority": "high",
                "channel": "alarm_stream",
            },
        },
        blocking=False,
        context=None,
        target=None,
        return_response=False,
    )


@pytest.mark.parametrize("priority", list(PRIORITY_VALUES.keys()))
async def test_priority_interpretation(
    mock_hass: HomeAssistant, unmocked_config: Context, priority: LiteralString
) -> None:
    priority_map = {
        PRIORITY_CRITICAL: "critical",
        PRIORITY_HIGH: "time-sensitive",
        PRIORITY_LOW: "passive",
        PRIORITY_MEDIUM: "active",
        PRIORITY_MINIMUM: "passive",
    }
    context = unmocked_config
    delivery_config = {"default": {CONF_TRANSPORT: TRANSPORT_MOBILE_PUSH}}
    uut = MobilePushTransport(context)
    context.hass_api.devices.mobile_app_by_id.return_value = TrackedDeviceDetails(
        "id001", manufacturer="Apple", model="iPhone Fold 23"
    )  # type: ignore[attr-defined]
    context.configure_for_tests([uut])
    await context.initialize()
    e: Envelope = Envelope(
        Delivery("default", delivery_config["default"], uut),
        Notification(context, message="hello there", title="testing", action_data={ATTR_PRIORITY: priority}),
        target=Target({"mobile_app_id": ["mobile_app_test_user_iphone"]}),
    )
    await uut.deliver(e)
    assert e.calls
    call: CallRecord = e.calls[0]
    assert call.action_data is not None
    assert "data" in call.action_data
    assert call.action_data["data"]["push"]["interruption-level"] == priority_map.get(priority, "active")


INTEGRATION_CONFIG: ConfigType = {
    "delivery": {
        "push": {CONF_TRANSPORT: TRANSPORT_MOBILE_PUSH},
    },
    "recipients": [{"person": "person.house_owner", "mobile_devices": {"mobile_app_id": "mobile_app_new_iphone"}}],
}


async def test_message_override(hass: HomeAssistant) -> None:

    local_config = dict(INTEGRATION_CONFIG)
    local_config["delivery"]["push"]["message"] = "FIXED_MESSAGE"
    register_mobile_app(HomeAssistantAPI(hass), person="person.bob_mctest", device_name="New iPhone")
    await async_setup_component(hass, "mobile_app", {"mobile_app": {}})
    assert await async_setup_component(hass, DOMAIN, {DOMAIN: local_config})
    await hass.async_block_till_done()

    await hass.services.async_call(
        NOTIFY_DOMAIN,
        DOMAIN,
        {
            "title": "my title",
            "message": "this will be overridden",
            "data": {"priority": "low", "clickAction": "android_something"},
        },
        blocking=True,
    )
    await hass.async_block_till_done()
    notification: dict[str, Any] = cast(
        "dict[str, Any]",
        await hass.services.async_call(
            "supernotify", "enquire_last_notification", None, blocking=True, return_response=True
        ),
    )
    assert notification is not None
    assert EnvelopeOutcome.SUCCESS in notification["deliveries"]["push"]
    assert notification["deliveries"]["push"][EnvelopeOutcome.SUCCESS][0]["message"] == "FIXED_MESSAGE"


async def test_top_level_data_used(hass: HomeAssistant) -> None:
    register_mobile_app(HomeAssistantAPI(hass), person="person.house_owner", device_name="New iPhone")
    await async_setup_component(hass, "mobile_app", {"mobile_app": {}})
    assert await async_setup_component(hass, DOMAIN, {DOMAIN: INTEGRATION_CONFIG})
    await hass.async_block_till_done()

    await hass.services.async_call(
        NOTIFY_DOMAIN,
        DOMAIN,
        {
            "title": "my title",
            "message": "integration ttldu",
            "data": {"priority": "low", "clickAction": "android_something", "transparency": 50},
        },
        blocking=True,
    )
    await hass.async_block_till_done()
    notification: dict[str, Any] = cast(
        "dict[str, Any]",
        await hass.services.async_call(
            "supernotify", "enquire_last_notification", None, blocking=True, return_response=True
        ),
    )
    assert notification is not None
    assert EnvelopeOutcome.SUCCESS in notification["deliveries"]["push"]
    assert notification["deliveries"]["push"][EnvelopeOutcome.SUCCESS][0]["data"]["clickAction"] == "android_something"


async def test_action_title(hass: HomeAssistant, unmocked_config: Context, local_server: HTTPServer) -> None:
    ctx = TestingContext(homeassistant=hass, viable_transport_types=[MobilePushTransport])
    await ctx.test_initialize()
    uut: MobilePushTransport = cast("MobilePushTransport", ctx.transport(TRANSPORT_MOBILE_PUSH, force=True))

    action_url = local_server.url_for("/action_goes_here")
    local_server.expect_oneshot_request("/action_goes_here").respond_with_data(
        "<html><title>my old action page</title><html>", content_type="text/html"
    )

    assert await uut.action_title(action_url) == "my old action page"
    # cached response
    assert await uut.action_title(action_url) == "my old action page"

    assert await uut.action_title("http://127.0.0.1/no/such/page") is None


async def test_on_notify_mobile_push_with_broken_mobile_targets() -> None:
    """Test on_notify_mobile_push."""
    ctx = TestingContext(
        recipients=[
            {
                CONF_PERSON: "person.bidey_in",
                CONF_MOBILE_DEVICES: [
                    {CONF_MOBILE_APP_ID: "mobile_app_iphone"},
                    {CONF_MOBILE_APP_ID: "mobile_app_nophone"},
                ],
            },
        ]
    )
    await ctx.test_initialize()
    uut = ctx.transport(TRANSPORT_MOBILE_PUSH)
    delivery = Delivery("", {}, uut)
    e = Envelope(
        delivery,
        Notification(ctx, message="hello there", title="testing"),
        target=Target({"mobile_app_id": ["mobile_app_nophone"]}),
    )
    assert ctx.hass is not None
    assert ctx.hass.services is not None
    ctx.hass.services.async_call.side_effect = Exception(  # type: ignore
        "Boom!"
    )
    await uut.deliver(e)
    expected_snooze = Snooze(QualifiedTargetType.MOBILE, RecipientType.USER, "mobile_app_nophone", "person.bidey_in")
    assert ctx.snoozer.snoozes == {"MOBILE_mobile_app_nophone_person.bidey_in": expected_snooze}
    assert ctx.snoozer.current_snoozes(PRIORITY_MEDIUM, delivery) == [expected_snooze]


async def test_action_title_retry_skip() -> None:
    ctx = TestingContext(transport_types=[MobilePushTransport])
    await ctx.test_initialize()
    uut: MobilePushTransport = cast("MobilePushTransport", ctx.transport(TRANSPORT_MOBILE_PUSH))

    cached_url = "http://example.com/cached"
    uut.action_titles[cached_url] = "Cached Title"
    assert await uut.action_title(cached_url) == "Cached Title"

    bad_url = "http://127.0.0.1:1/no/such/page"
    uut.action_title_failures[bad_url] = time.time()
    with patch("custom_components.supernotify.transports.mobile_push._LOGGER"):
        assert await uut.action_title(bad_url) is None


async def test_unexpected_priority() -> None:
    ctx = TestingContext(deliveries={"media_test": {CONF_TRANSPORT: TRANSPORT_MOBILE_PUSH}})
    await ctx.test_initialize()
    uut = cast("MobilePushTransport", ctx.transport(TRANSPORT_MOBILE_PUSH))

    e = Envelope(
        Delivery("media_test", ctx.delivery_config("media_test"), uut),
        Notification(ctx, message="hello there", action_data={ATTR_PRIORITY: "unknown_priority"}),
        target=Target({"mobile_app_id": ["mobile_app_test_user_iphone"]}),
    )
    await uut.deliver(e)
    assert e.calls
    assert e.calls[0]
    assert e.calls[0].action_data
    assert e.calls[0].action_data["data"]["push"]["interruption-level"] == "active"


async def test_deliver_with_action_url_title() -> None:
    ctx = TestingContext(deliveries={"media_test": {CONF_TRANSPORT: TRANSPORT_MOBILE_PUSH}})
    await ctx.test_initialize()
    uut = cast("MobilePushTransport", ctx.transport(TRANSPORT_MOBILE_PUSH))

    e = Envelope(
        Delivery("media_test", ctx.delivery_config("media_test"), uut),
        Notification(
            ctx,
            message="hello there",
            action_data={
                "actions": [
                    {
                        "action": "URI",
                        "title": "My Page",
                        "action_url": "http://my.home/page",
                        "action_url_title": "My Title",
                    }
                ]
            },
        ),
        target=Target({"mobile_app_id": ["mobile_app_test_user_iphone"]}),
    )
    await uut.deliver(e)
    assert e.calls
    assert e.calls[0]
    assert e.calls[0].action_data
    action_sent = e.calls[0].action_data["data"]["actions"][0]

    assert action_sent["action_url_title"] == "My Title"


async def test_parallel_push() -> None:
    ctx = TestingContext(
        deliveries="""
  mobile_tts:
    transport: mobile_push
    message: "TTS"
    options:
        unique_targets: false
  mobile_push:
    transport: mobile_push
    options:
        unique_targets: false
        """,
        recipients=[
            {
                CONF_PERSON: "person.bidey_in",
                CONF_MOBILE_DEVICES: [{CONF_MOBILE_APP_ID: "mobile_app_iphone"}],
            }
        ],
        transport_types=[MobilePushTransport],
    )
    await ctx.test_initialize()
    uut = Notification(
        ctx,
        message="hello there",
        title="testing",
        action_data={"delivery": {"mobile_tts": {"data": {"tts_text": "SPEAK UP"}}}},
    )
    await uut.initialize()
    await uut.deliver()

    ctx.hass.services.async_call.assert_has_calls(  # type: ignore
        [
            service_call(
                "notify",
                "mobile_app_iphone",
                service_data={
                    "message": "hello there",
                    "title": "testing",
                    "data": {
                        "push": {"interruption-level": "active"},
                    },
                },
            ),
            service_call(
                "notify",
                "mobile_app_iphone",
                service_data={
                    "message": "TTS",
                    "title": "testing",
                    "data": {
                        "tts_text": "SPEAK UP",
                        "push": {"interruption-level": "active"},
                    },
                },
            ),
        ],
        any_order=True,
    )


async def test_mobile_push_discovery_applies_model_name_filter(hass: HomeAssistant) -> None:
    """Discovery with device_model_select '.*Pixel.*' notifies only Pixel phones, not iPhone or Galaxy."""
    hass_api = HomeAssistantAPI(hass)

    # Person 1 (Alice): Pixel 7 (expected) + iPhone 15 Pro (not expected)
    register_mobile_app(
        hass_api, person="person.alice", manufacturer="Google", model="Pixel 7", device_name="Alice Pixel"
    )
    register_mobile_app(
        hass_api, person="person.alice", manufacturer="Apple", model="iPhone 15 Pro", device_name="Alice iPhone"
    )

    # Person 2 (Bob): Pixel 8 Pro (expected) + Galaxy S24 (not expected)
    register_mobile_app(
        hass_api, person="person.bob", manufacturer="Google", model="Pixel 8 Pro", device_name="Bob Pixel"
    )
    register_mobile_app(
        hass_api, person="person.bob", manufacturer="Samsung", model="Galaxy S24", device_name="Bob Galaxy"
    )

    config = {
        "delivery": {
            "pixel_push": {
                CONF_TRANSPORT: TRANSPORT_MOBILE_PUSH,
                "options": {
                    "device_discovery": True,
                    "device_domain": ["mobile_app"],
                    "device_model_select": ".*Pixel.*",
                },
            }
        },
    }

    await async_setup_component(hass, "mobile_app", {"mobile_app": {}})
    assert await async_setup_component(hass, DOMAIN, {DOMAIN: config})
    await hass.async_block_till_done()

    await hass.services.async_call(NOTIFY_DOMAIN, DOMAIN, {"message": "pixel only"}, blocking=True)
    await hass.async_block_till_done()

    notification: dict[str, Any] = cast(
        "dict[str, Any]",
        await hass.services.async_call(
            "supernotify", "enquire_last_notification", None, blocking=True, return_response=True
        ),
    )

    assert notification is not None
    assert "pixel_push" in notification["deliveries"]
    assert EnvelopeOutcome.SUCCESS in notification["deliveries"]["pixel_push"]

    delivered_calls = [
        call
        for envelope in notification["deliveries"]["pixel_push"][EnvelopeOutcome.SUCCESS]
        for call in envelope.get("calls", [])
    ]
    notified = {call["action"] for call in delivered_calls}

    assert notified == {"mobile_app_alice_pixel", "mobile_app_bob_pixel"}


async def test_deliver_android_and_ios_extra_data_keys() -> None:
    """Exercise the Android-specific payload fields and the iOS subtitle field."""
    ctx = TestingContext(deliveries={"media_test": {CONF_TRANSPORT: TRANSPORT_MOBILE_PUSH}})
    await ctx.test_initialize()
    uut = cast("MobilePushTransport", ctx.transport(TRANSPORT_MOBILE_PUSH))

    e = Envelope(
        Delivery("media_test", ctx.delivery_config("media_test"), uut),
        Notification(ctx, message="hello there", title="testing"),
        target=Target({"mobile_app_id": ["mobile_app_test_user_iphone"]}),
        data={
            "mobile_push_channel_override": "alarm",
            "mobile_push_alarm_stream": True,
            "mobile_push_alarm_stream_max": True,
            "mobile_push_critical_ttl": 30,
            "mobile_push_critical_priority": "high",
            "mobile_push_tts_text": "speak this",
            "mobile_push_tts_locale": "en-US",
            "mobile_push_tts_engine": "com.google.android.tts",
            "mobile_push_command_screen_on": True,
            "mobile_push_command_dnd": "off",
            "mobile_push_command_ringer_mode": "silent",
            "mobile_push_subtitle": "a subtitle",
            "mobile_push_notification_tag": "my-tag",
        },
    )
    result = await uut.deliver(e)

    assert result is True
    assert e.calls
    assert e.calls[0].action_data is not None
    data = e.calls[0].action_data["data"]
    assert data["channel"] == "alarm"
    assert "alarm_stream" not in data  # the companion app takes it as a channel, and the override wins here
    assert "alarm_stream_max" not in data
    assert data["ttl"] == 30
    assert data["priority"] == "high"
    # commands and TTS are calls of their own, and an unknown device might be an iPhone, so none here
    assert not any(k.startswith(("tts_", "command_")) for k in data)
    assert len(e.calls) == 1
    assert data["subtitle"] == "a subtitle"
    assert data["tag"] == "my-tag"


async def test_deliver_clear_notification_without_tag_warns_and_ignores() -> None:
    ctx = TestingContext(deliveries={"media_test": {CONF_TRANSPORT: TRANSPORT_MOBILE_PUSH}})
    await ctx.test_initialize()
    uut = cast("MobilePushTransport", ctx.transport(TRANSPORT_MOBILE_PUSH))

    e = Envelope(
        Delivery("media_test", ctx.delivery_config("media_test"), uut),
        Notification(ctx, message="hello there"),
        target=Target({"mobile_app_id": ["mobile_app_test_user_iphone"]}),
        data={"mobile_push_clear_notification": True},
    )
    result = await uut.deliver(e)

    assert result is True
    assert e.calls
    assert e.calls[0].action_data is not None
    data = e.calls[0].action_data["data"]
    assert "tag" not in data
    assert e.calls[0].action_data["message"] == "hello there"


async def test_deliver_clear_notification_with_tag_overrides_message() -> None:
    ctx = TestingContext(deliveries={"media_test": {CONF_TRANSPORT: TRANSPORT_MOBILE_PUSH}})
    await ctx.test_initialize()
    uut = cast("MobilePushTransport", ctx.transport(TRANSPORT_MOBILE_PUSH))

    e = Envelope(
        Delivery("media_test", ctx.delivery_config("media_test"), uut),
        Notification(ctx, message="hello there"),
        target=Target({"mobile_app_id": ["mobile_app_test_user_iphone"]}),
        data={"mobile_push_notification_tag": "dismiss-me", "mobile_push_clear_notification": True},
    )
    result = await uut.deliver(e)

    assert result is True
    assert e.calls
    assert e.calls[0].action_data is not None
    assert e.calls[0].action_data["message"] == "clear_notification"


async def test_deliver_camera_image_grabbed_shares_url() -> None:
    """When grab_image() finds an image, it is shared and included as data.image."""
    ctx = TestingContext(deliveries={"media_test": {CONF_TRANSPORT: TRANSPORT_MOBILE_PUSH}})
    await ctx.test_initialize()
    uut = cast("MobilePushTransport", ctx.transport(TRANSPORT_MOBILE_PUSH))

    e = Envelope(
        Delivery("media_test", ctx.delivery_config("media_test"), uut),
        Notification(ctx, message="hello there", action_data={"media": {"camera_entity_id": "camera.porch"}}),
        target=Target({"mobile_app_id": ["mobile_app_test_user_iphone"]}),
    )
    with (
        patch.object(e, "grab_image", new_callable=AsyncMock, return_value=Path("/tmp/snap.jpg")),
        patch.object(
            ctx.media_storage, "share_path", new_callable=AsyncMock, return_value="http://my.home/media/snap.jpg"
        ),
    ):
        result = await uut.deliver(e)

    assert result is True
    assert e.calls
    assert e.calls[0].action_data is not None
    data = e.calls[0].action_data["data"]
    assert data["image"] == "http://my.home/media/snap.jpg"
    # an image to show, so the camera isn't also handed to the device
    assert "entity_id" not in data


@pytest.mark.parametrize(
    ("actions", "expected"),
    [
        ([], "/?more-info-entity-id=camera.porch"),
        ([{"level": "notification", "uri": "/lovelace/cameras"}], "/lovelace/cameras"),
    ],
)
async def test_tap_opens_camera_unless_notification_action(actions: list[dict[str, Any]], expected: str) -> None:
    """Tapping a camera notification opens the camera, unless a notification level action says otherwise"""
    ctx = TestingContext(deliveries={"media_test": {CONF_TRANSPORT: TRANSPORT_MOBILE_PUSH}})
    await ctx.test_initialize()
    uut = cast("MobilePushTransport", ctx.transport(TRANSPORT_MOBILE_PUSH))
    e = Envelope(
        Delivery("media_test", ctx.delivery_config("media_test"), uut),
        Notification(
            ctx, message="hello there", action_data={"media": {"camera_entity_id": "camera.porch"}, "actions": actions}
        ),
        target=Target({"mobile_app_id": ["mobile_app_test_user_iphone"]}),
    )
    with patch.object(e, "grab_image", new_callable=AsyncMock, return_value=None):
        await uut.deliver(e)

    data = e.calls[0].action_data["data"]  # type: ignore[index]
    assert data["url"] == expected


async def _deliver_with_failed_grab(available_camera: str | None) -> dict[str, Any]:
    ctx = TestingContext(deliveries={"media_test": {CONF_TRANSPORT: TRANSPORT_MOBILE_PUSH}})
    await ctx.test_initialize()
    uut = cast("MobilePushTransport", ctx.transport(TRANSPORT_MOBILE_PUSH))
    e = Envelope(
        Delivery("media_test", ctx.delivery_config("media_test"), uut),
        Notification(ctx, message="hello there", action_data={"media": {"camera_entity_id": "camera.front"}}),
        target=Target({"mobile_app_id": ["mobile_app_test_user_iphone"]}),
    )
    with (
        patch.object(e, "grab_image", new_callable=AsyncMock, return_value=None),
        patch(
            "custom_components.supernotify.transports.mobile_push.select_avail_camera", return_value=available_camera
        ),
    ):
        assert await uut.deliver(e) is True
    assert e.calls
    assert e.calls[0].action_data is not None
    return cast("dict[str, Any]", e.calls[0].action_data["data"])


async def test_deliver_excludes_the_already_failed_camera_from_the_device_fallback() -> None:
    """Regression test: a camera that fails to grab must not be handed straight back to the
    device as a fallback target - see the exclude_primary docstring on select_avail_camera().
    Without it, a camera disabled at the device (state still reads as available) is offered to
    the device on every single notification, each producing an unloadable attachment."""
    ctx = TestingContext(deliveries={"media_test": {CONF_TRANSPORT: TRANSPORT_MOBILE_PUSH}})
    await ctx.test_initialize()
    uut = cast("MobilePushTransport", ctx.transport(TRANSPORT_MOBILE_PUSH))
    e = Envelope(
        Delivery("media_test", ctx.delivery_config("media_test"), uut),
        Notification(ctx, message="hello there", action_data={"media": {"camera_entity_id": "camera.front"}}),
        target=Target({"mobile_app_id": ["mobile_app_test_user_iphone"]}),
    )
    with (
        patch.object(e, "grab_image", new_callable=AsyncMock, return_value=None),
        patch(
            "custom_components.supernotify.transports.mobile_push.select_avail_camera", return_value=None
        ) as mock_select_avail_camera,
    ):
        assert await uut.deliver(e) is True
    mock_select_avail_camera.assert_called_once_with(uut.hass_api, ctx.cameras, "camera.front", exclude_primary=True)


async def test_deliver_lets_device_take_image_from_available_camera_when_grab_fails() -> None:
    data = await _deliver_with_failed_grab("camera.front")

    assert data["entity_id"] == "camera.front"
    assert "image" not in data


async def test_deliver_lets_device_take_image_from_available_alt_camera_when_grab_fails() -> None:
    data = await _deliver_with_failed_grab("camera.driveway")

    assert data["entity_id"] == "camera.driveway"


async def test_deliver_sends_no_image_rather_than_broken_one_when_no_camera_available() -> None:
    """A camera that is switched off (and any fallback also unavailable) would only give the
    device a broken image, so none is asked for - the notification still goes out"""
    data = await _deliver_with_failed_grab(None)

    assert "entity_id" not in data
    assert "image" not in data


async def test_deliver_snapshot_url_fallback_when_no_image_grabbed() -> None:
    """When grab_image() fails but a snapshot_url is available in media, use that instead."""
    ctx = TestingContext(deliveries={"media_test": {CONF_TRANSPORT: TRANSPORT_MOBILE_PUSH}})
    await ctx.test_initialize()
    uut = cast("MobilePushTransport", ctx.transport(TRANSPORT_MOBILE_PUSH))

    e = Envelope(
        Delivery("media_test", ctx.delivery_config("media_test"), uut),
        Notification(
            ctx,
            message="hello there",
            action_data={"media": {"snapshot_url": "http://my.home/precomputed.jpg"}},
        ),
        target=Target({"mobile_app_id": ["mobile_app_test_user_iphone"]}),
    )
    result = await uut.deliver(e)

    assert result is True
    assert e.calls
    assert e.calls[0].action_data is not None
    data = e.calls[0].action_data["data"]
    assert data["image"] == "http://my.home/precomputed.jpg"


@pytest.mark.parametrize(
    ("manufacturer", "priority", "data", "expected"),
    [
        ("Samsung", PRIORITY_CRITICAL, {}, {"ttl": 0, "priority": "high", "channel": "alarm_stream"}),
        # the companion app's own data elements are left as given
        ("Samsung", PRIORITY_CRITICAL, {"channel": "alarm"}, {"ttl": 0, "priority": "high", "channel": "alarm"}),
        (
            "Samsung",
            PRIORITY_CRITICAL,
            {"ttl": 60},
            {"ttl": 60, "priority": "high", "channel": "alarm_stream"},
        ),
        (
            "Samsung",
            PRIORITY_CRITICAL,
            {"mobile_push_critical_priority": "normal"},
            {"ttl": 0, "priority": "normal", "channel": "alarm_stream"},
        ),
        ("Samsung", PRIORITY_HIGH, {}, {}),
        ("Samsung", PRIORITY_MEDIUM, {"mobile_push_alarm_stream": True}, {"channel": "alarm_stream"}),
        ("Samsung", PRIORITY_MEDIUM, {"mobile_push_alarm_stream_max": True}, {"channel": "alarm_stream"}),
        ("Apple", PRIORITY_CRITICAL, {}, {}),
    ],
)
async def test_android_critical_sounds_through_do_not_disturb(
    unmocked_config: Context, manufacturer: str, priority: str, data: dict[str, Any], expected: dict[str, Any]
) -> None:
    """Critical on Android gets what the companion app documents for critical notifications - ttl 0,
    priority high and the alarm_stream channel - as iOS gets interruption-level critical"""
    context = unmocked_config
    uut = MobilePushTransport(context)
    context.hass_api.devices.mobile_app_by_id.return_value = TrackedDeviceDetails(
        "id001", manufacturer=manufacturer, model="Phone"
    )  # type: ignore[attr-defined]
    context.configure_for_tests([uut])
    await context.initialize()
    e = Envelope(
        Delivery("default", {CONF_TRANSPORT: TRANSPORT_MOBILE_PUSH}, uut),
        Notification(context, message="smoke", title="alarm", action_data={ATTR_PRIORITY: priority}),
        target=Target({"mobile_app_id": ["mobile_app_phone"]}),
        data=data,
    )
    await uut.deliver(e)

    sent = e.calls[0].action_data.get("data", {})  # type: ignore[union-attr]
    assert {k: sent[k] for k in ("ttl", "priority", "channel") if k in sent} == expected
    assert not any(k.startswith("mobile_push_") for k in sent)


async def _deliver_to(
    context: Context, manufacturer: str | None, priority: str, data: dict[str, Any], os_name: str | None = None
) -> Envelope:
    uut = MobilePushTransport(context)
    context.hass_api.devices.mobile_app_by_id.return_value = TrackedDeviceDetails(  # type: ignore[attr-defined]
        "id001", manufacturer=manufacturer, model="Phone", os_name=os_name
    )
    context.configure_for_tests([uut])
    await context.initialize()
    e = Envelope(
        Delivery("default", {CONF_TRANSPORT: TRANSPORT_MOBILE_PUSH}, uut),
        Notification(context, message="smoke", title="alarm", action_data={ATTR_PRIORITY: priority}),
        target=Target({"mobile_app_id": ["mobile_app_phone"]}),
        data=data,
    )
    await uut.deliver(e)
    return e


async def test_android_commands_go_before_the_notification_as_their_own_calls(unmocked_config: Context) -> None:
    e = await _deliver_to(
        unmocked_config,
        "Samsung",
        PRIORITY_MEDIUM,
        {
            "mobile_push_command_dnd": "off",
            "mobile_push_command_ringer_mode": "normal",
            "mobile_push_command_screen_on": True,
        },
    )

    sent = [c.action_data for c in e.calls]
    assert sent[:3] == [
        {"message": "command_dnd", "data": {"command": "off"}},
        {"message": "command_ringer_mode", "data": {"command": "normal"}},
        {"message": "command_screen_on", "data": {}},
    ]
    assert sent[3]["message"] == "smoke"  # type: ignore[index]
    assert len(sent) == 4
    assert all(c.action == "mobile_app_phone" for c in e.calls)


@pytest.mark.parametrize(
    ("priority", "data", "media_stream"),
    [
        (PRIORITY_MEDIUM, {}, None),
        (PRIORITY_CRITICAL, {}, "alarm_stream_max"),
        (PRIORITY_MEDIUM, {"mobile_push_alarm_stream": True}, "alarm_stream"),
        (PRIORITY_MEDIUM, {"mobile_push_alarm_stream_max": True}, "alarm_stream_max"),
    ],
)
async def test_android_tts_is_its_own_call_after_the_notification(
    unmocked_config: Context, priority: str, data: dict[str, Any], media_stream: str | None
) -> None:
    with patch("custom_components.supernotify.transports.mobile_push.sleep") as sleep:
        e = await _deliver_to(
            unmocked_config, "Samsung", priority, {"mobile_push_tts_text": "smoke in the kitchen", **data}
        )
    sleep.assert_awaited_once_with(5)  # so the notification's own sound is heard before the TTS

    assert len(e.calls) == 2
    assert e.calls[0].action_data["message"] == "smoke"  # type: ignore[index]
    assert "tts_text" not in e.calls[0].action_data.get("data", {})  # type: ignore[union-attr]
    tts = e.calls[1].action_data
    assert tts is not None
    assert tts["message"] == "TTS"
    assert tts["data"]["tts_text"] == "smoke in the kitchen"
    assert tts["data"].get("media_stream") == media_stream
    # a critical's TTS goes as fast as the notification, or it waits for the phone to be unlocked
    urgent = {"ttl": 0, "priority": "high"} if priority == PRIORITY_CRITICAL else {}
    assert {k: tts["data"][k] for k in ("ttl", "priority") if k in tts["data"]} == urgent


async def test_iphone_gets_no_android_commands_or_tts(unmocked_config: Context) -> None:
    e = await _deliver_to(
        unmocked_config,
        "Apple",
        PRIORITY_CRITICAL,
        {"mobile_push_command_dnd": "off", "mobile_push_tts_text": "smoke in the kitchen"},
    )

    assert len(e.calls) == 1
    assert e.calls[0].action_data["message"] == "smoke"  # type: ignore[index]


async def test_android_commands_for_critical_go_with_high_priority(unmocked_config: Context) -> None:
    e = await _deliver_to(unmocked_config, "Samsung", PRIORITY_CRITICAL, {"mobile_push_command_screen_on": True})

    assert e.calls[0].action_data == {"message": "command_screen_on", "data": {"ttl": 0, "priority": "high"}}


async def test_android_tts_waits_once_for_all_devices_and_can_go_straight_away(unmocked_config: Context) -> None:
    context = unmocked_config
    uut = MobilePushTransport(context)
    context.hass_api.devices.mobile_app_by_id.return_value = TrackedDeviceDetails(
        "id001", manufacturer="Samsung", model="Phone"
    )  # type: ignore[attr-defined]
    context.configure_for_tests([uut])
    await context.initialize()

    def envelope(data: dict[str, Any]) -> Envelope:
        return Envelope(
            Delivery("default", {CONF_TRANSPORT: TRANSPORT_MOBILE_PUSH}, uut),
            Notification(context, message="smoke", title="alarm", action_data={ATTR_PRIORITY: PRIORITY_CRITICAL}),
            target=Target({"mobile_app_id": ["mobile_app_phone", "mobile_app_watch"]}),
            data=data,
        )

    with patch("custom_components.supernotify.transports.mobile_push.sleep") as sleep:
        e = envelope({"mobile_push_tts_text": "smoke"})
        await uut.deliver(e)
    sleep.assert_awaited_once_with(5)
    assert [c.action_data["message"] for c in e.calls] == ["smoke", "smoke", "TTS", "TTS"]  # type: ignore[index]

    with patch("custom_components.supernotify.transports.mobile_push.sleep") as sleep:
        await uut.deliver(envelope({"mobile_push_tts_text": "smoke", "mobile_push_tts_delay": 0}))
    sleep.assert_not_awaited()


async def test_missing_mobile_action_is_not_an_error(hass: HomeAssistant) -> None:
    from tests.components.supernotify.ha_testing import async_mock_service

    calls = async_mock_service(hass, "notify", "mobile_app_iphone")
    ctx = TestingContext(
        homeassistant=hass,
        recipients=[
            {
                CONF_PERSON: "person.bidey_in",
                CONF_MOBILE_DEVICES: [
                    {CONF_MOBILE_APP_ID: "mobile_app_iphone"},
                    {CONF_MOBILE_APP_ID: "mobile_app_nophone"},
                ],
            },
        ],
        deliveries={"push": {CONF_TRANSPORT: TRANSPORT_MOBILE_PUSH}},
        viable_transport_types=[MobilePushTransport],
    )
    await ctx.test_initialize()

    uut = Notification(ctx, message="hello there", target="person.bidey_in", action_data={"delivery": ["push"]})
    await uut.initialize()
    await uut.deliver()

    assert len(calls) == 1
    assert uut.outcome() == DeliveryOutcome.SUCCESS
    assert uut.error_count == 0
    envelope = uut.delivered_envelopes[0]
    assert envelope.delivery_error is None
    assert envelope.failed_calls[0].exception == "Action notify.mobile_app_nophone not found"
    # gone rather than unreachable, so a repair says so, instead of a snooze hiding it
    assert ctx.snoozer.snoozes == {}
    from homeassistant.helpers import issue_registry as ir

    issues = [i for (domain, i) in ir.async_get(hass).issues if domain == DOMAIN and "mobile_app" in i]
    assert issues == ["recipient_bidey_in_mobile_app_mobile_app_nophone_not_found"]


@sizes
async def test_schema_usage(hass: HomeAssistant, maximal: bool) -> None:
    case = SchemaCase(
        MobilePushTransport,
        {"mobile_app_id": ["mobile_app_new_iphone"]},
        {"notify.mobile_app_new_iphone"},
        maximal_data={
            "mobile_push_subtitle": "Porch",
            "mobile_push_critical_level": "critical",
            "mobile_push_critical_ttl": 0,
            "mobile_push_critical_priority": "high",
            "mobile_push_channel_override": "alarms",
            "mobile_push_tts_text": "Motion at the porch",
            "mobile_push_tts_locale": "en-GB",
            "mobile_push_command_screen_on": True,
            "mobile_push_group": "cameras",
            "mobile_push_notification_tag": "porch",
        },
    )
    await assert_schema_usage(hass, case, maximal)


async def _delivered_data(
    manufacturer: str, data: dict[str, Any], media: dict[str, Any] | None = None
) -> dict[str, Any]:
    ctx = TestingContext(deliveries={"media_test": {CONF_TRANSPORT: TRANSPORT_MOBILE_PUSH}})
    await ctx.test_initialize()
    uut = cast("MobilePushTransport", ctx.transport(TRANSPORT_MOBILE_PUSH))
    e = Envelope(
        Delivery("media_test", ctx.delivery_config("media_test"), uut),
        Notification(ctx, message="hello there", action_data={"media": media} if media else None),
        target=Target({"mobile_app_id": ["mobile_app_test_user_phone"]}),
        data=data,
    )
    device = TrackedDeviceDetails("id001", manufacturer=manufacturer, model="Phone")
    with patch.object(ctx.hass_api.devices, "mobile_app_by_id", return_value=device):
        assert await uut.deliver(e) is True
    assert e.calls[0].action_data is not None
    # an empty data block is pruned from the call
    return e.calls[0].action_data.get("data", {})


async def test_given_push_keeps_its_own_sound(unmocked_config: Context) -> None:
    """Regression: the push dict given in data was replaced wholesale by the interruption-level one"""
    e = await _deliver_to(
        unmocked_config, "Apple", PRIORITY_HIGH, {"push": {"sound": {"name": "chime.wav", "volume": 0.5}}}
    )

    assert e.calls[0].action_data["data"]["push"] == {  # type: ignore[index]
        "sound": {"name": "chime.wav", "volume": 0.5},
        "interruption-level": "time-sensitive",
    }


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        ({"push": {"interruption-level": "passive"}}, "passive"),
        ({"push": {"interruption-level": "passive"}, "mobile_push_critical_level": "active"}, "active"),
    ],
)
async def test_given_push_keeps_its_own_interruption_level(
    unmocked_config: Context, data: dict[str, Any], expected: str
) -> None:
    """Regression: an interruption-level given in the push dict was replaced by the one from the priority"""
    e = await _deliver_to(unmocked_config, "Apple", PRIORITY_HIGH, data)

    assert e.calls[0].action_data["data"]["push"]["interruption-level"] == expected  # type: ignore[index]


@pytest.mark.parametrize(
    ("sound", "expected"),
    [
        (None, {"name": "default", "critical": 1, "volume": 1.0}),
        ("alarm.wav", {"name": "alarm.wav", "critical": 1, "volume": 1.0}),
        ({"name": "alarm.wav", "volume": 0.5}, {"name": "alarm.wav", "critical": 1, "volume": 0.5}),
    ],
)
async def test_critical_keeps_given_sound(
    unmocked_config: Context, sound: str | dict[str, Any] | None, expected: dict[str, Any]
) -> None:
    e = await _deliver_to(unmocked_config, "Apple", PRIORITY_CRITICAL, {"push": {"sound": sound}} if sound else {})

    push = e.calls[0].action_data["data"]["push"]  # type: ignore[index]
    assert push["sound"] == expected
    assert push["interruption-level"] == "critical"


async def test_each_platform_gets_only_its_own_fields(unmocked_config: Context) -> None:
    data = {"mobile_push_subtitle": "Porch", "push": {"sound": "chime.wav"}}
    actions = [{"level": "notification", "uri": "/lovelace/cameras"}]

    def envelope(uut: MobilePushTransport) -> Envelope:
        return Envelope(
            Delivery("default", {CONF_TRANSPORT: TRANSPORT_MOBILE_PUSH}, uut),
            Notification(
                unmocked_config, message="smoke", action_data={ATTR_PRIORITY: PRIORITY_CRITICAL, "actions": actions}
            ),
            target=Target({"mobile_app_id": ["mobile_app_phone"]}),
            data=dict(data),
        )

    uut = MobilePushTransport(unmocked_config)
    unmocked_config.configure_for_tests([uut])
    await unmocked_config.initialize()
    sent: dict[str, dict[str, Any]] = {}
    for os_name in ("iOS", "Android"):
        unmocked_config.hass_api.devices.mobile_app_by_id.return_value = TrackedDeviceDetails("id001", os_name=os_name)  # type: ignore[attr-defined]
        e = envelope(uut)
        await uut.deliver(e)
        sent[os_name] = e.calls[0].action_data["data"]  # type: ignore[index]

    assert set(sent["iOS"]) == {"push", "subtitle", "url"}
    assert set(sent["Android"]) == {"ttl", "priority", "channel", "clickAction"}


@pytest.mark.parametrize(
    ("manufacturer", "os_name", "android"),
    [
        ("Apple", None, False),
        ("Samsung", None, True),
        # the registered os_name wins over guessing from the manufacturer
        ("xUnit", "iOS", False),
        (None, "Android", True),
        ("Apple", "macOS", False),
    ],
)
async def test_platform_from_os_name_before_manufacturer(
    unmocked_config: Context, manufacturer: str | None, os_name: str | None, android: bool
) -> None:
    e = await _deliver_to(unmocked_config, manufacturer, PRIORITY_CRITICAL, {}, os_name=os_name)

    data = e.calls[0].action_data["data"]  # type: ignore[index]
    assert ("channel" in data) is android
    assert ("push" in data) is not android


async def test_deliver_snapshot_image_path_without_camera() -> None:
    ctx = TestingContext(deliveries={"media_test": {CONF_TRANSPORT: TRANSPORT_MOBILE_PUSH}})
    await ctx.test_initialize()
    uut = cast("MobilePushTransport", ctx.transport(TRANSPORT_MOBILE_PUSH))
    e = Envelope(
        Delivery("media_test", ctx.delivery_config("media_test"), uut),
        Notification(ctx, message="hello there", action_data={"media": {"snapshot_image_path": "/tmp/snap.jpg"}}),
        target=Target({"mobile_app_id": ["mobile_app_test_user_iphone"]}),
    )
    with patch.object(
        ctx.media_storage, "share_path", new_callable=AsyncMock, return_value="http://my.home/media/snap.jpg"
    ):
        assert await uut.deliver(e) is True

    data = e.calls[0].action_data["data"]  # type: ignore[index]
    assert data["image"] == "http://my.home/media/snap.jpg"
    assert "actions" not in data  # no camera, so no camera snooze button


async def test_all_devices_excluded_by_model_filter_is_not_a_success(unmocked_config: Context) -> None:
    uut = MobilePushTransport(unmocked_config)
    unmocked_config.hass_api.devices.mobile_app_by_id.return_value = TrackedDeviceDetails("id001", model="iPad")  # type: ignore[attr-defined]
    unmocked_config.configure_for_tests([uut])
    await unmocked_config.initialize()
    e = Envelope(
        Delivery(
            "default", {CONF_TRANSPORT: TRANSPORT_MOBILE_PUSH, "options": {"device_model_select": "iPhone.*"}}, uut
        ),
        Notification(unmocked_config, message="smoke"),
        target=Target({"mobile_app_id": ["mobile_app_tablet"]}),
    )

    assert await uut.deliver(e) is False
    assert e.calls == []


async def test_camera_snooze_button_is_translated_and_names_the_camera() -> None:
    ctx = TestingContext(deliveries={"media_test": {CONF_TRANSPORT: TRANSPORT_MOBILE_PUSH}})
    await ctx.test_initialize()
    uut = cast("MobilePushTransport", ctx.transport(TRANSPORT_MOBILE_PUSH))
    e = Envelope(
        Delivery("media_test", ctx.delivery_config("media_test"), uut),
        Notification(ctx, message="hello there", action_data={"media": {"camera_entity_id": "camera.porch"}}),
        target=Target({"mobile_app_id": ["mobile_app_test_user_iphone"]}),
    )
    italian = {
        "component.supernotify.common.snooze_camera_title": "Posticipa le notifiche da {camera}",
        "component.supernotify.common.snooze_camera_button": "Minuti di posticipo",
    }
    with (
        patch.object(e, "grab_image", new_callable=AsyncMock, return_value=None),
        patch.object(ctx.hass_api, "translations", new_callable=AsyncMock, return_value=italian),
        patch.object(
            ctx.hass_api, "get_state", return_value=State("camera.porch", "idle", {"friendly_name": "Portico"})
        ),
    ):
        await uut.deliver(e)

    snooze = e.calls[0].action_data["data"]["actions"][-1]  # type: ignore[index]
    assert snooze["action"] == "SUPERNOTIFY_SNOOZE_EVERYONE_CAMERA_camera.porch"
    assert snooze["title"] == "Posticipa le notifiche da Portico"
    assert snooze["textInputButtonTitle"] == "Minuti di posticipo"


async def test_action_url_title_falls_back_to_translated_text() -> None:
    ctx = TestingContext(deliveries={"media_test": {CONF_TRANSPORT: TRANSPORT_MOBILE_PUSH}})
    await ctx.test_initialize()
    uut = cast("MobilePushTransport", ctx.transport(TRANSPORT_MOBILE_PUSH))
    e = Envelope(
        Delivery("media_test", ctx.delivery_config("media_test"), uut),
        Notification(
            ctx,
            message="hello there",
            action_data={"actions": [{"action": "URI", "title": "My Page", "action_url": "http://my.home/page"}]},
        ),
        target=Target({"mobile_app_id": ["mobile_app_test_user_iphone"]}),
    )
    italian = {
        "component.supernotify.common.action_url_title": "Clicca per l'azione",
        "component.supernotify.common.snooze_camera_title": "Posticipa le notifiche da {camera}",
        "component.supernotify.common.snooze_camera_button": "Minuti di posticipo",
    }
    with (
        patch.object(uut, "action_title", new_callable=AsyncMock, return_value=None),
        patch.object(ctx.hass_api, "translations", new_callable=AsyncMock, return_value=italian),
    ):
        await uut.deliver(e)

    assert e.calls[0].action_data["data"]["actions"][0]["action_url_title"] == "Clicca per l'azione"  # type: ignore[index]
