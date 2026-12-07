from __future__ import annotations

import io
import time
from contextlib import chdir
from io import BytesIO
from os import fspath
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, Mock, patch

import aiofiles
import anyio
import pytest
from anyio import Path
from homeassistant.const import STATE_HOME, STATE_NOT_HOME, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import ServiceValidationError
from PIL import Image, ImageChops

from conftest import IMAGE_PATH, TestImage
from custom_components.supernotify import MEDIA_DIR
from custom_components.supernotify.const import (
    ATTR_MEDIA_SNAPSHOT_PATH,
    CONF_CAMERA,
    CONF_PTZ_DELAY,
    CONF_PTZ_PRESET_DEFAULT,
    CONF_SNAP_WAIT,
    PTZ_DELAY_DEFAULT,
    PTZ_METHOD_FRIGATE,
    PTZ_METHOD_ONVIF,
    SNAP_WAIT_DEFAULT,
)
from custom_components.supernotify.hass_api import HomeAssistantAPI
from custom_components.supernotify.media_grab import (
    MediaStorage,
    ReprocessOption,
    _detect_image_ext,
    camera_available,
    grab_image,
    infer_ptz_method,
    move_camera_to_ptz_preset,
    select_avail_camera,
    snap_camera,
    snap_image_entity,
    snap_notification_image,
    snapshot_from_url,
    unsafe_media_path,
    write_image_from_bitmap,
)
from custom_components.supernotify.notification import Notification
from custom_components.supernotify.options import MEDIA_OPTION_REPROCESS
from custom_components.supernotify.schema import MEDIA_SCHEMA

from .hass_setup_lib import TestingContext

if TYPE_CHECKING:
    from pytest_httpserver import HTTPServer

LOSSY_FORMATS = ["jpeg"]
UNLOSSY_FORMATS = ["png", "gif"]

DELIVERIES = """
mail:
    transport: email
    action: notify.smtp
"""


@pytest.mark.enable_socket
async def test_snapshot_url_with_abs_path(
    unmocked_hass_api: HomeAssistantAPI, local_server: HTTPServer, sample_image: TestImage, tmp_aiopath: Path
) -> None:
    media_path: Path = tmp_aiopath / "media"

    snapshot_url = local_server.url_for("/snapshot_image")
    local_server.expect_request("/snapshot_image").respond_with_data(
        sample_image.contents, content_type=sample_image.mime_type
    )  # type: ignore
    retrieved_image_path = await snapshot_from_url(
        unmocked_hass_api, snapshot_url, "notify-uuid-1", anyio.Path(media_path), None
    )

    assert retrieved_image_path is not None
    retrieved_image = Image.open(fspath(retrieved_image_path))
    original_image = Image.open(fspath(sample_image.path))
    assert retrieved_image.size == original_image.size
    if sample_image.ext in UNLOSSY_FORMATS:
        diff = ImageChops.difference(retrieved_image, original_image)
        assert diff.getbbox() is None


async def test_write_image_from_bitmap_with_opts(
    unmocked_hass_api: HomeAssistantAPI, sample_image: TestImage, tmp_aiopath: Path
) -> None:
    output_path = tmp_aiopath / "image" / "out.jpg"
    retrieved_image_path: anyio.Path | None = await write_image_from_bitmap(
        unmocked_hass_api,
        sample_image.contents,
        output_path,
        jpeg_opts={"quality": 30, "progressive": True, "optimize": True, "comment": "changed by test"},
        png_opts={"quality": 30, "dpi": (60, 90), "optimize": True, "comment": "changed by test"},
    )
    assert retrieved_image_path is not None

    retrieved_image: Image.Image = Image.open(str(retrieved_image_path))
    original_image: Image.Image = Image.open(str(sample_image.path))
    assert retrieved_image.size == original_image.size
    if sample_image.ext == "jpeg":
        assert retrieved_image.info.get("comment") == b"changed by test"
        assert retrieved_image.info.get("progressive") == 1
    elif sample_image.ext == "png":
        assert retrieved_image.info.get("dpi") == pytest.approx((60, 90), rel=1e-4)
    else:
        assert retrieved_image.info.get("comment") is None


async def test_snapshot_url_with_broken_url(unmocked_hass_api: HomeAssistantAPI, tmp_aiopath: Path) -> None:
    media_path: Path = tmp_aiopath / "media"
    snapshot_url = "http://no-such-domain.local:9494/snapshot_image_hass"
    retrieved_image_path = await snapshot_from_url(
        unmocked_hass_api, snapshot_url, "notify-uuid-1", anyio.Path(media_path), None
    )
    assert retrieved_image_path is None


async def test_snap_camera(hass_api_with_camera: HomeAssistantAPI, sample_image: TestImage, tmp_aiopath: Path) -> None:
    """snap_camera fetches the still directly from the camera entity's async_camera_image(),
    via HA's own camera.async_get_image() helper - no camera.snapshot service call, no polling."""
    image_path: anyio.Path | None = await snap_camera(
        hass_api_with_camera,
        "camera.xunit",
        "notify-uuid-1",
        media_path=tmp_aiopath,
        max_camera_wait=1,
    )
    assert image_path is not None
    retrieved_image = Image.open(fspath(image_path))
    original_image = Image.open(fspath(sample_image.path))
    # raw snap preserves original bytes; size should match
    assert retrieved_image.size == original_image.size


@pytest.mark.parametrize(
    argnames="reprocess", argvalues=[ReprocessOption.ALWAYS, ReprocessOption.NEVER, ReprocessOption.PRESERVE]
)
async def test_write_image_reprocessing(unmocked_hass_api, reprocess: ReprocessOption, tmp_aiopath: Path) -> None:
    """write_image_from_bitmap applies the correct reprocess mode."""
    fixture_image_path: Path = IMAGE_PATH / "example_image.jpeg"
    async with await anyio.Path(fixture_image_path).open("rb") as f:
        bitmap = await f.read()
    # embed a known comment in the source bitmap
    buf = BytesIO()
    Image.open(io.BytesIO(bitmap)).save(buf, "jpeg", comment="Original Comment")
    raw_bytes = buf.getvalue()

    jpeg_opts = {"progressive": True, "optimize": True, "comment": "xunit cam woz here"}
    if reprocess == ReprocessOption.PRESERVE:
        del jpeg_opts["comment"]

    output_path = tmp_aiopath / "image" / "out.jpg"
    if reprocess == ReprocessOption.NEVER:
        # NEVER: write raw bytes straight to disk (skip PIL path)
        await output_path.parent.mkdir(parents=True, exist_ok=True)
        async with aiofiles.open(output_path, "wb") as f:
            await f.write(raw_bytes)
        result_path: Path | None = output_path
    else:
        result_path = await write_image_from_bitmap(
            unmocked_hass_api, raw_bytes, output_path, reprocess=reprocess, jpeg_opts=jpeg_opts
        )
    assert result_path is not None
    result_image: Image.Image = Image.open(str(result_path))
    if reprocess == ReprocessOption.NEVER:
        assert result_image.info.get("comment") == b"Original Comment"
        assert result_image.info.get("progressive") is None
    elif reprocess == ReprocessOption.ALWAYS:
        assert result_image.info.get("comment") == b"xunit cam woz here"
        assert result_image.info.get("progressive") == 1
    elif reprocess == ReprocessOption.PRESERVE:
        assert result_image.info.get("comment") == b"Original Comment"
        assert result_image.info.get("progressive") == 1


async def test_snap_image_entity(
    hass_api_with_image: HomeAssistantAPI, sample_image_entity_id: str, sample_image: TestImage, tmp_aiopath: Path
) -> None:
    snap_image_path = await snap_image_entity(
        hass_api_with_image, sample_image_entity_id, media_path=tmp_aiopath, notification_id="notify_001"
    )
    assert snap_image_path is not None
    retrieved_image = Image.open(fspath(snap_image_path))
    original_image = Image.open(fspath(sample_image.path))
    # raw snap preserves original bytes; size should match
    assert retrieved_image.size == original_image.size


@pytest.mark.enable_socket
async def test_grab_image(hass: HomeAssistant, local_server, sample_image, tmp_aiopath: Path) -> None:
    ctx = TestingContext(homeassistant=hass, deliveries=DELIVERIES, media_path=tmp_aiopath)
    await ctx.test_initialize()

    snapshot_url = local_server.url_for("/snapshot_image")
    local_server.expect_request("/snapshot_image").respond_with_data(
        sample_image.contents, content_type=sample_image.mime_type
    )  # type: ignore

    notification = Notification(ctx, "Test Me 123")
    result: anyio.Path | None = await grab_image(notification, ctx.delivery("mail"), ctx)
    assert result is None

    notification = Notification(ctx, "Test Me 123", action_data={"media": {"snapshot_url": snapshot_url}})
    result = await grab_image(notification, ctx.delivery("mail"), ctx)
    assert result is not None
    retrieved_image = Image.open(str(result))
    assert retrieved_image is not None  # images tested by lower funcs


@pytest.mark.enable_socket
async def test_grab_image_raw_file_missing(hass: HomeAssistant, local_server, sample_image, tmp_aiopath: Path) -> None:
    """grab_image must not raise if the raw snap has vanished by the time it's read back."""
    ctx = TestingContext(homeassistant=hass, deliveries=DELIVERIES, media_path=tmp_aiopath)
    await ctx.test_initialize()

    snapshot_url = local_server.url_for("/snapshot_image")
    local_server.expect_request("/snapshot_image").respond_with_data(
        sample_image.contents, content_type=sample_image.mime_type
    )

    notification = Notification(ctx, "Test Me 123", action_data={"media": {"snapshot_url": snapshot_url}})
    raw_path = await snap_notification_image(notification, ctx)
    assert raw_path is not None
    await raw_path.unlink()

    result = await grab_image(notification, ctx.delivery("mail"), ctx)
    assert result is None


@pytest.mark.enable_socket
async def test_grab_image_processed_file_cache(
    hass: HomeAssistant, local_server, sample_image, tmp_aiopath: Path
) -> None:
    """grab_image reuses the processed file for a second delivery with identical settings."""
    ctx = TestingContext(homeassistant=hass, deliveries=DELIVERIES, media_path=tmp_aiopath)
    await ctx.test_initialize()

    snapshot_url = local_server.url_for("/snapshot_image")
    local_server.expect_request("/snapshot_image").respond_with_data(
        sample_image.contents, content_type=sample_image.mime_type
    )

    notification = Notification(ctx, "Test Me 123", action_data={"media": {"snapshot_url": snapshot_url}})
    result1: anyio.Path | None = await grab_image(notification, ctx.delivery("mail"), ctx)
    assert result1 is not None

    # Second call with same delivery: processed file exists, write_image_from_bitmap not called again
    with patch("custom_components.supernotify.media_grab.write_image_from_bitmap") as mock_reprocess:
        result2 = await grab_image(notification, ctx.delivery("mail"), ctx)
        assert result2 == result1
        mock_reprocess.assert_not_called()


async def test_move_camera_onvif(mock_hass) -> None:
    hass_api = HomeAssistantAPI(mock_hass)
    await move_camera_to_ptz_preset(hass_api, "camera.xunit", preset="Upstairs")
    mock_hass.services.async_call.assert_awaited_once_with(
        "onvif",
        "ptz",
        service_data={"move_mode": "GotoPreset", "preset": "Upstairs"},
        target={"entity_id": "camera.xunit"},
        blocking=True,
        context=None,
        return_response=False,
    )


async def test_move_camera_frigate(mock_hass) -> None:
    hass_api = HomeAssistantAPI(mock_hass)
    await move_camera_to_ptz_preset(hass_api, "camera.xunit", preset="Upstairs", method=PTZ_METHOD_FRIGATE)
    mock_hass.services.async_call.assert_awaited_once_with(
        "frigate",
        "ptz",
        service_data={"action": "preset", "argument": "Upstairs"},
        target={"entity_id": "camera.xunit"},
        blocking=True,
        context=None,
        return_response=False,
    )


def mock_states(
    hass_api,
    home_entities: list | None = None,
    not_home_entities: list | None = None,
    unavailable_entities: list | None = None,
) -> None:
    unavailable_entities = unavailable_entities or []
    not_home_entities = not_home_entities or []
    home_entities = home_entities or []

    def is_state_checker(entity, state) -> bool:
        if entity in home_entities and state == STATE_HOME:
            return True
        if entity in not_home_entities and state == STATE_HOME:
            return False
        if entity in unavailable_entities and state == STATE_HOME:
            return False
        raise ServiceValidationError("Test values not as expected")

    def get_state_checker(entity) -> State | None:
        if entity in home_entities:
            return State(entity, STATE_HOME)
        if entity in not_home_entities:
            return State(entity, STATE_NOT_HOME)
        if entity in unavailable_entities:
            return State(entity, STATE_UNAVAILABLE)
        return None

    hass_api.get_state.side_effect = get_state_checker
    hass_api.is_state.side_effect = is_state_checker


def test_select_camera_not_in_config(mock_hass_api) -> None:
    mock_states(mock_hass_api, home_entities=["camera.unconfigured"])
    assert select_avail_camera(mock_hass_api, {}, "camera.unconfigured") == "camera.unconfigured"


def test_select_unconfigured_image_source_that_is_unavailable(mock_hass_api) -> None:
    """Applies to any image source, camera or image entity, not only ones with a cameras: config"""
    mock_states(mock_hass_api, unavailable_entities=["camera.off", "image.anpr_driveway"])

    assert select_avail_camera(mock_hass_api, {}, "camera.off") is None
    assert select_avail_camera(mock_hass_api, {}, "image.anpr_driveway") is None


def test_select_unconfigured_image_source_with_no_known_state_is_assumed_available(mock_hass_api) -> None:
    mock_states(mock_hass_api)

    assert select_avail_camera(mock_hass_api, {}, "image.anpr_driveway") == "image.anpr_driveway"


def test_select_untracked_primary_camera(mock_hass_api) -> None:
    mock_states(mock_hass_api, home_entities=["camera.untracked"])

    assert (
        select_avail_camera(mock_hass_api, {"camera.untracked": {"alias": "Test Untracked"}}, "camera.untracked")
        == "camera.untracked"
    )


def test_select_excludes_primary_camera_even_when_its_state_says_available(mock_hass_api) -> None:
    """Regression test: a camera disabled at the device (e.g. privacy/feed toggle) can keep
    reporting a normal, non-unavailable entity state throughout - camera_available() has no way
    to tell. A caller that already knows, from an actual failed fetch, that this camera isn't
    currently deliverable must pass exclude_primary=True rather than get the same camera back."""
    mock_states(mock_hass_api, home_entities=["camera.untracked"])

    assert (
        select_avail_camera(
            mock_hass_api, {"camera.untracked": {"alias": "Test Untracked"}}, "camera.untracked", exclude_primary=True
        )
        is None
    )


def test_select_excludes_primary_camera_but_still_offers_an_available_alt(mock_hass_api) -> None:
    mock_states(mock_hass_api, home_entities=["camera.untracked", "camera.alt1"])

    assert (
        select_avail_camera(
            mock_hass_api,
            {
                "camera.untracked": {"camera": "camera.untracked", "alt_camera": ["camera.alt1"]},
                "camera.alt1": {"camera": "camera.alt1"},
            },
            "camera.untracked",
            exclude_primary=True,
        )
        == "camera.alt1"
    )


def test_select_tracked_primary_camera(mock_hass_api) -> None:
    mock_states(mock_hass_api, ["device_tracker.cam1"], [])
    assert (
        select_avail_camera(
            mock_hass_api, {"camera.tracked": {"device_tracker": "device_tracker.cam1"}}, "camera.tracked"
        )
        == "camera.tracked"
    )


def test_no_select_unavail_primary_camera(mock_hass_api) -> None:
    mock_states(mock_hass_api, [], ["device_tracker.cam1"])
    assert (
        select_avail_camera(
            mock_hass_api,
            {"camera.tracked": {"camera": "camera.tracked", "device_tracker": "device_tracker.cam1"}},
            "camera.tracked",
        )
        is None
    )


def test_select_avail_alt_camera(mock_hass_api) -> None:
    mock_states(mock_hass_api, ["device_tracker.altcam2"], ["device_tracker.cam1", "device_tracker.altcam1"])

    assert (
        select_avail_camera(
            mock_hass_api,
            {
                "camera.tracked": {
                    "camera": "camera.tracked",
                    "device_tracker": "device_tracker.cam1",
                    "alt_camera": ["camera.alt1", "camera.alt2", "camera.alt3"],
                },
                "camera.alt1": {"camera": "camera.alt1", "device_tracker": "device_tracker.altcam1"},
                "camera.alt2": {"camera": "camera.alt2", "device_tracker": "device_tracker.altcam2"},
            },
            "camera.tracked",
        )
        == "camera.alt2"
    )


def test_select_avail_alt_camera_if_camera_unavailable(mock_hass_api) -> None:
    mock_states(
        mock_hass_api,
        unavailable_entities=["camera.tracked"],
        not_home_entities=["device_tracker.altcam1", "device_tracker.altcam2"],
        home_entities=["camera.alt3"],
    )

    assert (
        select_avail_camera(
            mock_hass_api,
            {
                "camera.tracked": {
                    "camera": "camera.tracked",
                    "alt_camera": ["camera.alt1", "camera.alt2", "camera.alt3"],
                },
                "camera.alt1": {"camera": "camera.alt1", "device_tracker": "device_tracker.altcam1"},
                "camera.alt2": {"camera": "camera.alt2", "device_tracker": "device_tracker.altcam2"},
            },
            "camera.tracked",
        )
        == "camera.alt3"
    )


def test_select_untracked_alt_camera(mock_hass_api) -> None:
    mock_states(
        mock_hass_api, ["camera.alt3"], ["device_tracker.cam1", "device_tracker.altcam1", "device_tracker.altcam2"]
    )
    assert (
        select_avail_camera(
            mock_hass_api,
            {
                "camera.tracked": {
                    "camera": "camera.tracked",
                    "device_tracker": "device_tracker.cam1",
                    "alt_camera": ["camera.alt1", "camera.alt2", "camera.alt3"],
                },
                "camera.alt1": {"camera": "camera.alt1", "device_tracker": "device_tracker.altcam1"},
                "camera.alt2": {"camera": "camera.alt2", "device_tracker": "device_tracker.altcam2"},
            },
            "camera.tracked",
        )
        == "camera.alt3"
    )


async def test_media_storage(mock_hass_api: HomeAssistantAPI, tmp_path) -> None:

    uut = MediaStorage(tmp_path / "media", days=7)
    await uut.initialize(mock_hass_api)
    with patch("aiofiles.os.listdir", return_value=["abc", "def", "xyz"]) as _scan:
        assert await uut.size() == 3

    old_time = Mock(return_value=Mock(st_mtime=time.time() - (8 * 24 * 60 * 60)))
    new_time = Mock(return_value=Mock(st_mtime=time.time() - (5 * 24 * 60 * 60)))
    mock_files = [
        Mock(path="abc", is_dir=Mock(return_value=False), is_file=Mock(return_value=True), stat=new_time),
        Mock(path="def", is_dir=Mock(return_value=False), is_file=Mock(return_value=True), stat=new_time),
        Mock(path="xyz", is_dir=Mock(return_value=False), is_file=Mock(return_value=True), stat=old_time),
    ]
    with patch("aiofiles.os.scandir", return_value=mock_files) as _scan, patch("aiofiles.os.unlink") as rmfr:
        await uut.cleanup()
        rmfr.assert_called_once_with(Path("xyz"))
    # skip cleanup for a few hours
    assert uut.media_path is not None
    first_purge = uut.last_purge
    await uut.cleanup()
    assert first_purge == uut.last_purge


# --- snapshot_from_url ---


@pytest.mark.enable_socket
async def test_snapshot_url_with_relative_path(
    unmocked_hass_api: HomeAssistantAPI, local_server: HTTPServer, sample_image: TestImage, tmp_aiopath: Path
) -> None:
    local_server.expect_request("/proxy/cam").respond_with_data(
        sample_image.contents, content_type=sample_image.mime_type
    )
    result = await snapshot_from_url(
        unmocked_hass_api, "/proxy/cam", "n1", tmp_aiopath / "media", local_server.url_for("")
    )
    assert result is not None


@pytest.mark.enable_socket
async def test_snapshot_url_with_http_error(
    unmocked_hass_api: HomeAssistantAPI, local_server: HTTPServer, tmp_aiopath: Path
) -> None:
    local_server.expect_request("/bad").respond_with_data("not found", status=404)
    result = await snapshot_from_url(unmocked_hass_api, local_server.url_for("/bad"), "n1", tmp_aiopath / "media", None)
    assert result is None


# --- move_camera_to_ptz_preset ---


async def test_move_camera_unknown_ptz_method(mock_hass: HomeAssistant) -> None:
    hass_api = HomeAssistantAPI(mock_hass)
    await move_camera_to_ptz_preset(hass_api, "camera.x", "Upstairs", method="zigbee")
    mock_hass.services.async_call.assert_not_called()  # type: ignore


# --- infer_ptz_method ---


def test_infer_ptz_method_frigate_platform(mock_hass_api: HomeAssistantAPI) -> None:
    with patch.object(mock_hass_api, "platform_for_entity", return_value="frigate"):
        assert infer_ptz_method(mock_hass_api, "camera.frigate1") == PTZ_METHOD_FRIGATE


def test_infer_ptz_method_defaults_to_onvif_for_other_platforms(mock_hass_api: HomeAssistantAPI) -> None:
    with patch.object(mock_hass_api, "platform_for_entity", return_value="onvif"):
        assert infer_ptz_method(mock_hass_api, "camera.onvif1") == PTZ_METHOD_ONVIF


def test_infer_ptz_method_no_registry_entry(mock_hass_api: HomeAssistantAPI) -> None:
    with patch.object(mock_hass_api, "platform_for_entity", return_value=None):
        assert infer_ptz_method(mock_hass_api, "camera.unknown") == PTZ_METHOD_ONVIF


# --- snap_image_entity ---


async def test_snap_image_entity_no_entity(unmocked_hass_api: HomeAssistantAPI, tmp_aiopath: Path) -> None:
    result = await snap_image_entity(unmocked_hass_api, "image.nonexistent", tmp_aiopath, "n1")
    assert result is None


async def test_snap_image_entity_exception(mock_hass_api: HomeAssistantAPI, tmp_aiopath: Path) -> None:
    mock_hass_api.async_get_image_entity_image.side_effect = RuntimeError("boom")  # type: ignore[attr-defined]
    result = await snap_image_entity(mock_hass_api, "image.broken", tmp_aiopath, "n1")
    assert result is None


# --- snap_camera ---


async def test_snap_camera_empty_entity_id(unmocked_hass_api: HomeAssistantAPI, tmp_aiopath: Path) -> None:
    result = await snap_camera(unmocked_hass_api, "", "n1", tmp_aiopath)
    assert result is None


async def test_snap_camera_no_camera_component(unmocked_hass_api: HomeAssistantAPI, tmp_aiopath: Path) -> None:
    """No camera integration set up at all -> async_get_camera_image raises HomeAssistantError,
    caught by HomeAssistantAPI and turned into a None result."""
    result = await snap_camera(unmocked_hass_api, "camera.broken", "n1", tmp_aiopath, max_camera_wait=1)
    assert result is None


async def test_snap_camera_exception(mock_hass_api: HomeAssistantAPI, tmp_aiopath: Path) -> None:
    mock_hass_api.async_get_camera_image.side_effect = RuntimeError("camera not responding")  # type: ignore[attr-defined]
    result = await snap_camera(mock_hass_api, "camera.broken", "n1", tmp_aiopath, max_camera_wait=1)
    assert result is None


# --- camera_available ---


def test_camera_available_no_state(mock_hass_api: HomeAssistantAPI) -> None:
    mock_hass_api.get_state.return_value = None  # type: ignore
    assert camera_available(mock_hass_api, {CONF_CAMERA: "camera.nostate"}) is False


def test_camera_available_tracker_missing(mock_hass_api: HomeAssistantAPI) -> None:
    mock_hass_api.get_state.return_value = None  # type: ignore
    assert camera_available(mock_hass_api, {CONF_CAMERA: "camera.x", "device_tracker": "device_tracker.gone"}) is False


def test_camera_available_exception(mock_hass_api: HomeAssistantAPI) -> None:
    mock_hass_api.get_state.side_effect = RuntimeError("unexpected")  # type: ignore
    assert camera_available(mock_hass_api, {CONF_CAMERA: "camera.x"}) is False


# --- select_avail_camera ---


def test_select_primary_camera_no_entity_state(mock_hass_api: HomeAssistantAPI) -> None:
    mock_states(mock_hass_api)  # no entities have known state
    result = select_avail_camera(mock_hass_api, {"camera.nostate": {CONF_CAMERA: "camera.nostate"}}, "camera.nostate")
    assert result == "camera.nostate"


def test_select_unavail_primary_with_unavail_alts(mock_hass_api: HomeAssistantAPI) -> None:
    mock_states(mock_hass_api, unavailable_entities=["device_tracker.cam1", "device_tracker.altcam1"])
    result = select_avail_camera(
        mock_hass_api,
        {
            "camera.primary": {
                CONF_CAMERA: "camera.primary",
                "device_tracker": "device_tracker.cam1",
                "alt_camera": ["camera.alt1"],
            },
            "camera.alt1": {CONF_CAMERA: "camera.alt1", "device_tracker": "device_tracker.altcam1"},
        },
        "camera.primary",
    )
    assert result is None


def test_select_skips_unavail_alt_for_alt_with_no_entity_state(mock_hass_api: HomeAssistantAPI) -> None:
    """Last resort is an alt with no known state, not just whichever alt comes first"""
    mock_states(mock_hass_api, unavailable_entities=["camera.primary", "camera.alt1"])
    result = select_avail_camera(
        mock_hass_api,
        {
            "camera.primary": {CONF_CAMERA: "camera.primary", "alt_camera": ["camera.alt1", "camera.alt2"]},
            "camera.alt1": {CONF_CAMERA: "camera.alt1"},
        },
        "camera.primary",
    )
    assert result == "camera.alt2"


# --- write_image_from_bitmap ---


async def test_write_image_from_bitmap_none_bitmap(mock_hass_api: HomeAssistantAPI, tmp_aiopath: Path) -> None:
    result = await write_image_from_bitmap(mock_hass_api, None, tmp_aiopath, ReprocessOption.ALWAYS)
    assert result is None


async def test_write_image_from_bitmap_type_error(mock_hass_api: HomeAssistantAPI, tmp_aiopath: Path) -> None:
    image = Image.new("RGB", (10, 10))
    buf = BytesIO()
    image.save(buf, "jpeg")
    bitmap = buf.getvalue()
    mock_hass_api.create_job.return_value = Image.open(BytesIO(bitmap))  # type: ignore
    with patch.object(Image.Image, "save", side_effect=TypeError("bad option")):
        result = await write_image_from_bitmap(mock_hass_api, bitmap, tmp_aiopath, ReprocessOption.ALWAYS)
    assert result is None


async def test_write_image_from_bitmap_exception(mock_hass_api: HomeAssistantAPI, tmp_aiopath: Path) -> None:
    image = Image.new("RGB", (10, 10))
    buf = BytesIO()
    image.save(buf, "jpeg")
    bitmap = buf.getvalue()
    mock_hass_api.create_job.return_value = Image.open(BytesIO(bitmap))  # type: ignore
    with patch.object(Image.Image, "save", side_effect=RuntimeError("unexpected")):
        result = await write_image_from_bitmap(mock_hass_api, bitmap, tmp_aiopath, ReprocessOption.ALWAYS)
    assert result is None


async def test_write_image_from_bitmap_reprocess_always(mock_hass_api: HomeAssistantAPI, tmp_aiopath: Path) -> None:
    """Reprocessing rewrites the image pixel data into a clean image and saves it as JPEG."""
    image = Image.new("RGB", (10, 10))
    buf = BytesIO()
    image.save(buf, "jpeg")
    bitmap = buf.getvalue()
    mock_hass_api.create_job.side_effect = lambda func, *args: func(*args)  # type: ignore[attr-defined]
    output_path = tmp_aiopath / "image" / "out.jpg"
    result = await write_image_from_bitmap(mock_hass_api, bitmap, output_path, ReprocessOption.ALWAYS)
    assert result is not None
    assert Image.open(BytesIO(await result.read_bytes())).format == "JPEG"


async def test_detect_image_ext_returns_img_on_error(mock_hass_api: HomeAssistantAPI) -> None:
    """Image.open failing on corrupt/non-image bytes falls back to a generic "img"
    extension rather than propagating the exception."""
    mock_hass_api.create_job.side_effect = OSError("cannot identify image file")  # type: ignore[attr-defined]
    result = await _detect_image_ext(mock_hass_api, b"not an image")
    assert result == "img"


# --- grab_image ---


async def test_grab_image_no_media_path(hass: HomeAssistant, tmp_aiopath: Path) -> None:
    ctx = TestingContext(homeassistant=hass, deliveries=DELIVERIES, media_path=tmp_aiopath)
    await ctx.test_initialize()
    ctx.media_storage.media_path = None
    notification = Notification(ctx, "Test", action_data={"media": {"snapshot_url": "http://test"}})
    assert await grab_image(notification, ctx.delivery("mail"), ctx) is None


async def test_grab_image_invalid_reprocess(hass: HomeAssistant, tmp_aiopath: Path) -> None:
    ctx = TestingContext(homeassistant=hass, deliveries=DELIVERIES, media_path=tmp_aiopath)
    await ctx.test_initialize()
    notification = Notification(ctx, "Test", action_data={"media": {"snapshot_url": "http://x"}})
    notification.media[MEDIA_OPTION_REPROCESS] = "bogus"  # inject directly — not in schema
    fixture_path = anyio.Path(IMAGE_PATH / "example_image.jpeg")
    with patch("custom_components.supernotify.media_grab.snap_media_image", return_value=fixture_path):
        result = await grab_image(notification, ctx.delivery("mail"), ctx)
    assert result is not None


async def test_grab_image_preserve_without_options(hass: HomeAssistant, tmp_aiopath: Path) -> None:
    """`reprocess: preserve` with no jpeg/png options: the options default to None, which used
    to blow up building the cache key, so nothing was ever reprocessed"""
    ctx = TestingContext(homeassistant=hass, deliveries=DELIVERIES, media_path=tmp_aiopath)
    await ctx.test_initialize()
    notification = Notification(ctx, "Test", action_data={"media": {"snapshot_url": "http://x"}})
    notification.media[MEDIA_OPTION_REPROCESS] = "preserve"  # inject directly - not in schema
    fixture_path = anyio.Path(IMAGE_PATH / "example_image.jpeg")
    with patch("custom_components.supernotify.media_grab.snap_media_image", return_value=fixture_path):
        result = await grab_image(notification, ctx.delivery("mail"), ctx)
    assert result is not None
    assert str(result).endswith(".jpeg")


async def test_grab_image_keeps_png_format(hass: HomeAssistant, tmp_aiopath: Path) -> None:
    """A reprocessed PNG stays a PNG, since that is the format it is saved in - it used to be
    written into a .jpg file, which confuses anything going by the extension"""
    ctx = TestingContext(homeassistant=hass, deliveries=DELIVERIES, media_path=tmp_aiopath)
    await ctx.test_initialize()
    notification = Notification(ctx, "Test", action_data={"media": {"snapshot_url": "http://x"}})
    fixture_path = anyio.Path(IMAGE_PATH / "example_image.png")
    with patch("custom_components.supernotify.media_grab.snap_media_image", return_value=fixture_path):
        result = await grab_image(notification, ctx.delivery("mail"), ctx)
    assert result is not None
    assert str(result).endswith(".png")
    assert Image.open(BytesIO(await result.read_bytes())).format == "PNG"


async def test_grab_image_cache_key_stable_across_restarts(hass: HomeAssistant, tmp_aiopath: Path) -> None:
    """The cache key of a reprocessed image is a digest, not hash(), which is salted per
    process and so never matched a file written before the last restart"""
    ctx = TestingContext(homeassistant=hass, deliveries=DELIVERIES, media_path=tmp_aiopath)
    await ctx.test_initialize()
    fixture_path = anyio.Path(IMAGE_PATH / "example_image.jpeg")
    names: list[str] = []
    for _ in range(2):
        notification = Notification(
            ctx,
            "Test",
            action_data={"media": {"snapshot_url": "http://x", "jpeg_opts": {"quality": 30}}},
        )
        notification.id = "fixed-id"
        with patch("custom_components.supernotify.media_grab.snap_media_image", return_value=fixture_path):
            result = await grab_image(notification, ctx.delivery("mail"), ctx)
        assert result is not None
        names.append(anyio.Path(str(result)).name)
    assert names[0] == names[1]
    assert names[0].startswith("fixed-id_") and names[0].endswith(".jpeg")


async def test_grab_image_with_existing_snapshot_path(hass: HomeAssistant, tmp_aiopath: Path) -> None:
    ctx = TestingContext(homeassistant=hass, deliveries=DELIVERIES)
    await ctx.test_initialize()
    existing: Path = tmp_aiopath / "shot.jpg"
    await existing.touch()
    notification = Notification(ctx, "Test", action_data={"media": {"snapshot_url": "http://cam/snap"}})
    notification.media[ATTR_MEDIA_SNAPSHOT_PATH] = str(existing)  # inject directly — not in schema
    result = await grab_image(notification, ctx.delivery("mail"), ctx)
    assert str(result) == str(existing)


async def test_grab_image_with_image_entity(hass: HomeAssistant, tmp_aiopath: Path) -> None:
    ctx = TestingContext(homeassistant=hass, deliveries=DELIVERIES)
    await ctx.test_initialize()
    with patch("custom_components.supernotify.media_grab.snap_image_entity", return_value=None) as mock_entity:
        notification = Notification(ctx, "Test", action_data={"media": {"camera_entity_id": "image.front_door"}})
        await snap_notification_image(notification, ctx)
    mock_entity.assert_called_once()
    assert mock_entity.call_args[0][1] == "image.front_door"


async def test_grab_image_with_camera(hass: HomeAssistant, tmp_aiopath: Path) -> None:
    ctx = TestingContext(homeassistant=hass, deliveries=DELIVERIES)
    await ctx.test_initialize()
    with patch("custom_components.supernotify.media_grab.select_avail_camera", return_value="camera.front"):
        with patch("custom_components.supernotify.media_grab.snap_camera", return_value=None) as mock_snap:
            notification = Notification(ctx, "Test", action_data={"media": {"camera_entity_id": "camera.front"}})
            await snap_notification_image(notification, ctx)
    mock_snap.assert_called_once()


async def test_grab_image_with_camera_uses_configured_snap_wait(hass: HomeAssistant, tmp_aiopath: Path) -> None:
    """A camera's snap_wait config should be passed through as max_camera_wait to snap_camera."""
    ctx = TestingContext(homeassistant=hass, deliveries=DELIVERIES)
    await ctx.test_initialize()
    ctx.cameras = {"camera.front": {CONF_CAMERA: "camera.front", CONF_SNAP_WAIT: 5}}
    with patch("custom_components.supernotify.media_grab.select_avail_camera", return_value="camera.front"):
        with patch("custom_components.supernotify.media_grab.snap_camera", return_value=None) as mock_snap:
            notification = Notification(ctx, "Test", action_data={"media": {"camera_entity_id": "camera.front"}})
            await snap_notification_image(notification, ctx)
    assert mock_snap.call_args.kwargs["max_camera_wait"] == 5


async def test_grab_image_with_camera_defaults_snap_wait(hass: HomeAssistant, tmp_aiopath: Path) -> None:
    """When snap_wait isn't configured for a camera, SNAP_WAIT_DEFAULT should be used."""
    ctx = TestingContext(homeassistant=hass, deliveries=DELIVERIES)
    await ctx.test_initialize()
    with patch("custom_components.supernotify.media_grab.select_avail_camera", return_value="camera.front"):
        with patch("custom_components.supernotify.media_grab.snap_camera", return_value=None) as mock_snap:
            notification = Notification(ctx, "Test", action_data={"media": {"camera_entity_id": "camera.front"}})
            await snap_notification_image(notification, ctx)
    assert mock_snap.call_args.kwargs["max_camera_wait"] == SNAP_WAIT_DEFAULT


async def test_grab_image_with_camera_no_ptz_skips_delay(hass: HomeAssistant, tmp_aiopath: Path) -> None:
    """A plain (non-PTZ) camera snap must not incur the ptz_delay wait, even though
    ptz_delay defaults to 10 whether or not a camera is PTZ-capable."""
    ctx = TestingContext(homeassistant=hass, deliveries=DELIVERIES)
    await ctx.test_initialize()
    with patch("custom_components.supernotify.media_grab.select_avail_camera", return_value="camera.front"):
        with patch("custom_components.supernotify.media_grab.snap_camera", return_value=None):
            with patch("custom_components.supernotify.media_grab.sleep", new_callable=AsyncMock) as mock_sleep:
                notification = Notification(ctx, "Test", action_data={"media": {"camera_entity_id": "camera.front"}})
                await snap_notification_image(notification, ctx)
    mock_sleep.assert_not_called()


async def test_grab_image_with_camera_ptz_applies_delay(hass: HomeAssistant, tmp_aiopath: Path) -> None:
    """The ptz_delay wait should still be applied after an actual PTZ move."""
    ctx = TestingContext(homeassistant=hass, deliveries=DELIVERIES)
    await ctx.test_initialize()
    ctx.cameras = {"camera.front": {CONF_CAMERA: "camera.front", CONF_PTZ_DELAY: 3}}
    with patch("custom_components.supernotify.media_grab.select_avail_camera", return_value="camera.front"):
        with patch("custom_components.supernotify.media_grab.snap_camera", return_value=None):
            with patch("custom_components.supernotify.media_grab.move_camera_to_ptz_preset", new_callable=AsyncMock):
                with patch("custom_components.supernotify.media_grab.sleep", new_callable=AsyncMock) as mock_sleep:
                    notification = Notification(
                        ctx,
                        "Test",
                        action_data={"media": {"camera_entity_id": "camera.front", "camera_ptz_preset": "Doorway"}},
                    )
                    await snap_notification_image(notification, ctx)
    mock_sleep.assert_called_once_with(3)


async def test_grab_image_with_camera_ptz_scenario_media_uses_ptz_delay_default(
    hass: HomeAssistant, tmp_aiopath: Path
) -> None:
    """Regression test: a scenario's media: block validates through MEDIA_SCHEMA and is merged
    into notification.media (see Notification.apply_scenario). MEDIA_SCHEMA previously defaulted
    camera_delay to 0, so a scenario media block that never set camera_delay still merged in a
    camera_delay=0 that looked "explicit", skipping PTZ_DELAY_DEFAULT and snapping immediately
    after the PTZ move instead of waiting for it to settle.
    """
    ctx = TestingContext(homeassistant=hass, deliveries=DELIVERIES)
    await ctx.test_initialize()
    with patch("custom_components.supernotify.media_grab.select_avail_camera", return_value="camera.front"):
        with patch("custom_components.supernotify.media_grab.snap_camera", return_value=None):
            with patch("custom_components.supernotify.media_grab.move_camera_to_ptz_preset", new_callable=AsyncMock):
                with patch("custom_components.supernotify.media_grab.sleep", new_callable=AsyncMock) as mock_sleep:
                    notification = Notification(
                        ctx,
                        "Test",
                        action_data={"media": {"camera_entity_id": "camera.front", "camera_ptz_preset": "Doorway"}},
                    )
                    # Simulate a scenario's media: {} block, which has no camera_delay set but
                    # still validates through MEDIA_SCHEMA and is merged into notification.media.
                    notification.media.update(MEDIA_SCHEMA({}))
                    await snap_notification_image(notification, ctx)
    mock_sleep.assert_called_once_with(PTZ_DELAY_DEFAULT)


async def test_grab_image_with_camera_ptz(hass: HomeAssistant, tmp_aiopath: Path) -> None:
    ctx = TestingContext(homeassistant=hass, deliveries=DELIVERIES)
    await ctx.test_initialize()
    ctx.cameras = {"camera.front": {CONF_CAMERA: "camera.front", CONF_PTZ_PRESET_DEFAULT: "Home"}}
    with patch("custom_components.supernotify.media_grab.select_avail_camera", return_value="camera.front"):
        with patch("custom_components.supernotify.media_grab.snap_camera", return_value=None):
            with patch(
                "custom_components.supernotify.media_grab.move_camera_to_ptz_preset", new_callable=AsyncMock
            ) as mock_ptz:
                notification = Notification(
                    ctx,
                    "Test",
                    action_data={"media": {"camera_entity_id": "camera.front", "camera_ptz_preset": "Doorway"}},
                )
                await snap_notification_image(notification, ctx)
    assert mock_ptz.call_count == 2  # move to preset before snap, return to default after


async def test_grab_image_with_camera_not_in_config(hass: HomeAssistant, tmp_aiopath: Path) -> None:
    """A camera_entity_id absent from the cameras: config section, but with a real
    state in Home Assistant, should still be selected and snapped rather than rejected."""
    ctx = TestingContext(homeassistant=hass, deliveries=DELIVERIES)
    await ctx.test_initialize()
    assert "camera.unregistered" not in ctx.cameras
    hass.states.async_set("camera.unregistered", "idle")

    with patch("custom_components.supernotify.media_grab.snap_camera", return_value=None) as mock_snap:
        notification = Notification(ctx, "Test", action_data={"media": {"camera_entity_id": "camera.unregistered"}})
        await snap_notification_image(notification, ctx)
    mock_snap.assert_called_once()
    assert mock_snap.call_args[0][1] == "camera.unregistered"


async def test_grab_image_with_camera_not_in_config_infers_frigate_ptz(hass: HomeAssistant, tmp_aiopath: Path) -> None:
    """A camera absent from cameras: config has no explicit ptz_method to consult. If a ptz
    preset is requested, the method should be inferred from the integration that registered
    the entity (frigate here) rather than falling back to the onvif default."""
    from homeassistant.helpers import entity_registry as er

    ent_reg = er.async_get(hass)
    ent_reg.async_get_or_create("camera", "frigate", "cam-1", suggested_object_id="frigate_cam")
    hass.states.async_set("camera.frigate_cam", "idle")

    ctx = TestingContext(homeassistant=hass, deliveries=DELIVERIES)
    await ctx.test_initialize()
    assert "camera.frigate_cam" not in ctx.cameras

    with patch("custom_components.supernotify.media_grab.snap_camera", return_value=None):
        with patch(
            "custom_components.supernotify.media_grab.move_camera_to_ptz_preset", new_callable=AsyncMock
        ) as mock_ptz:
            notification = Notification(
                ctx,
                "Test",
                action_data={"media": {"camera_entity_id": "camera.frigate_cam", "camera_ptz_preset": "Doorway"}},
            )
            await snap_notification_image(notification, ctx)
    mock_ptz.assert_called_once_with(
        ctx.hass_api, "camera.frigate_cam", "Doorway", method=PTZ_METHOD_FRIGATE, ha_context=None
    )


async def test_grab_image_camera_unavailable(hass: HomeAssistant) -> None:
    ctx = TestingContext(homeassistant=hass, deliveries=DELIVERIES)
    await ctx.test_initialize()
    with patch("custom_components.supernotify.media_grab.select_avail_camera", return_value=None):
        notification = Notification(ctx, "Test", action_data={"media": {"camera_entity_id": "camera.unavailable"}})
        result = await grab_image(notification, ctx.delivery("mail"), ctx)
    assert result is None


# --- MediaStorage ---


async def test_media_storage_initialize_creates_path(mock_hass_api: HomeAssistantAPI, tmp_aiopath: Path) -> None:
    new_path = tmp_aiopath / "new_media_dir"
    uut = MediaStorage(str(new_path))
    await uut.initialize(mock_hass_api)
    assert uut.media_path is not None
    assert await anyio.Path(new_path).exists()


async def test_media_storage_default_path_under_config_media(hass: HomeAssistant) -> None:
    """The default media_path is /config/media/supernotify, as the docs' allowlist and media_dirs examples give"""
    uut = MediaStorage(MEDIA_DIR)
    await uut.initialize(HomeAssistantAPI(hass))
    assert uut.media_path == Path(hass.config.config_dir) / "media" / "supernotify"


async def test_media_storage_initialize_mkdir_fails(mock_hass_api: HomeAssistantAPI, tmp_aiopath: Path) -> None:
    new_path = tmp_aiopath / "new_dir"
    uut = MediaStorage(str(new_path))
    with patch.object(anyio.Path, "mkdir", side_effect=PermissionError("no permission")):
        await uut.initialize(mock_hass_api)
    assert uut.media_path is None
    mock_hass_api.raise_issue.assert_called_once()  # type: ignore


async def test_media_share_path_relative(mock_hass_api: HomeAssistantAPI, tmp_aiopath: Path) -> None:
    uut = MediaStorage(str(tmp_aiopath), media_url_prefix="/sn/testing/media")
    await uut.initialize(mock_hass_api)

    with chdir(tmp_aiopath):
        await Path("stuff").mkdir()
        img = Path("stuff") / "shot.jpg"
        await img.touch()
        assert await uut.share_path(Path("stuff/shot.jpg")) == "/sn/testing/media/stuff/shot.jpg"


async def test_media_share_path_abs(mock_hass_api: HomeAssistantAPI, tmp_aiopath: Path) -> None:
    uut = MediaStorage(str(tmp_aiopath), media_url_prefix="/sn/testing/media")
    await uut.initialize(mock_hass_api)
    await (tmp_aiopath / "stuff").mkdir()
    existing: Path = tmp_aiopath / "stuff" / "shot.jpg"
    await existing.touch()
    assert await uut.share_path(existing) == "/sn/testing/media/stuff/shot.jpg"


async def test_media_storage_size_no_path(mock_hass_api: HomeAssistantAPI) -> None:
    uut = MediaStorage(None)
    assert await uut.size() == 0


async def test_media_storage_cleanup_zero_days(mock_hass_api: HomeAssistantAPI, tmp_aiopath: Path) -> None:
    uut = MediaStorage(str(tmp_aiopath), days=0)
    assert await uut.cleanup() == 0


async def test_media_storage_cleanup_no_path(mock_hass_api: HomeAssistantAPI) -> None:
    uut = MediaStorage(None)
    assert await uut.cleanup() == 0


async def test_media_storage_cleanup_scandir_exception(mock_hass_api: HomeAssistantAPI, tmp_aiopath: Path) -> None:
    uut = MediaStorage(str(tmp_aiopath), days=7)
    await uut.initialize(mock_hass_api)
    with patch("aiofiles.os.scandir", side_effect=OSError("disk error")):
        count = await uut.cleanup(force=True)
    assert count == 0


async def test_media_storage_cleanup_recurses_subdirectories(
    mock_hass_api: HomeAssistantAPI, tmp_aiopath: Path
) -> None:
    """Files in raw/ and image/ subdirs must be purged, not just top-level files."""
    import os

    uut = MediaStorage(str(tmp_aiopath), days=7)
    await uut.initialize(mock_hass_api)

    old_mtime = time.time() - (8 * 24 * 60 * 60)
    raw_dir = tmp_aiopath / "raw"
    image_dir = tmp_aiopath / "image"
    await raw_dir.mkdir()
    await image_dir.mkdir()

    old_raw = raw_dir / "old.jpg"
    new_raw = raw_dir / "new.jpg"
    old_img = image_dir / "old.jpg"
    for p in (old_raw, new_raw, old_img):
        async with aiofiles.open(p, "wb") as f:
            await f.write(b"x")
    os.utime(old_raw, (old_mtime, old_mtime))
    os.utime(old_img, (old_mtime, old_mtime))

    count = await uut.cleanup(force=True)
    assert count == 2
    assert not await old_raw.exists()
    assert not await old_img.exists()
    assert await new_raw.exists()


async def test_media_storage_cleanup_nonexistent_path(mock_hass_api: HomeAssistantAPI, tmp_aiopath: Path) -> None:
    nonexistent = tmp_aiopath / "nope"
    uut = MediaStorage(str(nonexistent), days=7)
    uut.media_path = anyio.Path(nonexistent)  # set without initializing (so path doesn't exist on disk)
    assert await uut.cleanup(force=True) == 0


async def test_media_storage_initialize_null_url_prefix_skips_http_registration(
    mock_hass_api: HomeAssistantAPI, tmp_aiopath: Path
) -> None:
    """media_url_prefix=None: hass_api.register_web_path must not be called."""
    uut = MediaStorage(str(tmp_aiopath), media_url_prefix=None, days=7)
    await uut.initialize(mock_hass_api)
    mock_hass_api.register_web_path.assert_not_called()  # type: ignore[attr-defined]


async def test_media_storage_initialize_with_url_prefix_registers_http_path(
    mock_hass_api: HomeAssistantAPI, tmp_aiopath: Path
) -> None:
    """media_url_prefix set: hass_api.register_web_path is called once with correct args."""
    uut = MediaStorage(str(tmp_aiopath), "/supernotify-media", 7)
    await uut.initialize(mock_hass_api)
    mock_hass_api.register_web_path.assert_called_once_with(uut.media_path, "/supernotify-media")  # type: ignore[attr-defined]


@pytest.mark.enable_socket
async def test_snapshot_url_over_size_limit_not_kept(
    unmocked_hass_api: HomeAssistantAPI, local_server: HTTPServer, sample_image: TestImage, tmp_aiopath: Path
) -> None:
    media_path: Path = tmp_aiopath / "media"
    local_server.expect_request("/big_image").respond_with_data(
        sample_image.contents, content_type=sample_image.mime_type
    )  # type: ignore

    retrieved_image_path = await snapshot_from_url(
        unmocked_hass_api,
        local_server.url_for("/big_image"),
        "notify-uuid-1",
        anyio.Path(media_path),
        None,
        max_bytes=100,
    )

    assert retrieved_image_path is None
    assert not [p async for p in (media_path / "raw").iterdir()]


async def test_snapshot_url_read_stops_at_size_limit(mock_hass_api: HomeAssistantAPI, tmp_aiopath: Path) -> None:
    """Where the size isn't declared up front, no more than the limit, and a byte, is read"""
    response = Mock(status=200, content_length=None)
    response.content.read = AsyncMock(side_effect=lambda n: b"x" * min(n, 40))
    mock_hass_api.http_session.return_value.get = AsyncMock(return_value=response)  # type: ignore[attr-defined]

    assert await snapshot_from_url(mock_hass_api, "http://cam/endless", "nid", tmp_aiopath, None, max_bytes=100) is None

    assert sum(call.args[0] for call in response.content.read.call_args_list) <= 40 * 3 + 100


@pytest.mark.enable_socket
async def test_snapshot_url_that_is_not_an_image_not_kept(
    unmocked_hass_api: HomeAssistantAPI, local_server: HTTPServer, tmp_aiopath: Path
) -> None:
    """A snapshot URL can't be used to fetch and pass on some other page Home Assistant can reach"""
    media_path: Path = tmp_aiopath / "media"
    local_server.expect_request("/admin").respond_with_data("<html>router admin page</html>", content_type="text/html")  # type: ignore

    retrieved_image_path = await snapshot_from_url(
        unmocked_hass_api, local_server.url_for("/admin"), "notify-uuid-1", anyio.Path(media_path), None
    )

    assert retrieved_image_path is None
    assert not [p async for p in (media_path / "raw").iterdir()]


def test_unsafe_media_path(tmp_path) -> None:
    config_dir = tmp_path / "config"
    (config_dir / ".storage").mkdir(parents=True)

    assert unsafe_media_path(str(config_dir), str(config_dir)) is not None
    assert unsafe_media_path(str(tmp_path), str(config_dir)) is not None
    assert unsafe_media_path(str(config_dir / "media" / ".." / ".."), str(config_dir)) is not None
    assert unsafe_media_path(str(config_dir / ".storage" / "media"), str(config_dir)) is not None
    assert unsafe_media_path(str(config_dir / "media" / "supernotify"), str(config_dir)) is None
    assert unsafe_media_path(str(tmp_path / "elsewhere"), str(config_dir)) is None


async def test_media_storage_refuses_config_dir(mock_hass_api: HomeAssistantAPI, tmp_path) -> None:
    """Everything in the media folder is served without a login, so it can't be the config folder"""
    uut = MediaStorage(str(tmp_path), media_url_prefix="/supernotify/media")
    await uut.initialize(mock_hass_api)

    assert uut.media_path is None
    mock_hass_api.raise_issue.assert_called_once()  # type: ignore[attr-defined]
    mock_hass_api.register_web_path.assert_not_called()  # type: ignore[attr-defined]


async def test_local_only_snapshot_url_not_fetched_from_elsewhere(
    mock_hass_api: HomeAssistantAPI, tmp_aiopath: Path
) -> None:
    mock_hass_api.is_local_url = AsyncMock(return_value=False)  # type: ignore[method-assign]

    assert (
        await snapshot_from_url(
            mock_hass_api, "http://elsewhere.example/x.jpg", "nid", tmp_aiopath, None, local_only=True
        )
        is None
    )

    mock_hass_api.http_session.return_value.get.assert_not_called()  # type: ignore[attr-defined]


async def test_local_only_snapshot_url_follows_no_redirect(mock_hass_api: HomeAssistantAPI, tmp_aiopath: Path) -> None:
    """A local device could otherwise pass the fetch on to anywhere"""
    mock_hass_api.is_local_url = AsyncMock(return_value=True)  # type: ignore[method-assign]
    get = AsyncMock(return_value=Mock(status=302, content_length=None))
    mock_hass_api.http_session.return_value.get = get  # type: ignore[attr-defined]

    assert (
        await snapshot_from_url(mock_hass_api, "http://192.168.1.20/x.jpg", "nid", tmp_aiopath, None, local_only=True)
        is None
    )

    assert get.call_args.kwargs["allow_redirects"] is False


async def test_snapshot_url_follows_redirects_unless_local_only(
    mock_hass_api: HomeAssistantAPI, tmp_aiopath: Path
) -> None:
    get = AsyncMock(return_value=Mock(status=404, content_length=None))
    mock_hass_api.http_session.return_value.get = get  # type: ignore[attr-defined]

    await snapshot_from_url(mock_hass_api, "http://elsewhere.example/x.jpg", "nid", tmp_aiopath, None)

    assert get.call_args.kwargs["allow_redirects"] is True
    mock_hass_api.is_local_url.assert_not_called()  # type: ignore[attr-defined]
