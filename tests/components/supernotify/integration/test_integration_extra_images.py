"""A `media` list end to end: e-mail gets every item's image, mobile push only the first"""

from __future__ import annotations

import io
from typing import TYPE_CHECKING, cast
from unittest.mock import AsyncMock

from anyio import Path
from PIL import Image

from .framework import House

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant, ServiceCall
    from pytest_httpserver import HTTPServer

CONFIG = """
recipients:
  - person: person.alice
    email: alice@house.org
delivery:
  mail:
    transport: email
    action: notify.smtp
    template: default.html.j2
"""

RED = (255, 0, 0)
GREEN = (0, 255, 0)
BLUE = (0, 0, 255)


def jpeg(colour: tuple[int, int, int], size: tuple[int, int] = (640, 480)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, colour).save(buffer, format="JPEG")
    return buffer.getvalue()


def colour_of(path: str) -> tuple[int, int, int]:
    with Image.open(path) as img:
        return cast("tuple[int, int, int]", img.convert("RGB").getpixel((img.width // 2, img.height // 2)))


def close_to(actual: tuple[int, int, int], expected: tuple[int, int, int]) -> bool:
    """JPEG doesn't keep colours exactly"""
    return all(abs(a - e) < 20 for a, e in zip(actual, expected, strict=True))


async def media_list_house(hass: HomeAssistant) -> House:
    # registered ahead of setup, so the delivery's action is there - House replaces it with a recording stub
    hass.services.async_register("notify", "smtp", AsyncMock())
    house = House(
        users={"alice": "alice"},
        android_apps={"alice_phone": "alice"},
        cameras={"gate": None},
        config=CONFIG,
        stub_actions=["notify.smtp"],
    )
    await house.setup(hass)
    return house


def calls(house: House, service: str) -> list[ServiceCall]:
    return [c for c in house.service_calls.get("notify", []) if c.service == service]


async def test_email_gets_every_image_mobile_push_only_the_first(hass: HomeAssistant, local_server: HTTPServer) -> None:
    local_server.expect_request("/missing.jpg").respond_with_data("not here", status=404)
    local_server.expect_request("/snapshot.jpg").respond_with_data(jpeg(RED), content_type="image/jpeg")
    local_server.expect_request("/plate.jpg").respond_with_data(jpeg(GREEN), content_type="image/jpeg")
    local_server.expect_request("/face.jpg").respond_with_data(jpeg(BLUE), content_type="image/jpeg")
    missing_url = local_server.url_for("/missing.jpg")
    snapshot_url = local_server.url_for("/snapshot.jpg")
    plate_url = local_server.url_for("/plate.jpg")
    face_url = local_server.url_for("/face.jpg")

    house = await media_list_house(hass)
    try:
        await house.call(f"""
            message: Car on the drive
            media:
              - snapshot_url:
                  - {missing_url}
                  - {snapshot_url}
              - snapshot_url: {plate_url}
                crop: [100, 100, 140, 130]
                desc: Plate close-up
              - snapshot_url:
                  - {missing_url}
                  - {face_url}
                desc: Recognised face
              - camera_entity_id: camera.gate
                desc: Gate camera
        """)

        # mobile push sends the phone the first image only, from the backup URL that worked
        (push,) = calls(house, "mobile_app_alice_phone")
        assert push.data["data"]["image"] == snapshot_url
        for other in (plate_url, face_url, "camera.gate"):
            assert other not in str(push.data)

        # e-mail attaches all four, in list order, each snapshot_url list still giving just the one image
        (mail,) = calls(house, "smtp")
        assert mail.data["target"] == ["alice@house.org"]
        images: list[str] = mail.data["data"]["images"]
        assert len(images) == 4
        assert [
            close_to(colour_of(image), colour) for image, colour in zip(images, (RED, GREEN, BLUE), strict=False)
        ] == [
            True,
            True,
            True,
        ]
        async with await Path(images[3]).open("rb") as f:
            assert house._camera_for_image(await f.read()) == "camera.gate"

        # the plate cropped, widened by 10% on each side to 48x36, then enlarged to a longer side of 320
        with Image.open(images[1]) as plate:
            assert plate.size == (320, 240)
        with Image.open(images[2]) as face:
            assert face.size == (640, 480)

        html: str = mail.data["data"]["html"]
        for image in images[1:]:
            assert f"cid:{image.rsplit('/', 1)[-1]}" in html
        for desc in ("Plate close-up", "Recognised face", "Gate camera"):
            assert f'alt="{desc}"' in html
        assert html.index("Plate close-up") < html.index("Recognised face") < html.index("Gate camera")
    finally:
        house.cleanup()


async def test_mobile_push_gets_cropped_image_rather_than_url(hass: HomeAssistant, local_server: HTTPServer) -> None:
    """The phone fetching snapshot_url itself would show all of the image"""
    local_server.expect_request("/snapshot.jpg").respond_with_data(jpeg(RED), content_type="image/jpeg")
    snapshot_url = local_server.url_for("/snapshot.jpg")

    house = await media_list_house(hass)
    try:
        await house.call(f"""
            message: Car on the drive
            media:
              snapshot_url: {snapshot_url}
              crop: [100, 100, 140, 130]
        """)
        (push,) = calls(house, "mobile_app_alice_phone")
        image: str = push.data["data"]["image"]
        assert image != snapshot_url
        assert image.startswith("/supernotify/media/")
        with Image.open(io.BytesIO(await house.image_bytes(image))) as cropped:
            assert cropped.size == (320, 240)
    finally:
        house.cleanup()


async def test_single_media_mapping_still_one_image(hass: HomeAssistant, local_server: HTTPServer) -> None:
    """A mapping, as `media` always was, is the same as a list of one"""
    local_server.expect_request("/snapshot.jpg").respond_with_data(jpeg(RED), content_type="image/jpeg")
    snapshot_url = local_server.url_for("/snapshot.jpg")

    house = await media_list_house(hass)
    try:
        await house.call(f"""
            message: Car on the drive
            media:
              snapshot_url: {snapshot_url}
              desc: The drive
        """)
        (push,) = calls(house, "mobile_app_alice_phone")
        assert push.data["data"]["image"] == snapshot_url
        (mail,) = calls(house, "smtp")
        assert len(mail.data["data"]["images"]) == 1
        assert 'alt="The drive"' in mail.data["data"]["html"]
    finally:
        house.cleanup()
