"""Live activities, started, updated in place and ended by the supernotify.live_* actions (RFC0005)

A live activity is a Live Activity on iOS and macOS, or a Live Update on Android, shown through the Companion
App. Its updates and end go to the devices its start reached, quietly, and skip delivery selection, scenarios,
the duplicate check and the archive (Principle 16). Supernotify keeps what is needed to update or close each one,
through a restart, and closes any that a caller leaves open.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import logging
import re
from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING, Any, Final

from homeassistant.exceptions import ServiceValidationError
from homeassistant.util import dt as dt_util

from . import DOMAIN
from .common import ensure_list
from .const import ATTR_SOURCE
from .model import TransportFeature
from .source import Source, parse_source
from .target import Target

if TYPE_CHECKING:
    from homeassistant.core import CALLBACK_TYPE
    from homeassistant.core import Context as HomeAssistantContext

    from .delivery import DeliveryRegistry
    from .hass_api import HomeAssistantAPI
    from .people import PeopleRegistry
    from .snoozer import Snoozer

_LOGGER = logging.getLogger(__name__)

STORAGE_KEY: Final[str] = f"{DOMAIN}.live"
STORAGE_VERSION: Final[int] = 1

# how long an open activity can go without an update before it's closed as having ended unseen
STALE_TIMEOUT_DEFAULT: Final[dt.timedelta] = dt.timedelta(hours=1)
# how long an end with something new to say leaves it on screen
GRACE_PERIOD_DEFAULT: Final[dt.timedelta] = dt.timedelta(seconds=30)
# how long a closed activity is remembered, so a late update is dropped rather than opening it again
CLOSED_KEEP: Final[dt.timedelta] = dt.timedelta(hours=4)
# how long updates wait after a start, then only the latest sent. Until the iPhone gives Home Assistant the new
# activity's own token, each update is sent as another start, which leaves a second activity nothing ends. The token
# has been seen to take over two minutes, https://github.com/home-assistant/iOS/issues/5972
START_SETTLE: Final[dt.timedelta] = dt.timedelta(seconds=180)
# the least wait for a timer restored after a restart, so the mobile app is set up again before anything is sent
RESTORE_DELAY: Final[float] = 60
# the Android notification channel, whose sound and importance are fixed when the phone first sees it
ANDROID_CHANNEL: Final[str] = "Live updates"
# shown on the Android status bar chip in place of the time left, so kept short
PROGRESS_CHIP: Final[str] = "{progress}%"
# iOS from this version can be sent a Live Activity by the Companion App
IOS_MIN_VERSION: Final[tuple[int, ...]] = (17, 2)

# what a live activity is about, a device, which Home Assistant keeps unique, a free form id the caller keeps unique,
# or both, for more than one on a device
ATTR_TRACKER_DEVICE_ID: Final[str] = "tracker_device_id"
ATTR_TRACKER_ID: Final[str] = "tracker_id"
ATTR_TITLE: Final[str] = "title"
ATTR_MESSAGE: Final[str] = "message"
ATTR_PROGRESS: Final[str] = "progress"
ATTR_FINISH_AT: Final[str] = "finish_at"
ATTR_ICON: Final[str] = "icon"
ATTR_URL: Final[str] = "url"
ATTR_TARGET: Final[str] = "target"
ATTR_STALE_TIMEOUT: Final[str] = "stale_timeout"
ATTR_GRACE_PERIOD: Final[str] = "grace_period"
ATTR_INCLUDE_IDLE_DEVICES: Final[str] = "include_idle_devices"
CONTENT_FIELDS: Final[tuple[str, ...]] = (ATTR_TITLE, ATTR_MESSAGE, ATTR_PROGRESS, ATTR_FINISH_AT, ATTR_ICON, ATTR_URL)


class LiveState(StrEnum):
    OPEN = "open"
    # ended, its final content showing until it's closed
    ENDING = "ending"
    CLOSED = "closed"


class EndReason(StrEnum):
    ENDED = "ended"
    # nothing heard within its stale timeout
    STALE = "stale"


def _version(os_version: str | None) -> tuple[int, ...] | None:
    if not os_version:
        return None
    parts: list[int] = []
    for part in os_version.split("."):
        digits = re.match(r"\d+", part)
        if not digits:
            break
        parts.append(int(digits.group()))
    return tuple(parts) or None


def live_capable(os_name: str | None, os_version: str | None) -> bool:
    """Whether a device can show a live activity, from what its Companion App registered.

    Android 16 shows a Live Update, and older versions an ordinary notification with a bar, updated in place,
    which is an acceptable fallback. iPhones and iPads from iOS 17.2, and Macs, show a Live Activity."""
    name = (os_name or "").lower()
    if name == "android" or name == "macos":
        return True
    if name in ("ios", "ipados"):
        version = _version(os_version)
        return version is not None and version >= IOS_MIN_VERSION
    return False


def tracker_key(tracker_device_id: str | None, tracker_id: str | None) -> str:
    """What a live activity is known by, also its Companion App tag, which iOS takes only as letters, digits, - and _,
    up to 64 characters. A device's id is already that, and the caller's id, free form, goes in as a digest. Each kind is
    kept apart: a device's is hex alone, with an id it's followed by `_`, and an id alone starts `id_`"""
    if tracker_id is None:
        return str(tracker_device_id)
    digest = hashlib.sha256(tracker_id.encode()).hexdigest()[:16]
    return f"{tracker_device_id}_{digest}" if tracker_device_id else f"id_{digest}"


def tracker_label(tracker_device_id: str | None, tracker_id: str | None) -> str:
    """A live activity's tracker as the caller gave it, for logs and errors"""
    return ", ".join(
        f"{name} {value}" for name, value in (("device", tracker_device_id), ("id", tracker_id)) if value is not None
    )


@dataclass
class LiveActivity:
    key: str
    # the mobile apps the start reached, e.g. `mobile_app_pixel`, which every later call goes to
    targets: list[str]
    started_at: dt.datetime
    stale_timeout: dt.timedelta
    tracker_device_id: str | None = None
    tracker_id: str | None = None
    state: LiveState = LiveState.OPEN
    # what was last sent, kept so an update need only say what has changed
    content: dict[str, Any] = field(default_factory=dict)
    last_call: dt.datetime | None = None
    # what started it and what it's about, where the caller said, never sent to a phone
    source: Source = field(default_factory=dict)
    # when ending, the time it's closed, and once closed, the time it's forgotten
    due: dt.datetime | None = None
    end_reason: EndReason | None = None
    # an update held while the activity opens, sent once it has, not kept through a restart
    held: dict[str, Any] | None = None

    @property
    def label(self) -> str:
        return tracker_label(self.tracker_device_id, self.tracker_id)

    def tracker(self) -> dict[str, str]:
        return {
            k: v
            for k, v in ((ATTR_TRACKER_DEVICE_ID, self.tracker_device_id), (ATTR_TRACKER_ID, self.tracker_id))
            if v is not None
        }

    @property
    def settled_at(self) -> dt.datetime:
        return self.started_at + START_SETTLE

    def as_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            **self.tracker(),
            "state": self.state.value,
            "targets": list(self.targets),
            "started_at": self.started_at.isoformat(),
            "last_call": self.last_call.isoformat() if self.last_call else None,
            "stale_timeout": self.stale_timeout.total_seconds(),
            "due": self.due.isoformat() if self.due else None,
            "end_reason": self.end_reason.value if self.end_reason else None,
            "content": {k: v.isoformat() if isinstance(v, dt.datetime) else v for k, v in self.content.items()},
            **({ATTR_SOURCE: self.source} if self.source else {}),
        }

    def status(self) -> dict[str, Any]:
        """What a start, update or end gives back to its caller"""
        return {**self.tracker(), "state": self.state.value, "targets": list(self.targets)}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> LiveActivity | None:
        try:
            content: dict[str, Any] = dict(data.get("content") or {})
            if content.get(ATTR_FINISH_AT):
                content[ATTR_FINISH_AT] = dt_util.parse_datetime(content[ATTR_FINISH_AT])
            started_at = dt_util.parse_datetime(data["started_at"])
            if started_at is None:
                raise ValueError("no start time")
            # from before trackers, an id that was its key
            legacy: str | None = data.get("id")
            return cls(
                key=data.get("key") or str(legacy),
                tracker_device_id=data.get(ATTR_TRACKER_DEVICE_ID),
                tracker_id=data.get(ATTR_TRACKER_ID, legacy),
                targets=list(data["targets"]),
                started_at=started_at,
                stale_timeout=dt.timedelta(seconds=data["stale_timeout"]),
                state=LiveState(data["state"]),
                content=content,
                source=dict(data.get(ATTR_SOURCE) or {}),
                last_call=dt_util.parse_datetime(data["last_call"]) if data.get("last_call") else None,
                due=dt_util.parse_datetime(data["due"]) if data.get("due") else None,
                end_reason=EndReason(data["end_reason"]) if data.get("end_reason") else None,
            )
        except Exception as e:
            _LOGGER.warning("SUPERNOTIFY Discarding invalid persisted live activity %s: %s", data, e)
            return None


def companion_data(activity: LiveActivity, content: dict[str, Any], final: bool = False) -> dict[str, Any]:
    """The Companion App's `data` for a live activity, the same for iOS and Android, each ignoring the other's keys"""
    data: dict[str, Any] = {
        "tag": activity.key,
        "live_update": True,
        # nothing a live activity is sent makes a sound, an ordinary notification beside it being what alerts
        "silent": True,
        "alert_once": True,
        # Android only: a channel of its own, and kept when tapped, since otherwise the next update brings it back
        # as a new notification
        "channel": ANDROID_CHANNEL,
        "importance": "high",
        "sticky": True,
    }
    if content.get(ATTR_ICON):
        data["notification_icon"] = content[ATTR_ICON]
    if content.get(ATTR_URL):
        # iOS reads one and Android the other, and iOS forgets it unless told on every update
        data["url"] = content[ATTR_URL]
        data["clickAction"] = content[ATTR_URL]
    if final:
        return data
    progress: int | None = content.get(ATTR_PROGRESS)
    finish_at: dt.datetime | None = content.get(ATTR_FINISH_AT)
    if progress is not None:
        data["progress"] = progress
        data["progress_max"] = 100
    if finish_at is not None:
        data["chronometer"] = True
        data["when"] = int(finish_at.timestamp())
    elif progress is not None:
        # the Android status bar chip shows this in place of the time left, so only with no time to show
        data["critical_text"] = PROGRESS_CHIP.format(progress=progress)
    return data


class LiveTracker:
    """The live activities under way, and those recently closed"""

    def __init__(
        self,
        hass_api: HomeAssistantAPI,
        people_registry: PeopleRegistry,
        delivery_registry: DeliveryRegistry,
        snoozer: Snoozer,
    ) -> None:
        self.hass_api = hass_api
        self.people_registry = people_registry
        self.delivery_registry = delivery_registry
        self.snoozer = snoozer
        self.activities: dict[str, LiveActivity] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        # the timer of each activity, whether to send what was held, close it, or forget it
        self._timers: dict[str, CALLBACK_TYPE] = {}

    async def initialize(self) -> None:
        """Restore the activities kept from before a restart, and set their timers again"""
        stored: list[dict[str, Any]] | None = await self.hass_api.load_storage(STORAGE_KEY, STORAGE_VERSION)
        for entry in stored or []:
            activity = LiveActivity.from_dict(entry)
            if activity is None:
                continue
            if activity.state == LiveState.CLOSED and activity.due and activity.due <= dt_util.utcnow():
                continue
            self.activities[activity.key] = activity
            self._schedule(activity, restored=True)
        if self.activities:
            _LOGGER.info("SUPERNOTIFY Restored %s live activities from storage", len(self.activities))

    def shutdown(self) -> None:
        for cancel in self._timers.values():
            cancel()
        self._timers.clear()

    def _persist(self) -> None:
        self.hass_api.save_storage(STORAGE_KEY, [a.as_dict() for a in self.activities.values()], STORAGE_VERSION)

    def _lock(self, key: str) -> asyncio.Lock:
        return self._locks.setdefault(key, asyncio.Lock())

    def status(self, tracker: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        """Every activity held, or those with the tracker fields given, such as all of one device's"""
        given = {k: v for k, v in (tracker or {}).items() if k in (ATTR_TRACKER_DEVICE_ID, ATTR_TRACKER_ID)}
        return [a.as_dict() for a in self.activities.values() if a.tracker().items() >= given.items()]

    def purge(self) -> int:
        """Forget closed activities past their time, as a backstop to their own timers"""
        now = dt_util.utcnow()
        gone = [
            a.key for a in self.activities.values() if a.state == LiveState.CLOSED and (a.due is None or a.due <= now)
        ]
        for key in gone:
            self._forget(key)
        if gone:
            self._persist()
        return len(gone)

    # targets

    def _live_transport_enabled(self) -> bool:
        return any(
            t.enabled and TransportFeature.LIVE in t.supported_features
            for t in self.delivery_registry.transports.values()
        )

    def _incapable(self, mobile_app_id: str, registered: dict[str, Any]) -> str | None:
        """Why a device can't show a live activity, or None if it can"""
        info = self.hass_api.devices.mobile_app_by_id(mobile_app_id)
        if info is not None:
            os_name, os_version = info.os_name, info.os_version
        else:
            os_name, os_version = registered.get("os_name"), registered.get("os_version")
        if live_capable(os_name, os_version):
            return None
        return f"can't show one, {os_name or 'unknown OS'} {os_version or ''}".strip()

    def _recipient_devices(
        self, left_out: dict[str, str], person_ids: list[str] | None = None, include_idle: bool = False
    ) -> list[str]:
        """The live capable devices of these people, or of every recipient, less any nobody is using, as for a
        notification, with the reason each other one of their devices is left out"""
        recipients = {r.entity_id: r for r in self.people_registry.enabled_recipients()}
        for person_id in person_ids or []:
            if person_id not in recipients:
                left_out[person_id] = "not an enabled recipient"
        devices: list[str] = []
        for recipient in recipients.values():
            if person_ids is not None and recipient.entity_id not in person_ids:
                continue
            enabled = recipient.enabled_mobile_devices
            for mobile_app_id in sorted(recipient.mobile_devices.keys() - enabled.keys()):
                left_out[mobile_app_id] = "disabled"
            capable: list[str] = []
            for mobile_app_id, registered in enabled.items():
                if reason := self._incapable(mobile_app_id, registered):
                    left_out[mobile_app_id] = reason
                else:
                    capable.append(mobile_app_id)
            idle = {} if include_idle else recipient.idle_mobile_app_ids(capable, self.hass_api)
            for mobile_app_id, in_use_entity in idle.items():
                left_out[mobile_app_id] = f"not in use, {in_use_entity} off"
            devices.extend(d for d in capable if d not in idle)
        return devices

    def resolve_targets(self, given: Any, include_idle: bool = False) -> tuple[list[str], dict[str, str]]:  # ruff: ignore[any-type]
        """The mobile apps a start goes to: those given, as given or as their devices, and the live capable devices in use of any person
        given. With none given, the live capable devices in use of every recipient. Either way, less any device snoozed.
        Also, why each other device, or target given, is left out"""
        left_out: dict[str, str] = {}
        devices = self._given_devices(given, left_out, include_idle)
        snoozed = self.snoozer.snoozed_mobile_app_ids()
        left_out.update({d: "snoozed" for d in devices if d in snoozed})
        return [d for d in dict.fromkeys(devices) if d not in snoozed], left_out

    def _given_devices(self, given: Any, left_out: dict[str, str], include_idle: bool) -> list[str]:  # ruff: ignore[any-type]
        if not given:
            return self._recipient_devices(left_out, include_idle=include_idle)
        if isinstance(given, dict):
            given = [v for values in given.values() for v in ensure_list(values)]
        given = ensure_list(given)
        target = Target(given)
        # a phone picked as a device, as the action's form gives it
        picked = {
            d: self.hass_api.devices.mobile_app_by_device_id(self.hass_api.devices.original(d))
            for d in target.device_ids
        }
        phones = {d: info.mobile_app_id for d, info in picked.items() if info is not None and info.mobile_app_id}
        devices: list[str] = [
            *target.mobile_app_ids,
            *(e.removeprefix("notify.") for e in target.entity_ids if e.startswith("notify.mobile_app_")),
            *phones.values(),
        ]
        used = {*target.mobile_app_ids, *target.person_ids, *phones, *(f"notify.{d}" for d in devices)}
        left_out.update({t: "not a person or mobile app" for t in given if t not in used})
        if target.person_ids:
            devices.extend(self._recipient_devices(left_out, target.person_ids, include_idle))
        return devices

    # actions

    async def start(self, data: dict[str, Any], context: HomeAssistantContext | None = None) -> dict[str, Any]:
        key, label = _tracker(data)
        if not self._live_transport_enabled():
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="live_unavailable")
        device_id: str | None = data.get(ATTR_TRACKER_DEVICE_ID)
        # Home Assistant keeps a device unique, so it must be one it knows, checked only at the start, since a device
        # gone mid cycle is no reason to leave its activity open
        if device_id is not None and self.hass_api.find_device(device_id) is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="live_unknown_device",
                translation_placeholders={"device": device_id},
            )
        targets, left_out = self.resolve_targets(data.get(ATTR_TARGET), data.get(ATTR_INCLUDE_IDLE_DEVICES, False))
        if not targets:
            _LOGGER.warning(
                "SUPERNOTIFY Live activity %s not started, no device to show it, left out %s", label, left_out
            )
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="live_no_targets", translation_placeholders={"id": label}
            )
        async with self._lock(key):
            previous = self.activities.get(key)
            self._cancel_timer(key)
            if previous is not None and previous.state != LiveState.CLOSED:
                # its devices left out this time are no longer told anything, so closed now
                dropped = [t for t in previous.targets if t not in targets]
                if dropped:
                    _LOGGER.info("SUPERNOTIFY Live activity %s started again, closed on %s", label, dropped)
                await self._clear(previous, dropped, context)
            now = dt_util.utcnow()
            activity = LiveActivity(
                key=key,
                tracker_device_id=device_id,
                tracker_id=data.get(ATTR_TRACKER_ID),
                targets=targets,
                started_at=now,
                last_call=now,
                stale_timeout=data.get(ATTR_STALE_TIMEOUT) or STALE_TIMEOUT_DEFAULT,
                content=_content(data),
                source=parse_source(data.get(ATTR_SOURCE), self.hass_api),
            )
            self.activities[key] = activity
            await self._send(activity, activity.content, context)
            self._schedule(activity)
            self._persist()
            _LOGGER.info(
                "SUPERNOTIFY Live activity %s started on %s, left out %s, source %s",
                label,
                targets,
                left_out or "none",
                activity.source or "not given",
            )
            return activity.status()

    async def update(self, data: dict[str, Any], context: HomeAssistantContext | None = None) -> dict[str, Any]:
        key, label = _tracker(data)
        async with self._lock(key):
            activity = self._known(key, label)
            if activity.state != LiveState.OPEN:
                # a late update would otherwise open it again
                _LOGGER.info("SUPERNOTIFY Live activity %s is %s, update dropped", label, activity.state)
                return activity.status() | {"dropped": True}
            changes = _content(data)
            now = dt_util.utcnow()
            activity.last_call = now
            if now < activity.settled_at:
                activity.held = (activity.held or {}) | changes
                _LOGGER.debug("SUPERNOTIFY Live activity %s opening, update held", label)
                result = activity.status() | {"held": True}
            else:
                activity.content |= changes
                _LOGGER.debug("SUPERNOTIFY Live activity %s updated with %s", label, changes)
                await self._send(activity, activity.content, context)
                result = activity.status()
            self._schedule(activity)
            self._persist()
            return result

    async def end(self, data: dict[str, Any], context: HomeAssistantContext | None = None) -> dict[str, Any]:
        key, label = _tracker(data)
        async with self._lock(key):
            activity = self._known(key, label)
            if activity.state != LiveState.OPEN:
                _LOGGER.info("SUPERNOTIFY Live activity %s is %s, end dropped", label, activity.state)
                return activity.status() | {"dropped": True}
            final = {k: data[k] for k in (ATTR_TITLE, ATTR_MESSAGE) if data.get(k)}
            grace: dt.timedelta | None = data.get(ATTR_GRACE_PERIOD)
            await self._end(activity, final, grace, EndReason.ENDED, context)
            return activity.status()

    def _known(self, key: str, label: str) -> LiveActivity:
        activity = self.activities.get(key)
        if activity is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="live_not_started", translation_placeholders={"id": label}
            )
        return activity

    async def _end(
        self,
        activity: LiveActivity,
        final: dict[str, Any],
        grace: dt.timedelta | None,
        reason: EndReason,
        context: HomeAssistantContext | None = None,
    ) -> None:
        self._cancel_timer(activity.key)
        activity.held = None
        new_info = any(activity.content.get(k) != v for k, v in final.items())
        given = grace
        if grace is None:
            grace = GRACE_PERIOD_DEFAULT if new_info else dt.timedelta(0)
        now = dt_util.utcnow()
        activity.last_call = now
        activity.end_reason = reason
        # while it opens, a final update could be taken as another start, so it's closed straight away
        if grace and now >= activity.settled_at:
            activity.content |= final
            await self._send(activity, activity.content, context, final=True)
            activity.state = LiveState.ENDING
            activity.due = now + grace
            _LOGGER.info(
                "SUPERNOTIFY Live activity %s %s, showing its end until %s", activity.label, reason, activity.due
            )
        else:
            why = "still opening" if grace else "no grace period given" if given is not None else "nothing new to show"
            _LOGGER.info("SUPERNOTIFY Live activity %s %s, closed at once, %s", activity.label, reason, why)
            await self._close(activity, context)
        self._schedule(activity)
        self._persist()

    async def _close(self, activity: LiveActivity, context: HomeAssistantContext | None = None) -> None:
        await self._clear(activity, activity.targets, context)
        activity.state = LiveState.CLOSED
        activity.due = dt_util.utcnow() + CLOSED_KEEP
        _LOGGER.debug("SUPERNOTIFY Live activity %s closed", activity.label)

    # timers

    def _schedule(self, activity: LiveActivity, restored: bool = False) -> None:
        """The one timer an activity has: to send what was held while it opened, to close it as stale, to close it
        once ended, or to forget it once closed"""
        self._cancel_timer(activity.key)
        due: dt.datetime | None
        if activity.state == LiveState.OPEN:
            stale_at = (activity.last_call or activity.started_at) + activity.stale_timeout
            due = min(activity.settled_at, stale_at) if activity.held else stale_at
        else:
            due = activity.due
        if due is None:
            return
        delay = max(0.0, (due - dt_util.utcnow()).total_seconds())
        if restored and activity.state != LiveState.CLOSED:
            delay = max(delay, RESTORE_DELAY)
        key = activity.key

        async def fire(_now: dt.datetime) -> None:
            self._timers.pop(key, None)
            await self._timer_due(key)

        self._timers[key] = self.hass_api.call_later(delay, fire)

    def _cancel_timer(self, key: str) -> None:
        if cancel := self._timers.pop(key, None):
            cancel()

    async def _timer_due(self, key: str) -> None:
        async with self._lock(key):
            activity = self.activities.get(key)
            if activity is None:
                return
            now = dt_util.utcnow()
            if activity.state == LiveState.OPEN:
                if activity.held and now >= activity.settled_at:
                    activity.content |= activity.held
                    activity.held = None
                    await self._send(activity, activity.content)
                    self._schedule(activity)
                    self._persist()
                elif (activity.last_call or activity.started_at) + activity.stale_timeout <= now:
                    _LOGGER.info(
                        "SUPERNOTIFY Live activity %s heard nothing for %s, closing",
                        activity.label,
                        activity.stale_timeout,
                    )
                    message = await self._common_string("live_end_unknown")
                    await self._end(activity, {ATTR_MESSAGE: message}, GRACE_PERIOD_DEFAULT, EndReason.STALE)
                else:
                    self._schedule(activity)
            elif activity.state == LiveState.ENDING:
                await self._close(activity)
                self._schedule(activity)
                self._persist()
            else:
                self._forget(key)
                self._persist()

    def _forget(self, key: str) -> None:
        self._cancel_timer(key)
        self.activities.pop(key, None)
        self._locks.pop(key, None)

    async def _common_string(self, key: str) -> str:
        strings: dict[str, str] = await self.hass_api.translations("common")
        return strings.get(f"component.{DOMAIN}.common.{key}", key)

    # sending

    async def _send(
        self,
        activity: LiveActivity,
        content: dict[str, Any],
        context: HomeAssistantContext | None = None,
        final: bool = False,
    ) -> None:
        action_data: dict[str, Any] = {
            ATTR_MESSAGE: content.get(ATTR_MESSAGE) or content.get(ATTR_TITLE) or "",
            "data": companion_data(activity, content, final=final),
        }
        if content.get(ATTR_TITLE):
            action_data[ATTR_TITLE] = content[ATTR_TITLE]
        for mobile_app_id in activity.targets:
            await self._call(mobile_app_id, action_data, context)

    async def _clear(
        self, activity: LiveActivity, targets: list[str], context: HomeAssistantContext | None = None
    ) -> None:
        for mobile_app_id in targets:
            await self._call(
                mobile_app_id, {ATTR_MESSAGE: "clear_notification", "data": {"tag": activity.key}}, context
            )

    async def _call(
        self, mobile_app_id: str, action_data: dict[str, Any], context: HomeAssistantContext | None = None
    ) -> None:
        try:
            await self.hass_api.call_service(
                "notify", mobile_app_id, action_data, return_response=False, blocking=True, context=context
            )
        except Exception as e:
            _LOGGER.warning("SUPERNOTIFY Live activity not sent to %s: %s", mobile_app_id, e)


def _tracker(data: dict[str, Any]) -> tuple[str, str]:
    """The key and label of the live activity a call is for"""
    device_id, tracker_id = data.get(ATTR_TRACKER_DEVICE_ID), data.get(ATTR_TRACKER_ID)
    return tracker_key(device_id, tracker_id), tracker_label(device_id, tracker_id)


def _content(data: dict[str, Any]) -> dict[str, Any]:
    return {k: data[k] for k in CONTENT_FIELDS if data.get(k) is not None}
