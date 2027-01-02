"""A delivery can switch its transport's features on or off with its `features` option (#396)"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import State

from custom_components.supernotify.delivery import Delivery
from custom_components.supernotify.envelope import Envelope
from custom_components.supernotify.model import TransportFeature
from custom_components.supernotify.notification import Notification
from custom_components.supernotify.target import Target
from custom_components.supernotify.transports.generic import GenericTransport
from custom_components.supernotify.transports.mobile_push import MobilePushTransport
from custom_components.supernotify.transports.telegram import TelegramTransport

from .hass_setup_lib import TestingContext

if TYPE_CHECKING:
    from custom_components.supernotify.transport import Transport

CAMERA_AND_CLIP = {"camera_entity_id": "camera.porch", "clip_url": "/clip.mp4", "snapshot_url": "/snap.jpg"}
BUTTONS = [{"action": "CLOSE_DOOR", "title": "Close it"}, {"level": "notification", "uri": "/lovelace/garage"}]


async def _uut(transport: type[Transport], **conf: Any) -> tuple[TestingContext, Delivery]:
    ctx = TestingContext(
        deliveries={"uut": {"transport": transport.name, **conf}},
        mobile_actions={"garage": [{"action": "OPEN_DOOR", "title": "Open it"}]},
        viable_transport_types=[transport],
    )
    await ctx.test_initialize()
    return ctx, ctx.delivery("uut")


async def _sent(
    ctx: TestingContext,
    delivery: Delivery,
    target: list[str],
    envelope_data: dict[str, Any] | None = None,
    **action_data: Any,
) -> dict[str, Any]:
    notification = Notification(ctx, message="hello", title="Garage", action_data=action_data)
    with patch.object(delivery.transport, "call_action", AsyncMock(return_value=True)) as call:
        await delivery.transport.deliver(
            Envelope(delivery, notification, target=Target(target), data=envelope_data, context=ctx)
        )
    data: dict[str, Any] = call.call_args.kwargs["action_data"]
    return data


async def test_features_default_to_the_transports() -> None:
    _ctx, delivery = await _uut(MobilePushTransport)
    assert delivery.supported_features == delivery.transport.supported_features
    assert not delivery.dropped_features


async def test_only_the_features_named_change() -> None:
    _ctx, delivery = await _uut(
        MobilePushTransport, options={"features": {"title": False, "ACTIONS": "false", "extra_images": True}}
    )
    changed = TransportFeature.TITLE | TransportFeature.ACTIONS
    assert delivery.dropped_features == changed
    assert (
        delivery.supported_features
        == (delivery.transport.supported_features & ~changed) | TransportFeature.EXTRA_IMAGES
    )


@pytest.mark.parametrize(
    ("features", "warning"), [({"colour": False}, "unknown feature colour"), (["title"], "map of")]
)
async def test_bad_features_ignored_with_a_warning(
    features: dict[str, bool] | list[str], warning: str, caplog: pytest.LogCaptureFixture
) -> None:
    _ctx, delivery = await _uut(MobilePushTransport, options={"features": features})
    assert delivery.supported_features == delivery.transport.supported_features
    assert warning in caplog.text


async def test_mobile_push_without_title() -> None:
    ctx, delivery = await _uut(MobilePushTransport, options={"features": {"title": False}})
    sent = await _sent(ctx, delivery, ["mobile_app_pixel"])
    assert sent["message"] == "hello"
    assert "title" not in sent


async def test_title_used_where_there_is_no_message_and_no_title_field() -> None:
    ctx, delivery = await _uut(MobilePushTransport, options={"features": {"title": False}})
    envelope = Envelope(delivery, Notification(ctx, title="Garage"), context=ctx)
    assert envelope.message == "Garage"
    assert envelope.title is None


async def test_mobile_push_without_message() -> None:
    ctx, delivery = await _uut(MobilePushTransport, options={"features": {"message": False}})
    sent = await _sent(ctx, delivery, ["mobile_app_pixel"], message_html="<b>hello</b>")
    assert not sent["message"]
    assert sent["title"] == "Garage"


@pytest.mark.parametrize("enabled", [True, False])
async def test_mobile_push_actions(enabled: bool) -> None:
    ctx, delivery = await _uut(MobilePushTransport, options={"features": {"actions": enabled}})
    with patch.object(Envelope, "grab_image", AsyncMock(return_value=None)):
        sent = await _sent(
            ctx, delivery, ["mobile_app_pixel"], actions=BUTTONS, action_groups=["garage"], media=CAMERA_AND_CLIP
        )
    expected = ["CLOSE_DOOR", "SUPERNOTIFY_SNOOZE_EVERYONE_CAMERA_camera.porch", "OPEN_DOOR"] if enabled else []
    assert [a["action"] for a in sent["data"].get("actions", [])] == expected
    # what tapping the notification opens isn't a button, so stays
    assert "/lovelace/garage" in (sent["data"].get("url"), sent["data"].get("clickAction"))


async def test_mobile_push_without_images() -> None:
    ctx, delivery = await _uut(MobilePushTransport, options={"features": {"images": False}})
    with patch("custom_components.supernotify.envelope.grab_image", AsyncMock()) as grab:
        sent = await _sent(ctx, delivery, ["mobile_app_pixel"], media=CAMERA_AND_CLIP)
    grab.assert_not_called()
    assert "image" not in sent["data"]
    assert "entity_id" not in sent["data"]
    assert sent["data"]["video"] == "/clip.mp4"


async def test_mobile_push_without_video_or_camera_snapshots() -> None:
    ctx, delivery = await _uut(MobilePushTransport, options={"features": {"video": False, "snapshot_image": False}})
    with patch("custom_components.supernotify.envelope.grab_image", AsyncMock()) as grab:
        sent = await _sent(ctx, delivery, ["mobile_app_pixel"], media=CAMERA_AND_CLIP)
    grab.assert_not_called()
    assert sent["data"]["image"] == "/snap.jpg"
    assert "video" not in sent["data"]


@pytest.mark.parametrize("enabled", [True, False])
async def test_telegram_actions(enabled: bool) -> None:
    ctx, delivery = await _uut(TelegramTransport, options={"features": {"actions": enabled}})
    sent = await _sent(ctx, delivery, [], envelope_data={"telegram_chat_id": "123456789"}, actions=BUTTONS[:1])
    assert ("inline_keyboard" in sent) is enabled


@pytest.mark.parametrize(
    ("action", "options", "features"),
    [
        ("notify.custom_chat", {}, TransportFeature.MESSAGE | TransportFeature.TITLE),
        ("script.alert", {}, TransportFeature.MESSAGE | TransportFeature.TITLE),
        ("mqtt.publish", {}, TransportFeature.MESSAGE),
        ("mqtt.publish", {"raw": True}, TransportFeature.MESSAGE | TransportFeature.TITLE),
        ("mqtt.publish", {"features": {"title": True}}, TransportFeature.MESSAGE | TransportFeature.TITLE),
        ("tts.speak", {}, TransportFeature.MESSAGE | TransportFeature.SPOKEN),
        ("switch.turn_on", {}, TransportFeature(0)),
        ("custom.flash", {"handle_as_domain": "light"}, TransportFeature(0)),
    ],
)
async def test_generic_features_depend_on_the_action(
    action: str, options: dict[str, Any], features: TransportFeature
) -> None:
    _ctx, delivery = await _uut(GenericTransport, action=action, options=options)
    assert delivery.supported_features == features


async def test_generic_tts_uses_the_spoken_message() -> None:
    ctx, delivery = await _uut(GenericTransport, action="tts.speak")
    sent = await _sent(ctx, delivery, ["tts.piper", "media_player.hall"], spoken_message="say this")
    assert sent["message"] == "say this"


@pytest.mark.parametrize(
    ("features", "media", "image"),
    [
        ({}, {"snapshot_url": "https://cam.example/snap.jpg"}, None),
        ({"images": True}, {"snapshot_url": "https://cam.example/snap.jpg"}, "https://cam.example/snap.jpg"),
        ({"images": True}, {"camera_entity_id": "camera.porch"}, None),
        ({"snapshot_image": True}, {"camera_entity_id": "camera.porch"}, "https://ha.example/grabbed.jpg"),
    ],
)
async def test_generic_notify_image(features: dict[str, bool], media: dict[str, Any], image: str | None) -> None:
    ctx, delivery = await _uut(GenericTransport, action="notify.desk_pc", options={"features": features})
    ctx.media_storage.object_url = AsyncMock(return_value="https://ha.example/grabbed.jpg")  # type: ignore[method-assign]
    with patch("custom_components.supernotify.envelope.grab_image", AsyncMock(return_value="grabbed.jpg")):
        sent = await _sent(ctx, delivery, [], media=media)
    assert sent.get("data", {}).get("image") == image


async def test_generic_notify_image_given_in_data_is_kept() -> None:
    ctx, delivery = await _uut(GenericTransport, action="notify.desk_pc", options={"features": {"images": True}})
    sent = await _sent(
        ctx,
        delivery,
        [],
        media={"snapshot_url": "https://cam.example/snap.jpg"},
        envelope_data={"image": "https://mine.example/own.jpg"},
    )
    assert sent["data"]["image"] == "https://mine.example/own.jpg"


async def test_camera_delivery_waits_for_the_image_only_with_snapshots_on() -> None:
    """The camera step goes by the delivery's features, so a Generic one can be given the camera's image"""
    for enabled in (True, False):
        ctx, _delivery = await _uut(
            GenericTransport,
            action="notify.desk_pc",
            inclusion=["default"],
            options={"features": {"snapshot_image": enabled}},
        )
        notification = Notification(ctx, message="hello", action_data={"media": {"camera_entity_id": "camera.porch"}})
        await notification.initialize()
        with patch("custom_components.supernotify.notification._snap_notification_image", AsyncMock()) as snap:
            await notification.deliver()
        assert snap.called is enabled


HERALD_TV: dict[str, Any] = {"action": "herald.show_card", "data": {"entity_id": "notify.living_room_tv"}}
PORCH = {"camera_entity_id": "camera.porch"}


@pytest.mark.parametrize(
    ("features", "media", "data", "state", "video"),
    [
        ({"live_video": True}, PORCH, None, "idle", {"camera": "camera.porch"}),
        ({}, PORCH, None, "idle", None),
        ({"video": True}, PORCH, None, "idle", None),
        ({"live_video": True}, None, None, "idle", None),
        ({"live_video": True}, PORCH, {"video": {"url": "rtsp://nvr/porch"}}, "idle", {"url": "rtsp://nvr/porch"}),
        ({"live_video": True}, PORCH, {"video": {}}, "idle", None),
        ({"live_video": True}, {"camera_entity_id": "image.plate"}, None, "idle", None),
        ({"live_video": True}, PORCH, None, "unavailable", None),
        ({"live_video": True}, PORCH, None, None, None),
    ],
    ids=[
        "on",
        "off by default",
        "clips only",
        "no camera",
        "own video",
        "emptied",
        "image entity",
        "unavailable",
        "no such camera",
    ],
)
async def test_herald_live_video(
    features: dict[str, bool],
    media: dict[str, Any] | None,
    data: dict[str, Any] | None,
    state: str | None,
    video: dict[str, Any] | None,
) -> None:
    ctx, delivery = await _uut(GenericTransport, **HERALD_TV, options={"features": features})
    with patch.object(ctx.hass_api, "get_state", return_value=State("camera.porch", state) if state else None):
        sent = await _sent(ctx, delivery, [], envelope_data=data, **({"media": media} if media else {}))
    assert sent["message"] == "hello"
    assert sent.get("video") == video


@pytest.mark.parametrize(
    ("camera", "states", "video"),
    [
        ({"alt_camera": ["camera.drive"]}, {"camera.porch": "unavailable", "camera.drive": "idle"}, "camera.drive"),
        ({"alt_camera": ["image.drive"]}, {"camera.porch": "unavailable", "image.drive": "idle"}, None),
        (
            {"device_tracker": "device_tracker.porch"},
            {"camera.porch": "idle", "device_tracker.porch": "not_home"},
            None,
        ),
        (
            {"device_tracker": "device_tracker.porch"},
            {"camera.porch": "idle", "device_tracker.porch": "home"},
            "camera.porch",
        ),
    ],
    ids=["alternative camera", "alternative without video", "tracked as down", "tracked as up"],
)
async def test_herald_live_video_follows_camera_settings(
    camera: dict[str, Any], states: dict[str, str], video: str | None
) -> None:
    ctx, delivery = await _uut(GenericTransport, **HERALD_TV, options={"features": {"live_video": True}})
    ctx.cameras = {"camera.porch": {"camera": "camera.porch", **camera}}
    with patch.object(ctx.hass_api, "get_state", side_effect=lambda e: State(e, states[e]) if e in states else None):
        sent = await _sent(ctx, delivery, [], media=PORCH)
    assert sent["message"] == "hello"
    assert sent.get("video") == ({"camera": video} if video else None)
