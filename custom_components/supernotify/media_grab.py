from __future__ import annotations

import datetime as dt
import hashlib
import io
import json
import logging
import os.path
from asyncio import sleep
from dataclasses import dataclass
from enum import StrEnum, auto
from http import HTTPStatus
from io import BytesIO
from typing import TYPE_CHECKING, Any, cast

import aiofiles
import aiofiles.os
import homeassistant.components.camera as ha_camera
import homeassistant.components.image as ha_image
import homeassistant.util.dt as dt_util
from aiohttp import ClientResponse, ClientSession, ClientTimeout
from anyio import Path, to_thread
from homeassistant.const import CONF_URL, STATE_HOME, STATE_UNAVAILABLE
from PIL import Image

from custom_components.supernotify.const import (
    ATTR_JPEG_OPTS,
    ATTR_MEDIA_CAMERA_DELAY,
    ATTR_MEDIA_CAMERA_ENTITY_ID,
    ATTR_MEDIA_CAMERA_PTZ_PRESET,
    ATTR_MEDIA_CROP,
    ATTR_MEDIA_DESC,
    ATTR_MEDIA_HELP_URL,
    ATTR_MEDIA_SNAPSHOT_PATH,
    ATTR_MEDIA_SNAPSHOT_URL,
    ATTR_PNG_OPTS,
    CONF_ALT_CAMERA,
    CONF_CAMERA,
    CONF_DEVICE_TRACKER,
    CONF_OPTIONS,
    CONF_PTZ_CAMERA,
    CONF_PTZ_DELAY,
    CONF_PTZ_METHOD,
    CONF_PTZ_PRESET_DEFAULT,
    CONF_SNAP_WAIT,
    MEDIA_MAX_SIZE_DEFAULT,
    PLATFORM_FRIGATE,
    PTZ_DELAY_DEFAULT,
    PTZ_METHOD_FRIGATE,
    PTZ_METHOD_ONVIF,
    SNAP_WAIT_DEFAULT,
)
from custom_components.supernotify.options import MEDIA_OPTION_REPROCESS, OPTION_JPEG, OPTION_PNG

from .common import ensure_list, int_or_none

if TYPE_CHECKING:
    from homeassistant.core import Context as HAContext
    from homeassistant.core import State

    from .context import Context
    from .delivery import Delivery
    from .hass_api import HomeAssistantAPI
    from .notification import Notification

_LOGGER = logging.getLogger(__name__)


# the file extension where the format of an image can't be found
NOT_AN_IMAGE = "img"


class ReprocessOption(StrEnum):
    ALWAYS = auto()
    NEVER = auto()
    PRESERVE = auto()


async def snapshot_from_url(
    hass_api: HomeAssistantAPI,
    snapshot_url: str,
    notification_id: str,
    media_path: Path,
    hass_base_url: str | None,
    remote_timeout: int = 15,
    max_bytes: int = MEDIA_MAX_SIZE_DEFAULT * 1024 * 1024,
    local_only: bool = False,
    failures: list[str] | None = None,
) -> Path | None:
    """Download a snapshot URL and save raw bytes. No reprocessing.

    Only an image is kept, and no more than `max_bytes` is read, since the URL comes with the
    notification and could be for anything Home Assistant can reach. With `local_only`, that is
    narrowed to Home Assistant itself and its own network, see HomeAssistantAPI.is_local_url(),
    and a redirect is not followed, as it could lead anywhere. Why it gave no image is added to
    `failures`, if given."""
    hass_base_url = hass_base_url or ""

    def failed(reason: str) -> None:
        _LOGGER.warning("SUPERNOTIFY No image from %s: %s", snapshot_url, reason)
        if failures is not None:
            failures.append(reason)

    try:
        raw_dir: Path = Path(media_path) / "raw"
        await raw_dir.mkdir(parents=True, exist_ok=True)

        image_url = snapshot_url if snapshot_url.startswith("http") else f"{hass_base_url}{snapshot_url}"
        if local_only and not await hass_api.is_local_url(image_url):
            failed("only local snapshot URLs are allowed")
            return None
        websession: ClientSession = hass_api.http_session()
        r: ClientResponse = await websession.get(
            image_url, timeout=ClientTimeout(total=remote_timeout), allow_redirects=not local_only
        )
        if r.status != HTTPStatus.OK:
            failed(f"HTTP {r.status}")
        elif r.content_length is not None and r.content_length > max_bytes:
            failed(f"{r.content_length} bytes is over the {max_bytes} byte limit")
        else:
            # one more than the limit, to tell a response that is over it from one that just fits
            bitmap: bytes | None = await _read_up_to(r, max_bytes + 1)
            if not bitmap:
                failed("nothing was returned")
            elif len(bitmap) > max_bytes:
                failed(f"it is over the {max_bytes} byte limit")
            else:
                ext = await _detect_image_ext(hass_api, bitmap)
                if ext == NOT_AN_IMAGE:
                    failed("it is not an image")
                    return None
                raw_path: Path = raw_dir / f"{notification_id}.{ext}"
                async with aiofiles.open(raw_path, "wb") as f:
                    await f.write(bitmap)
                _LOGGER.debug("SUPERNOTIFY Fetched raw image from %s to %s", image_url, raw_path)
                return raw_path
    except TimeoutError:
        failed("timed out")
    except Exception as e:
        _LOGGER.debug("SUPERNOTIFY Image snap fail", exc_info=True)
        failed(f"{type(e).__name__} {e}".strip())

    return None


async def _read_up_to(response: ClientResponse, limit: int) -> bytes:
    """The response body, read no further than `limit` bytes"""
    chunks: list[bytes] = []
    size: int = 0
    while size < limit:
        chunk: bytes = await response.content.read(limit - size)
        if not chunk:
            break
        chunks.append(chunk)
        size += len(chunk)
    return b"".join(chunks)


def unsafe_media_path(media_path: str, config_dir: str) -> str | None:
    """Why this folder can't be used for media, or None if it can.

    Everything in the media folder is served from the media URL prefix and removed by housekeeping
    once old, so it can't be, or hold, the Home Assistant config folder, or be within its `.storage`.
    Blocking, since it resolves links."""
    real_path: str = os.path.realpath(media_path)
    real_config: str = os.path.realpath(config_dir)
    if os.path.commonpath([real_path, real_config]) == real_path:
        return "contains the Home Assistant config folder"
    storage: str = os.path.join(real_config, ".storage")
    if os.path.commonpath([real_path, storage]) == storage:
        return "is within Home Assistant's own storage"
    return None


def infer_ptz_method(hass_api: HomeAssistantAPI, camera_entity_id: str) -> str:
    """Guess a PTZ method from the integration that owns the camera entity.

    Used only as a fallback for cameras with no entry in the cameras: config, where
    there's no explicit ptz_method to consult.
    """
    if hass_api.platform_for_entity(camera_entity_id) == PLATFORM_FRIGATE:
        return PTZ_METHOD_FRIGATE
    return PTZ_METHOD_ONVIF


async def move_camera_to_ptz_preset(
    hass_api: HomeAssistantAPI,
    camera_entity_id: str,
    preset: str | int,
    method: str = PTZ_METHOD_ONVIF,
    ha_context: HAContext | None = None,
) -> None:
    try:
        _LOGGER.info("SUPERNOTIFY Executing PTZ by %s to %s for %s", method, preset, camera_entity_id)
        if method == PTZ_METHOD_FRIGATE:
            await hass_api.call_service(
                "frigate",
                "ptz",
                service_data={"action": "preset", "argument": preset},
                target={"entity_id": camera_entity_id},
                return_response=False,
                blocking=True,
                context=ha_context,
            )

        elif method == PTZ_METHOD_ONVIF:
            await hass_api.call_service(
                "onvif",
                "ptz",
                service_data={"move_mode": "GotoPreset", "preset": preset},
                target={"entity_id": camera_entity_id},
                return_response=False,
                blocking=True,
                context=ha_context,
            )
        else:
            _LOGGER.warning("SUPERNOTIFY Unknown PTZ method %s", method)
    except Exception as e:
        _LOGGER.warning("SUPERNOTIFY Unable to move %s to ptz preset %s: %s", camera_entity_id, preset, e)


async def snap_image_entity(
    hass_api: HomeAssistantAPI, entity_id: str, media_path: Path, notification_id: str, max_image_wait: int = 30
) -> Path | None:
    """Read an image entity and save raw bytes. No reprocessing."""
    raw_path: Path | None = None
    try:
        image: ha_image.Image | None = await hass_api.async_get_image_entity_image(entity_id, timeout=max_image_wait)
        if image and image.content:
            raw_dir: Path = Path(media_path) / "raw"
            await raw_dir.mkdir(parents=True, exist_ok=True)
            ext: str = await _detect_image_ext(hass_api, image.content)
            raw_path = raw_dir / f"{notification_id}.{ext}"
            async with aiofiles.open(raw_path, "wb") as f:
                await f.write(image.content)
    except Exception as e:
        _LOGGER.warning("SUPERNOTIFY Unable to snap image %s: %s", entity_id, e)
    if raw_path is None:
        _LOGGER.warning("SUPERNOTIFY Unable to save from image entity %s", entity_id)
    return raw_path


async def snap_camera(
    hass_api: HomeAssistantAPI,
    camera_entity_id: str,
    notification_id: str,
    media_path: Path,
    max_camera_wait: int = 20,
) -> Path | None:
    """Snap a camera and save the raw image. No reprocessing.

    Fetches the still directly from the camera entity via HA's own camera component API,
    rather than triggering the camera.snapshot service and polling the filesystem for the
    resulting file to appear.
    """
    if not camera_entity_id:
        _LOGGER.warning("SUPERNOTIFY Empty camera entity id for snap")
        return None

    raw_path: Path | None = None
    try:
        image: ha_camera.Image | None = await hass_api.async_get_camera_image(camera_entity_id, timeout=max_camera_wait)
        if image and image.content:
            raw_dir: Path = Path(media_path) / "raw"
            await raw_dir.mkdir(parents=True, exist_ok=True)
            ext: str = await _detect_image_ext(hass_api, image.content)
            raw_path = raw_dir / f"{notification_id}.{ext}"
            async with aiofiles.open(raw_path, "wb") as f:
                await f.write(image.content)
    except Exception as e:
        _LOGGER.warning("Failed to snap avail camera %s: %s", camera_entity_id, e)
        raw_path = None

    return raw_path


def camera_available(hass_api: HomeAssistantAPI, camera_config: dict[str, Any], non_entity: bool = False) -> bool:
    state: State | None = None
    tracker_entity_id: str
    camera_entity_id: str = camera_config[CONF_CAMERA]
    try:
        if camera_config.get(CONF_DEVICE_TRACKER):
            tracker_entity_id = camera_config[CONF_DEVICE_TRACKER]
            state = hass_api.get_state(camera_config[CONF_DEVICE_TRACKER])
            if state and state.state == STATE_HOME:
                return True
            _LOGGER.debug(
                "SUPERNOTIFY Skipping camera %s tracker %s state %s", camera_entity_id, tracker_entity_id, state
            )
        else:
            tracker_entity_id = camera_entity_id
            state = hass_api.get_state(camera_entity_id)
            if state and state.state != STATE_UNAVAILABLE:
                return True
            if state is None and non_entity:
                return True
            _LOGGER.debug("SUPERNOTIFY Skipping camera %s with state %s", camera_entity_id, state)
        if state is None:
            if tracker_entity_id == camera_entity_id:
                _LOGGER.warning(
                    "SUPERNOTIFY Camera %s tracker %s has no entity state",
                    camera_entity_id,
                    tracker_entity_id,
                )
            else:
                _LOGGER.warning(
                    "SUPERNOTIFY Camera %s device_tracker %s seems missing",
                    camera_entity_id,
                    camera_config[CONF_DEVICE_TRACKER],
                )
        return False

    except Exception:
        _LOGGER.exception("SUPERNOTIFY Unable to determine camera state: %s", camera_config)
        return False


def select_avail_camera(
    hass_api: HomeAssistantAPI, cameras: dict[str, Any], camera_entity_id: str, exclude_primary: bool = False
) -> str | None:
    """exclude_primary skips re-offering camera_entity_id itself, for a *configured* camera
    (one with a `cameras:` entry - an unconfigured entity has no alternative to weigh it
    against, so it's unaffected). A configured camera's own availability check is state-based
    (see camera_available()) and can't detect one that's live-disabled at the device without
    that showing up as entity state - so a caller that already knows, from an actual failed
    fetch rather than just this heuristic, that camera_entity_id isn't currently deliverable
    (e.g. mobile_push falling back after grab_image() found nothing) should set this, or it'll
    just be handed the same unusable camera again.
    """
    avail_camera_entity_id: str | None = None

    preferred_cam = cameras.get(camera_entity_id)
    # test support FIXME
    if preferred_cam and CONF_CAMERA not in preferred_cam:
        preferred_cam[CONF_CAMERA] = camera_entity_id
    if preferred_cam is None:
        # no alternatives for an unconfigured entity, whether camera or image, so it's just
        # a matter of whether it's known to be unavailable - assume it's fine if it has no state
        if camera_available(hass_api, {CONF_CAMERA: camera_entity_id}, non_entity=True):
            return camera_entity_id
        return None
    if not exclude_primary and camera_available(hass_api, preferred_cam):
        return camera_entity_id

    alt_cams: list[dict[str, Any]] = [cameras[c] for c in preferred_cam.get(CONF_ALT_CAMERA, []) if c in cameras]
    alt_cams.extend(
        {CONF_CAMERA: entity_id} for entity_id in preferred_cam.get(CONF_ALT_CAMERA, []) if entity_id not in cameras
    )
    for alt_cam in alt_cams:
        if camera_available(hass_api, alt_cam):
            _LOGGER.info(
                "SUPERNOTIFY Selecting available camera %s rather than %s", alt_cam[CONF_CAMERA], camera_entity_id
            )
            selected: str = alt_cam[CONF_CAMERA]
            return selected

    if avail_camera_entity_id is None:
        _LOGGER.warning("SUPERNOTIFY %s not available, finding best alternative available", camera_entity_id)
        if not exclude_primary and camera_available(hass_api, preferred_cam, non_entity=True):
            _LOGGER.info("SUPERNOTIFY Selecting camera %s with no known entity", camera_entity_id)
            return camera_entity_id
        for alt_cam in alt_cams:
            if camera_available(hass_api, alt_cam, non_entity=True):
                _LOGGER.info(
                    "SUPERNOTIFY Selecting alt camera %s with no known entity for %s",
                    alt_cam[CONF_CAMERA],
                    camera_entity_id,
                )
                alt_selected: str = alt_cam[CONF_CAMERA]
                return alt_selected

    return None


async def _detect_image_ext(hass_api: HomeAssistantAPI, bitmap: bytes) -> str:
    """Detect image format from raw bytes, returning a file extension."""
    try:
        img = await hass_api.create_job(Image.open, io.BytesIO(bitmap))
        fmt = (img.format or "").lower()
        return "jpg" if fmt in ("jpg", "jpeg") else fmt or NOT_AN_IMAGE
    except Exception as e:
        _LOGGER.warning("SUPERNOTIFY unable to detect image, defaulting to 'img': %s", e)
        return NOT_AN_IMAGE


def snapshot_sources(snapshot_url: str | list[str | dict[str, Any]] | None) -> list[dict[str, Any]]:
    """`snapshot_url` as a list of `{url: ..., reprocess: ...}`, in the order to try them"""
    return [source if isinstance(source, dict) else {CONF_URL: source} for source in ensure_list(snapshot_url)]


def report_snapshot_failures(
    hass_api: HomeAssistantAPI, help_url: str | None, failures: list[str], raw_path: Path | None
) -> None:
    """A repair linking to `help_url` while none of the snapshot URLs gives an image, removed once one does

    One per `help_url`, since a setting that's wrong fails every notification it's used for."""
    if not help_url:
        return
    issue_id = f"snapshot_unavailable_{hashlib.sha256(help_url.encode()).hexdigest()[:16]}"
    if raw_path is not None:
        hass_api.delete_issue(issue_id)
    else:
        hass_api.raise_issue(
            issue_id, "snapshot_unavailable", {"failures": "\n".join(failures)}, learn_more_url=help_url
        )


@dataclass(frozen=True)
class ExtraImage:
    """The image of one of a notification's `media` items after the first, ready for a delivery"""

    path: Path
    desc: str | None = None


@dataclass
class SnappedImage:
    """One `media` item's image once snapped, kept on the notification for all its deliveries"""

    raw_path: Path | None = None
    # the `reprocess` given with the snapshot URL that gave the image, if any
    reprocess: str | None = None


# of the crop box's width and height, added on each side, so what's cropped to isn't right at the edge
CROP_MARGIN = 0.1
# pixels, a crop with a longer side than this is enlarged to it, so a small close-up can be made out
CROP_MIN_SIZE = 320


def crop_image(raw_path: str, crop: list[float], output_path: str) -> bool:
    """Write the part of the image in `crop`, `[x1, y1, x2, y2]` in its pixels, widened by CROP_MARGIN and
    enlarged to CROP_MIN_SIZE if smaller, in the image's own format. False, with nothing written, if
    `crop` has nothing of the image in it. Blocking, so run as a job."""
    with Image.open(raw_path) as img:
        x1, y1, x2, y2 = crop
        margin_x: float = (x2 - x1) * CROP_MARGIN
        margin_y: float = (y2 - y1) * CROP_MARGIN
        box: tuple[int, int, int, int] = (
            max(0, round(x1 - margin_x)),
            max(0, round(y1 - margin_y)),
            min(img.width, round(x2 + margin_x)),
            min(img.height, round(y2 + margin_y)),
        )
        if box[2] <= box[0] or box[3] <= box[1]:
            return False
        cropped: Image.Image = img.crop(box)
        longest: int = max(cropped.size)
        if longest < CROP_MIN_SIZE:
            scale: float = CROP_MIN_SIZE / longest
            cropped = cropped.resize(
                (round(cropped.width * scale), round(cropped.height * scale)), Image.Resampling.LANCZOS
            )
        os.makedirs(os.path.dirname(output_path), exist_ok=True)
        cropped.save(output_path, format=img.format)
    return True


async def _cropped(hass_api: HomeAssistantAPI, raw_path: Path, crop: list[float]) -> Path:
    """The raw image cropped, alongside it, or the whole of it where `crop` can't be applied"""
    cropped_path: Path = raw_path.with_name(f"{raw_path.stem}_crop{raw_path.suffix}")
    try:
        if await hass_api.create_job(crop_image, str(raw_path), crop, str(cropped_path)):
            return cropped_path
        _LOGGER.warning("SUPERNOTIFY Crop %s is outside image %s, using all of it", crop, raw_path.name)
    except Exception as e:
        _LOGGER.warning("SUPERNOTIFY Unable to crop image %s, using all of it: %s", raw_path.name, e)
    return raw_path


def _file_stem(notification: Notification, index: int) -> str:
    """The name of a `media` item's image files, the notification's id for the first item, as it
    always was, and with the item's place in the list for the rest"""
    return notification.id if index == 0 else f"{notification.id}_{index}"


async def snap_notification_image(
    notification: Notification, context: Context, ha_context: HAContext | None = None
) -> Path | None:
    """The notification's own image, from the first item of its `media`, see snap_media_image()"""
    return await snap_media_image(notification, 0, context, ha_context=ha_context)


async def snap_media_image(
    notification: Notification, index: int, context: Context, ha_context: HAContext | None = None
) -> Path | None:
    """Delivery-neutral image acquisition for the `media` item at `index`: URL fetch, then PTZ movement and
    camera snap, or image entity, cropped where the item has a `crop`.

    Caches the raw image path on the notification. Safe to call multiple times; subsequent calls
    return the cached path immediately.
    """
    snapped: SnappedImage = notification._snapped_images.setdefault(index, SnappedImage())
    if snapped.raw_path is not None:
        return snapped.raw_path

    media: dict[str, Any] = notification.media_item(index)
    if media.get(ATTR_MEDIA_SNAPSHOT_PATH) is not None:
        return Path(media[ATTR_MEDIA_SNAPSHOT_PATH])

    sources: list[dict[str, Any]] = (notification.snapshot_sources if index == 0 else []) or snapshot_sources(
        media.get(ATTR_MEDIA_SNAPSHOT_URL)
    )
    camera_entity_id = cast("str", media.get(ATTR_MEDIA_CAMERA_ENTITY_ID))
    media_path: Path | None = context.media_storage.media_path
    file_stem: str = _file_stem(notification, index)

    if not media_path or (not sources and not camera_entity_id):
        return None
    if not context.hass_api:
        return None

    raw_path: Path | None = None
    failures: list[str] = []
    for source in sources:
        url: str = source[CONF_URL]
        reasons: list[str] = []
        raw_path = await snapshot_from_url(
            context.hass_api,
            url,
            file_stem,
            media_path,
            context.hass_api.internal_url,
            max_bytes=context.media_storage.max_size * 1024 * 1024,
            local_only=context.media_storage.snapshot_url_local,
            failures=reasons,
        )
        if raw_path is not None:
            snapped.reprocess = source.get(MEDIA_OPTION_REPROCESS)
            if media.get(ATTR_MEDIA_SNAPSHOT_URL) != url:
                # deliveries that pass the URL on, rather than fetch it, get the one that worked
                media[ATTR_MEDIA_SNAPSHOT_URL] = url
            break
        failures.extend(f"- `{url}`: {reason}" for reason in reasons)
    if sources:
        report_snapshot_failures(context.hass_api, media.get(ATTR_MEDIA_HELP_URL), failures, raw_path)

    if raw_path is None and camera_entity_id:
        # the camera is the last resort, its live image not being the event a URL is for
        if camera_entity_id.startswith("image."):
            raw_path = await snap_image_entity(
                context.hass_api, camera_entity_id, media_path, file_stem, max_image_wait=SNAP_WAIT_DEFAULT
            )
        else:
            active_camera_entity_id = select_avail_camera(context.hass_api, context.cameras, camera_entity_id)
            if active_camera_entity_id:
                camera_config = context.cameras.get(active_camera_entity_id, {})
                camera_ptz_entity_id: str = camera_config.get(CONF_PTZ_CAMERA, active_camera_entity_id)
                camera_delay: int | None = int_or_none(media.get(ATTR_MEDIA_CAMERA_DELAY))
                camera_ptz_preset_default = camera_config.get(CONF_PTZ_PRESET_DEFAULT)
                camera_ptz_preset = media.get(ATTR_MEDIA_CAMERA_PTZ_PRESET)
                camera_ptz_method = camera_config.get(CONF_PTZ_METHOD)
                if camera_ptz_method is None:
                    camera_ptz_method = infer_ptz_method(context.hass_api, camera_ptz_entity_id)

                if camera_ptz_preset:
                    camera_delay = (
                        camera_delay
                        if camera_delay is not None
                        else camera_config.get(CONF_PTZ_DELAY, PTZ_DELAY_DEFAULT)
                    )
                    _LOGGER.debug(
                        "SUPERNOTIFY Moving camera %s, ptz %s->%s (%s), delay %s secs",
                        active_camera_entity_id,
                        camera_ptz_preset,
                        camera_ptz_preset_default,
                        camera_ptz_entity_id,
                        camera_delay,
                    )
                    await move_camera_to_ptz_preset(
                        context.hass_api,
                        camera_ptz_entity_id,
                        camera_ptz_preset,
                        method=camera_ptz_method,
                        ha_context=ha_context,
                    )
                if camera_delay:
                    # pause if there's a PTZ movement, or notification explicitly asked for `camera_delay`
                    _LOGGER.debug("SUPERNOTIFY Waiting %s secs before snapping", camera_delay)
                    await sleep(camera_delay)

                max_camera_wait: int = camera_config.get(CONF_SNAP_WAIT, SNAP_WAIT_DEFAULT)
                _LOGGER.debug(
                    "SUPERNOTIFY Snapping camera %s, max_wait: %s, to: %s",
                    active_camera_entity_id,
                    max_camera_wait,
                    media_path,
                )
                raw_path = await snap_camera(
                    context.hass_api,
                    active_camera_entity_id,
                    file_stem,
                    media_path=media_path,
                    max_camera_wait=max_camera_wait,
                )
                if camera_ptz_preset and camera_ptz_preset_default:
                    await move_camera_to_ptz_preset(
                        context.hass_api,
                        camera_ptz_entity_id,
                        camera_ptz_preset_default,
                        method=camera_ptz_method,
                        ha_context=ha_context,
                    )

    if raw_path is None:
        _LOGGER.warning("SUPERNOTIFY No media available to attach (%s,%s)", sources, camera_entity_id)
    elif media.get(ATTR_MEDIA_CROP):
        raw_path = await _cropped(context.hass_api, raw_path, media[ATTR_MEDIA_CROP])
    snapped.raw_path = raw_path
    return raw_path


async def grab_image(
    notification: Notification, delivery: Delivery, context: Context, ha_context: HAContext | None = None
) -> Path | None:
    """The notification's own image, from the first item of its `media`, see grab_media_image()"""
    return await grab_media_image(notification, 0, delivery, context, ha_context=ha_context)


async def grab_extra_images(
    notification: Notification, delivery: Delivery, context: Context, ha_context: HAContext | None = None
) -> list[ExtraImage]:
    """The images of the notification's `media` items after the first, in list order, each left out
    where it gives no image.

    One delivery at a time, so each is snapped once for all of them, and never alongside another
    of them, as two could be of the same camera at different PTZ presets."""
    images: list[ExtraImage] = []
    async with notification._extra_images_lock:
        for index, media in enumerate(notification.extra_media, start=1):
            image_path: Path | None = await grab_media_image(notification, index, delivery, context, ha_context)
            if image_path is not None:
                images.append(ExtraImage(path=image_path, desc=media.get(ATTR_MEDIA_DESC)))
    return images


async def grab_media_image(
    notification: Notification,
    index: int,
    delivery: Delivery,
    context: Context,
    ha_context: HAContext | None = None,
) -> Path | None:
    """Get a delivery-ready image for the `media` item at `index`, reprocessing the raw snap with
    delivery-specific settings.

    The raw snap is cached on the notification; reprocessed variants are cached by filename
    so multiple deliveries with the same settings share the processed file.

    Filename convention, where {stem} is the notification id for the first `media` item, and
    {nid}_{index} for the rest:
      raw/{stem}.{ext}                  — delivery-neutral camera output
      raw/{stem}_crop.{ext}             — cropped, where the item has a `crop`
      image/{stem}.jpg                  — default reprocessing (ALWAYS, no extra opts)
      image/{stem}_{hashed_opts}}.jpg   — delivery-specific opts or non-ALWAYS reprocess mode
    """
    media: dict[str, Any] = notification.media_item(index)
    if media.get(ATTR_MEDIA_SNAPSHOT_PATH) is not None:
        return Path(media[ATTR_MEDIA_SNAPSHOT_PATH])

    raw_path = await snap_media_image(notification, index, context, ha_context=ha_context)
    if raw_path is None:
        return None

    media_path: Path | None = context.media_storage.media_path
    if not media_path or not context.hass_api:
        return None

    delivery_config = notification.delivery_data(delivery)
    jpeg_opts = media.get(ATTR_JPEG_OPTS, delivery_config.get(CONF_OPTIONS, {}).get(OPTION_JPEG))
    png_opts = media.get(ATTR_PNG_OPTS, delivery_config.get(CONF_OPTIONS, {}).get(OPTION_PNG))
    # a `reprocess` given with the snapshot URL that worked comes first
    snapped: SnappedImage | None = notification._snapped_images.get(index)
    reprocess_option = (
        (snapped.reprocess if snapped else None)
        or media.get(MEDIA_OPTION_REPROCESS, delivery_config.get(CONF_OPTIONS, {}).get(MEDIA_OPTION_REPROCESS))
        or "always"
    )
    reprocess: ReprocessOption = ReprocessOption.ALWAYS
    try:
        reprocess = ReprocessOption(reprocess_option)
    except Exception:
        _LOGGER.warning("SUPERNOTIFY Invalid reprocess option: %s", reprocess_option)

    if reprocess == ReprocessOption.NEVER:
        return raw_path

    raw_ext = raw_path.suffix.lstrip(".").lower()
    # `jpeg_opts`/`png_opts` are None when not configured, and the reprocessed image keeps the
    # format of the original, since that is what `write_image_from_bitmap` saves
    relevant_opts: dict[str, Any] = (
        (jpeg_opts or {}) if raw_ext in ("jpg", "jpeg") else (png_opts or {}) if raw_ext == "png" else {}
    )
    processed_ext = raw_ext or "jpg"
    is_default = not relevant_opts and reprocess == ReprocessOption.ALWAYS
    if is_default:
        processed_name = f"{_file_stem(notification, index)}.{processed_ext}"
    else:
        # a stable digest, unlike hash(), which is salted per process and so never matched an
        # image reprocessed before the last restart
        key = hashlib.sha1(  # not security, just a cache key
            json.dumps([reprocess_option, relevant_opts], sort_keys=True, default=str).encode(), usedforsecurity=False
        ).hexdigest()[:12]
        processed_name = f"{_file_stem(notification, index)}_{key}.{processed_ext}"
    processed_path = Path(media_path) / "image" / processed_name

    if await processed_path.exists():
        return await processed_path.resolve()

    try:
        async with await raw_path.open("rb") as f:
            bitmap: bytes = await f.read()
    except OSError as e:
        _LOGGER.warning("SUPERNOTIFY Unable to read raw image %s: %s", raw_path, e)
        return None
    return await write_image_from_bitmap(
        context.hass_api, bitmap, processed_path, reprocess=reprocess, jpeg_opts=jpeg_opts, png_opts=png_opts
    )


def _reprocess_bitmap(
    bitmap: bytes,
    reprocess: ReprocessOption,
    output_format: str | None = None,
    jpeg_opts: dict[str, Any] | None = None,
    png_opts: dict[str, Any] | None = None,
) -> tuple[str, bytes]:
    """Decode, optionally rewrite and re-encode a bitmap, returning its format and the bytes

    Blocking from end to end, so it is run in an executor job rather than on the event loop.
    """
    image: Image.Image = Image.open(io.BytesIO(bitmap))
    input_format: str = image.format.lower() if image.format else "img"
    if reprocess == ReprocessOption.ALWAYS:
        # rewrite to remove metadata, incl custom CCTV comments that confuse python MIMEImage
        clean_image: Image.Image = Image.new(image.mode, image.size)
        clean_image.putdata(image.get_flattened_data())
        image = clean_image

    img_args: dict[str, Any] = {}
    if reprocess in (ReprocessOption.ALWAYS, ReprocessOption.PRESERVE):
        if input_format in ("jpg", "jpeg") and jpeg_opts:
            img_args.update(jpeg_opts)
        elif input_format == "png" and png_opts:
            img_args.update(png_opts)

    buffer = BytesIO()
    image.save(buffer, output_format or input_format, **img_args)
    return input_format, buffer.getvalue()


async def write_image_from_bitmap(
    hass_api: HomeAssistantAPI,
    bitmap: bytes | None,
    output_path: Path,
    reprocess: ReprocessOption = ReprocessOption.ALWAYS,
    output_format: str | None = None,
    jpeg_opts: dict[str, Any] | None = None,
    png_opts: dict[str, Any] | None = None,
) -> Path | None:
    """Reprocess a raw image bitmap and write to an explicit output path."""
    if bitmap is None:
        _LOGGER.debug("SUPERNOTIFY Empty bitmap for image")
        return None
    input_format: str = "img"
    try:
        await output_path.parent.mkdir(parents=True, exist_ok=True)

        # every Pillow call in one job: decoding, copying the pixels and encoding are all
        # blocking, and only `Image.open` and `Image.new` used to be kept off the event loop
        input_format, encoded = await hass_api.create_job(
            _reprocess_bitmap, bitmap, reprocess, output_format, jpeg_opts, png_opts
        )
        buffer = BytesIO(encoded)

        output_path = await output_path.resolve()
        async with aiofiles.open(output_path, "wb") as file:
            await file.write(buffer.getbuffer())
        return output_path
    except TypeError:
        # probably a jpeg or png option
        _LOGGER.exception("SUPERNOTIFY Image snap fail")
    except Exception:
        _LOGGER.exception("SUPERNOTIFY Failure saving %s bitmap", input_format)
    return None


class MediaStorage:
    def __init__(
        self,
        media_path: str | None,
        media_url_prefix: str | None = None,
        days: int = 7,
        max_size: int = MEDIA_MAX_SIZE_DEFAULT,
        snapshot_url_local: bool = False,
    ) -> None:
        # megabytes, the most that is fetched for a `snapshot_url`
        self.max_size: int = max_size
        # whether a `snapshot_url` has to be for Home Assistant itself or its own network
        self.snapshot_url_local: bool = snapshot_url_local
        self.media_path: Path | None = Path(media_path) if media_path else None
        self.last_purge: dt.datetime | None = None
        self.media_url_prefix = media_url_prefix
        self.purge_minute_interval = 60 * 6
        self.days = days

    async def initialize(self, hass_api: HomeAssistantAPI) -> None:
        self.hass_api = hass_api  # TODO: should not be set on initialize
        if self.media_path is not None:
            # a relative path is within the Home Assistant config directory
            self.media_path = Path(hass_api.config_path(str(self.media_path)))
            unsafe: str | None = await to_thread.run_sync(
                unsafe_media_path, str(self.media_path), hass_api.config_path("")
            )
            if unsafe:
                _LOGGER.error("SUPERNOTIFY Media path %s %s, so is not used", self.media_path, unsafe)
                hass_api.raise_issue(
                    "media_path",
                    "media_path",
                    {"path": str(self.media_path), "error": unsafe},
                    learn_more_url="https://supernotify.rhizomatics.org.uk/latest/configuration/multimedia/",
                )
                self.media_path = None
        if self.media_path and not await self.media_path.exists():
            _LOGGER.info("SUPERNOTIFY Media path not found at %s, attempting to create.", self.media_path)
            try:
                await self.media_path.mkdir(parents=True, exist_ok=True)
            except Exception as e:
                _LOGGER.warning("SUPERNOTIFY Media path %s cannot be created: %s", self.media_path, e)
                hass_api.raise_issue(
                    "media_path",
                    "media_path",
                    {"path": str(self.media_path), "error": str(e)},
                    learn_more_url="https://supernotify.rhizomatics.org.uk/latest/configuration/multimedia/",
                )
                self.media_path = None
        if self.media_path is not None:
            _LOGGER.debug("SUPERNOTIFY Abs media path: %s", await self.media_path.absolute())

        if self.media_url_prefix is not None and self.media_path is not None:
            if await hass_api.register_web_path(self.media_path, self.media_url_prefix):
                _LOGGER.info(
                    "SUPERNOTIFY Media at %s available with prefixed URL %s", self.media_path, self.media_url_prefix
                )
        else:
            self.media_url_prefix = None

    async def object_url(self, relative_path: Path) -> str | None:
        """Convert a local image path to an externally accessible URL via the registered static path."""
        if self.media_url_prefix is None or self.media_path is None:
            _LOGGER.debug("SUPERNOTIFY Unable to generate object_url for %s", relative_path)
            return None
        try:
            relative = relative_path.relative_to(await self.media_path.absolute())
            return self.hass_api.abs_url(f"{self.media_url_prefix}/{relative}")
        except ValueError as e:
            _LOGGER.warning("SUPERNOTIFY Invalid media path for URL %s: %s", relative_path, e)
            return None

    async def share_path(self, artefact_path: Path) -> str | None:
        """Return the HA media-share path for a local file (e.g. '/media/images/raw/foo.jpg').

        Used by mobile push: the companion app resolves share-rooted paths against the HA base URL.
        Returns None when media_path is unconfigured or path is outside the media tree.
        """
        if self.media_path is None or self.media_url_prefix is None:
            return None
        try:
            if artefact_path.is_absolute():
                relative = artefact_path.relative_to(await self.media_path.absolute())
            else:
                relative = artefact_path
            return str(Path(self.media_url_prefix) / relative)
        except ValueError as e:
            _LOGGER.debug("SUPERNOTIFY Failure creating shared media path for %s:%s", artefact_path, e)
            return None

    async def size(self) -> int:
        path: Path | None = self.media_path
        if path and await path.exists():
            return sum(1 for p in await aiofiles.os.listdir(path))
        return 0

    async def cleanup(self, days: int | None = None, force: bool = False) -> int:
        if (
            not force
            and self.last_purge is not None
            and self.last_purge > dt.datetime.now(dt.UTC) - dt.timedelta(minutes=self.purge_minute_interval)
        ):
            _LOGGER.debug(
                "SUPERNOTIFY Media storage cleanup skipped, force: %s, last purge: %s, purge interval: %s",
                force,
                self.last_purge,
                self.purge_minute_interval,
            )
            return 0
        days = days or self.days
        if days == 0 or self.media_path is None:
            _LOGGER.debug("SUPERNOTIFY Media storage cleanup skipped, %s days, %s", days, self.media_path)
            return 0

        cutoff = dt.datetime.now(dt.UTC) - dt.timedelta(days=days)
        cutoff = cutoff.astimezone(dt.UTC)
        purged: int = 0
        skipped: int = 0
        if self.media_path and await self.media_path.exists():
            try:
                queue: list[Path] = [self.media_path]
                while queue:
                    current = queue.pop()
                    for entry in await aiofiles.os.scandir(current):
                        if entry.is_dir():
                            queue.append(Path(entry.path))
                        elif entry.is_file() and dt_util.utc_from_timestamp(entry.stat().st_mtime) <= cutoff:
                            _LOGGER.debug("SUPERNOTIFY Purging %s", entry.path)
                            await aiofiles.os.unlink(Path(entry.path))
                            purged += 1
                        else:
                            skipped += 1
            except Exception as e:
                _LOGGER.warning(
                    "SUPERNOTIFY Unable to clean up media storage at %s: %s", self.media_path, e, exc_info=True
                )
            _LOGGER.info("SUPERNOTIFY Purged %s media storage for cutoff %s, skipped %s", purged, cutoff, skipped)
            self.last_purge = dt.datetime.now(dt.UTC)
        else:
            _LOGGER.warning("SUPERNOTIFY Skipping media storage cleanup for unknown path %s", self.media_path)
        return purged
