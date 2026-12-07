"""`media` as a list: the first item the notification's own image, the rest extra images for the
transports that can send more than one, each item with the same structure and handled the same way"""

from __future__ import annotations

import pathlib
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

import pytest
import voluptuous as vol
from anyio import Path
from homeassistant.const import CONF_ACTION, CONF_EMAIL
from PIL import Image

from custom_components.supernotify.const import CONF_PERSON, CONF_TRANSPORT, TRANSPORT_EMAIL
from custom_components.supernotify.delivery import Delivery
from custom_components.supernotify.envelope import Envelope
from custom_components.supernotify.media_grab import (
    CROP_MIN_SIZE,
    ExtraImage,
    crop_image,
    grab_extra_images,
    snap_notification_image,
)
from custom_components.supernotify.model import TransportFeature
from custom_components.supernotify.notification import Notification
from custom_components.supernotify.schema import MEDIA_SCHEMA

from .hass_setup_lib import TestingContext

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from homeassistant.core import HomeAssistant

    from custom_components.supernotify.hass_api import HomeAssistantAPI

DELIVERIES = """
mail:
    transport: email
    action: notify.smtp
"""
SNAP = "/api/camera_autonotify/snapshot.jpg"
PLATE = "/api/camera_autonotify/plate.jpg"
FACE = "/api/camera_autonotify/face.jpg"
GONE = "/api/camera_autonotify/gone.jpg"


def picture(path: pathlib.Path, size: tuple[int, int] = (640, 480)) -> pathlib.Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, (0, 128, 0)).save(path, format="JPEG")
    return path


def fake_fetch(images: dict[str, pathlib.Path | None]) -> Callable[..., Awaitable[Path | None]]:
    """A stand-in for snapshot_from_url, giving the image mapped to a URL, None for one that fails"""
    calls: list[str] = []

    async def fetch(_hass_api: HomeAssistantAPI, url: str, *_args: object, **_kwargs: object) -> Path | None:
        calls.append(url)
        image = images[url]
        return Path(image) if image else None

    fetch.calls = calls  # type: ignore[attr-defined]
    return fetch


async def notification_for(
    hass: HomeAssistant, tmp_aiopath: Path, media: dict[str, Any] | list[dict[str, Any]]
) -> Notification:
    ctx = TestingContext(homeassistant=hass, deliveries=DELIVERIES, media_path=tmp_aiopath)
    await ctx.test_initialize()
    notification = Notification(ctx, "Car on the drive", action_data={"media": media})
    await notification.initialize()
    return notification


def test_schema_accepts_list_of_items() -> None:
    media = [
        {"snapshot_url": [GONE, SNAP], "camera_entity_id": "camera.drive"},
        {"snapshot_url": PLATE, "crop": [1, 2, 30, 40], "desc": "Plate", "jpeg_opts": {"quality": 50}},
        {"camera_entity_id": "camera.gate", "camera_ptz_preset": "closeup"},
    ]
    validated = MEDIA_SCHEMA(media)
    assert validated[1]["crop"] == [1.0, 2.0, 30.0, 40.0]
    assert validated[0] == media[0]
    assert validated[2] == media[2]


def test_schema_accepts_mapping_with_crop_and_desc() -> None:
    assert MEDIA_SCHEMA({"snapshot_url": SNAP, "desc": "Drive"}) == {"snapshot_url": SNAP, "desc": "Drive"}


@pytest.mark.parametrize(
    "media",
    [[{"snapshot_url": SNAP, "crop": [1, 2, 3]}], [{"snapshot_url": SNAP}, {"colour": "red"}], {"crop": "wide"}],
)
def test_schema_rejects_bad_item(media: dict[str, Any] | list[dict[str, Any]]) -> None:
    with pytest.raises(vol.Invalid):
        MEDIA_SCHEMA(media)


async def test_mapping_is_a_list_of_one(hass: HomeAssistant, tmp_aiopath: Path) -> None:
    notification = await notification_for(hass, tmp_aiopath, {"snapshot_url": SNAP})
    assert notification.media == {"snapshot_url": SNAP}
    assert notification.extra_media == []


async def test_first_of_list_is_the_notifications_own_image(hass: HomeAssistant, tmp_aiopath: Path) -> None:
    media = [{"snapshot_url": [GONE, SNAP]}, {"snapshot_url": [GONE, PLATE]}]
    notification = await notification_for(hass, tmp_aiopath, media)
    # the first URL left in the first item, for transports passing it on, as for a mapping
    assert notification.media == {"snapshot_url": GONE}
    assert notification.extra_media == [{"snapshot_url": [GONE, PLATE]}]
    assert media[0] == {"snapshot_url": [GONE, SNAP]}  # the caller's own list is left alone


async def scenario_notification(
    hass: HomeAssistant, tmp_aiopath: Path, scenario_media: str, media: list[dict[str, Any]] | None
) -> Notification:
    scenarios = f"""
    drive:
        media:
{scenario_media}
    """
    ctx = TestingContext(homeassistant=hass, deliveries=DELIVERIES, scenarios=scenarios, media_path=tmp_aiopath)
    await ctx.test_initialize()
    action_data: dict[str, Any] = {"apply_scenarios": ["drive"]}
    if media is not None:
        action_data["media"] = media
    notification = Notification(ctx, "Car on the drive", action_data=action_data)
    await notification.initialize()
    return notification


async def test_scenario_media_mapping_overrides_notifications_own_image(hass: HomeAssistant, tmp_aiopath: Path) -> None:
    """As a scenario's `media` always did, leaving the rest of a list alone"""
    notification = await scenario_notification(
        hass,
        tmp_aiopath,
        "          camera_delay: 2\n          desc: Drive",
        [{"snapshot_url": SNAP, "desc": "Snapshot"}, {"snapshot_url": PLATE}],
    )
    assert notification.media == {"snapshot_url": SNAP, "camera_delay": 2, "desc": "Drive"}
    assert notification.extra_media == [{"snapshot_url": PLATE}]


async def test_scenario_media_list_added_to_end(hass: HomeAssistant, tmp_aiopath: Path) -> None:
    notification = await scenario_notification(
        hass,
        tmp_aiopath,
        f"          - snapshot_url: {FACE}\n            desc: Face",
        [{"snapshot_url": SNAP}, {"snapshot_url": PLATE}],
    )
    assert notification.media == {"snapshot_url": SNAP}
    assert notification.extra_media == [{"snapshot_url": PLATE}, {"snapshot_url": FACE, "desc": "Face"}]


async def test_scenario_media_list_is_the_list_where_notification_has_none(
    hass: HomeAssistant, tmp_aiopath: Path
) -> None:
    notification = await scenario_notification(
        hass, tmp_aiopath, f"          - snapshot_url: {SNAP}\n          - snapshot_url: {FACE}", None
    )
    assert notification.media == {"snapshot_url": SNAP}
    assert notification.extra_media == [{"snapshot_url": FACE}]


def test_crop_widened_and_enlarged(tmp_path: pathlib.Path) -> None:
    source = picture(tmp_path / "raw.jpg")
    output = tmp_path / "image" / "cropped.jpg"
    assert crop_image(str(source), [100, 100, 200, 150], str(output))
    with Image.open(output) as cropped:
        # 100x50, widened by 10 and 5 on each side to 120x60, then enlarged to a longer side of 320
        assert cropped.size == (CROP_MIN_SIZE, 160)
        assert cropped.format == "JPEG"


def test_large_crop_not_enlarged_and_kept_within_image(tmp_path: pathlib.Path) -> None:
    source = picture(tmp_path / "raw.jpg")
    output = tmp_path / "cropped.jpg"
    assert crop_image(str(source), [0, 0, 600, 400], str(output))
    with Image.open(output) as cropped:
        assert cropped.size == (640, 440)


def test_crop_outside_image_writes_nothing(tmp_path: pathlib.Path) -> None:
    source = picture(tmp_path / "raw.jpg")
    output = tmp_path / "cropped.jpg"
    assert not crop_image(str(source), [1000, 1000, 1100, 1100], str(output))
    assert not output.exists()


async def test_notifications_own_image_cropped_too(
    hass: HomeAssistant, tmp_aiopath: Path, tmp_path: pathlib.Path
) -> None:
    snap = picture(tmp_path / "raw" / "snap.jpg")
    notification = await notification_for(hass, tmp_aiopath, {"snapshot_url": SNAP, "crop": [100, 100, 200, 150]})
    with patch("custom_components.supernotify.media_grab.snapshot_from_url", side_effect=fake_fetch({SNAP: snap})):
        raw_path = await snap_notification_image(notification, notification.context)
    assert raw_path is not None
    assert raw_path.name == "snap_crop.jpg"
    with Image.open(str(raw_path)) as cropped:
        assert cropped.size == (CROP_MIN_SIZE, 160)


@pytest.mark.parametrize("crop", [[1000, 1000, 1100, 1100], [1, 2, 3, 4]])
async def test_uncroppable_image_used_whole(
    hass: HomeAssistant, tmp_aiopath: Path, tmp_path: pathlib.Path, crop: list[float]
) -> None:
    snap = picture(tmp_path / "snap.jpg")
    if crop == [1, 2, 3, 4]:
        snap.write_bytes(b"not a jpeg after all")
    notification = await notification_for(hass, tmp_aiopath, {"snapshot_url": SNAP, "crop": crop})
    with patch("custom_components.supernotify.media_grab.snapshot_from_url", side_effect=fake_fetch({SNAP: snap})):
        assert await snap_notification_image(notification, notification.context) == Path(snap)


async def test_extra_images_in_order_reprocessed_and_unfetchable_left_out(
    hass: HomeAssistant, tmp_aiopath: Path, tmp_path: pathlib.Path
) -> None:
    plate = picture(tmp_path / "plate.jpg")
    face = picture(tmp_path / "face.jpg")
    notification = await notification_for(
        hass,
        tmp_aiopath,
        [
            {"snapshot_url": SNAP},
            {"snapshot_url": GONE, "desc": "Never fetched"},
            {"snapshot_url": PLATE, "desc": "Plate"},
            {"snapshot_url": [GONE, FACE], "reprocess": "never"},
        ],
    )
    mail = notification.context.delivery("mail")
    fetch = fake_fetch({GONE: None, PLATE: plate, FACE: face})
    with patch("custom_components.supernotify.media_grab.snapshot_from_url", side_effect=fetch):
        images = await grab_extra_images(notification, mail, notification.context)
        # snapped once, for all the deliveries that send them
        assert await grab_extra_images(notification, mail, notification.context) == images

    # reprocessed for the delivery, as the notification's own image is, under the item's own name
    assert images == [
        ExtraImage(path=await (tmp_aiopath / "image" / f"{notification.id}_2.jpg").resolve(), desc="Plate"),
        ExtraImage(path=Path(face), desc=None),
    ]
    # the one that gave no image tried again by the second delivery, as for the notification's own image
    assert fetch.calls == [GONE, PLATE, GONE, FACE, GONE]  # type: ignore[attr-defined]


async def test_only_transports_with_extra_images_get_them(hass: HomeAssistant, tmp_aiopath: Path) -> None:
    notification = await notification_for(hass, tmp_aiopath, [{}, {"snapshot_image_path": "/media/plate.jpg"}])
    ctx = notification.context
    mail = ctx.delivery("mail")
    persistent = ctx.delivery("persistent")
    assert mail.transport.supported_features & TransportFeature.EXTRA_IMAGES
    assert not persistent.transport.supported_features & TransportFeature.EXTRA_IMAGES
    assert await Envelope(mail, notification).grab_extra_images() == [ExtraImage(path=Path("/media/plate.jpg"))]
    assert await Envelope(persistent, notification).grab_extra_images() == []


async def test_message_html_gets_every_image_with_captions(tmp_path: pathlib.Path) -> None:
    snap = picture(tmp_path / "snap.jpg")
    plate = picture(tmp_path / "plate.jpg")
    face = picture(tmp_path / "face.jpg")
    context = TestingContext(
        recipients=[{CONF_PERSON: "person.tester1", CONF_EMAIL: "tester1@assert.com"}],
        deliveries={"default": {CONF_TRANSPORT: TRANSPORT_EMAIL, CONF_ACTION: "notify.smtp"}},
    )
    await context.test_initialize()
    uut = context.transport(TRANSPORT_EMAIL)
    notification = Notification(
        context,
        message="Car on the drive",
        target=["tester9@assert.com"],
        action_data={
            "message_html": "<H3>Car</H3>",
            "media": [
                {"snapshot_image_path": str(snap), "desc": "Drive"},
                {"snapshot_image_path": str(plate), "desc": "Plate <close-up>"},
                {"snapshot_image_path": str(face)},
            ],
            "delivery": {"default": {"data": {"footer": ""}}},
        },
    )
    await notification.initialize()
    await uut.deliver(
        Envelope(
            Delivery("default", context.delivery_config("default"), uut), notification, target=notification._target
        )
    )
    service_data = context.hass.services.async_call.call_args.kwargs["service_data"]  # type: ignore[attr-defined]
    assert service_data["data"] == {
        "images": [str(snap), str(plate), str(face)],
        "html": '<H3>Car</H3><div><p><img src="cid:snap.jpg" alt="Drive"><br/>Drive</p></div>'
        '<div><p><img src="cid:plate.jpg" alt="Plate &lt;close-up&gt;"><br/>Plate &lt;close-up&gt;</p></div>'
        '<div><p><img src="cid:face.jpg"></p></div>',
    }


async def test_cropped_image_served_rather_than_its_url(
    hass: HomeAssistant, tmp_aiopath: Path, tmp_path: pathlib.Path
) -> None:
    """A transport passing snapshot_url on to a device would show all of the image, rather than the crop"""
    snap = picture(tmp_path / "raw" / "snap.jpg")
    notification = await notification_for(hass, tmp_aiopath, {"snapshot_url": SNAP, "crop": [100, 100, 200, 150]})
    mail = notification.context.delivery("mail")
    envelope = Envelope(mail, notification)
    with patch("custom_components.supernotify.media_grab.snapshot_from_url", side_effect=fake_fetch({SNAP: snap})):
        url = await mail.transport.image_url(envelope)
        assert url is not None
        assert SNAP not in url
        # unless the transport is not to fetch images itself
        assert await mail.transport.image_url(envelope, grab=False) == notification.context.hass_api.abs_url(SNAP)


async def test_cropped_image_falls_back_to_its_url(hass: HomeAssistant, tmp_aiopath: Path) -> None:
    """Better all of the image than none of it"""
    notification = await notification_for(hass, tmp_aiopath, {"snapshot_url": SNAP, "crop": [100, 100, 200, 150]})
    mail = notification.context.delivery("mail")
    with patch("custom_components.supernotify.media_grab.snapshot_from_url", side_effect=fake_fetch({SNAP: None})):
        url = await mail.transport.image_url(Envelope(mail, notification))
    assert url == notification.context.hass_api.abs_url(SNAP)
