from __future__ import annotations

import datetime as dt
import logging
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.util import dt as dt_util

from . import DOMAIN
from .common import canonical_priority, spoken_name
from .const import (
    ATTR_ACTION,
    ATTR_MOBILE_APP_ID,
    ATTR_PERSON_ID,
    ATTR_REPLY_TEXT,
    CONF_SNOOZE_TIME,
    PRIORITY_CRITICAL,
    PRIORITY_MEDIUM,
    PRIORITY_VALUES,
)
from .model import CommandType, GlobalTargetType, QualifiedTargetType, RecipientType, Target, TargetType

if TYPE_CHECKING:
    from homeassistant.core import Event

    from .delivery import Delivery
    from .engine import SupernotifyEngine
    from .hass_api import HomeAssistantAPI
    from .people import PeopleRegistry, Recipient

_LOGGER = logging.getLogger(__name__)

# what a snooze covers, by the name the AI tool and supernotify.snooze give it
SNOOZE_SCOPES: dict[str, TargetType] = {
    "everything": GlobalTargetType.EVERYTHING,
    "noncritical": GlobalTargetType.NONCRITICAL,
    "delivery": QualifiedTargetType.DELIVERY,
    "transport": QualifiedTargetType.TRANSPORT,
    "priority": QualifiedTargetType.PRIORITY,
    "camera": QualifiedTargetType.CAMERA,
    "tag": QualifiedTargetType.TAG,
}


def snooze_name_error(
    engine: SupernotifyEngine, scope: QualifiedTargetType, name: str | None, cmd: CommandType
) -> tuple[str, dict[str, str]] | None:
    """Why a snooze of this scope can't take this name, as an `exceptions` translation key and its
    placeholders, or None - shared by the AI tool and supernotify.snooze"""
    registry = engine.context.delivery_registry
    valid: list[str] | None = {
        QualifiedTargetType.DELIVERY: list(registry.deliveries),
        QualifiedTargetType.TRANSPORT: list(registry.transports),
        QualifiedTargetType.PRIORITY: list(PRIORITY_VALUES),
    }.get(scope)
    if not name:
        return "snooze_name_needed", {"scope": scope.lower()}
    if scope == QualifiedTargetType.PRIORITY:
        name = canonical_priority(name)
    if valid is not None and name not in valid:
        return "snooze_name_unknown", {"scope": scope.lower(), "name": name, "choices": ", ".join(valid)}
    if scope == QualifiedTargetType.CAMERA and not name.startswith("camera."):
        return "snooze_camera_not_entity", {}
    # a tag snooze can still be undone when what it named has gone
    if scope == QualifiedTargetType.TAG and cmd != CommandType.NORMAL and not engine.tag_matches(name):
        return "snooze_tag_unknown", {"name": name}
    return None


STORAGE_VERSION = 1
STORAGE_KEY = f"{DOMAIN}.snoozes"


class Snooze:
    target: str | list[str] | None
    target_type: TargetType
    snoozed_at: dt.datetime
    snooze_until: dt.datetime | None = None
    recipient_type: RecipientType
    recipient: str | None
    reason: str | None = None

    def __init__(
        self,
        target_type: TargetType,
        recipient_type: RecipientType,
        target: str | list[str] | None = None,
        recipient: str | None = None,
        snooze_for: timedelta | None = None,
        reason: str | None = None,
    ) -> None:
        # UTC, as adding to or comparing local times ignores a clock change between them
        self.snoozed_at = dt_util.utcnow()
        self.target = target
        self.target_type = target_type
        self.recipient_type: RecipientType = recipient_type
        self.recipient = recipient
        self.reason = reason
        self.snooze_until = None
        if snooze_for:
            self.snooze_until = self.snoozed_at + snooze_for

    def std_recipient(self) -> str | None:
        return self.recipient if self.recipient_type == RecipientType.USER else RecipientType.EVERYONE

    def short_key(self) -> str:
        #  only one GLOBAL can be active at a time
        target = "GLOBAL" if self.target_type in GlobalTargetType else f"{self.target_type}_{self.target}"
        return f"{target}_{self.std_recipient()}"

    def __eq__(self, other: object) -> bool:
        """Check if two snoozes for the same thing"""
        if not isinstance(other, Snooze):
            return False
        return self.short_key() == other.short_key()

    def __repr__(self) -> str:
        """Return a string representation of the object."""
        target = "GLOBAL" if self.target_type in GlobalTargetType else f"{self.target_type}_{self.target}"
        return f"Snooze({target}, {self.std_recipient()})"

    def active(self) -> bool:
        return self.snooze_until is None or self.snooze_until > dt_util.utcnow()

    def export(self) -> dict[str, Any]:
        return {
            "target_type": self.target_type,
            "target": self.target,
            "recipient_type": self.recipient_type,
            "recipient": self.recipient,
            "reason": self.reason,
            "snoozed_at": dt_util.as_local(self.snoozed_at).strftime("%H:%M:%S") if self.snoozed_at else None,
            "snooze_until": dt_util.as_local(self.snooze_until).strftime("%H:%M:%S") if self.snooze_until else None,
        }

    def to_storage_dict(self) -> dict[str, Any]:
        """Full-fidelity serialization for persistence (unlike export(), which is a display
        summary that loses the date part of timestamps)."""
        return {
            "target_type_class": "GlobalTargetType"
            if isinstance(self.target_type, GlobalTargetType)
            else "QualifiedTargetType",
            "target_type": str(self.target_type),
            "target": self.target,
            "recipient_type": str(self.recipient_type),
            "recipient": self.recipient,
            "reason": self.reason,
            "snoozed_at": self.snoozed_at.isoformat() if self.snoozed_at else None,
            "snooze_until": self.snooze_until.isoformat() if self.snooze_until else None,
        }

    @classmethod
    def from_storage_dict(cls, data: dict[str, Any]) -> Snooze | None:
        try:
            target_type_cls = (
                GlobalTargetType if data["target_type_class"] == "GlobalTargetType" else QualifiedTargetType
            )
            snooze = cls(
                target_type_cls(data["target_type"]),
                RecipientType(data["recipient_type"]),
                data.get("target"),
                data.get("recipient"),
                reason=data.get("reason"),
            )
            if data.get("snoozed_at"):
                snoozed_at = dt_util.parse_datetime(data["snoozed_at"])
                if snoozed_at:
                    snooze.snoozed_at = snoozed_at
            snooze.snooze_until = dt_util.parse_datetime(data["snooze_until"]) if data.get("snooze_until") else None
        except Exception as e:
            _LOGGER.warning("SUPERNOTIFY Discarding invalid persisted snooze %s: %s", data, e)
            return None
        else:
            return snooze


class Snoozer:
    """Manage snoozing"""

    def __init__(self, config: dict[str, Any] | None = None, people_registry: PeopleRegistry | None = None) -> None:
        self.snoozes: dict[str, Snooze] = {}
        self.people_registry: PeopleRegistry | None = people_registry
        self.config: dict[str, Any] = config or {}
        self.snooze_period = timedelta(seconds=self.config.get(CONF_SNOOZE_TIME, 60 * 60))
        self.hass_api: HomeAssistantAPI | None = None

    async def initialize(self, hass_api: HomeAssistantAPI) -> None:
        """Restore any snoozes persisted from a previous run - HA restarts and reloads no
        longer silently lose active snoozes/silences. Expired ones are dropped on restore."""
        self.hass_api = hass_api
        stored: list[dict[str, Any]] | None = await hass_api.load_storage(STORAGE_KEY, STORAGE_VERSION)
        if not stored:
            return
        restored = 0
        for entry in stored:
            snooze: Snooze | None = Snooze.from_storage_dict(entry)
            if snooze and snooze.active():
                self.snoozes[snooze.short_key()] = snooze
                restored += 1
        if restored:
            _LOGGER.info("SUPERNOTIFY Restored %s snooze(s) from storage", restored)

    def _persist(self) -> None:
        if self.hass_api is not None:
            self.hass_api.save_storage(
                STORAGE_KEY, [s.to_storage_dict() for s in self.snoozes.values()], STORAGE_VERSION
            )

    def handle_command_event(self, event: Event, people: list[Recipient] | None = None) -> None:
        people = people or []
        try:
            cmd: CommandType
            target_type: TargetType | None = None
            target: str | None = None
            snooze_for: timedelta = self.snooze_period
            recipient_type: RecipientType | None = None
            event_name: str | None = event.data.get(ATTR_ACTION)

            if not event_name:
                _LOGGER.warning(
                    "SUPERNOTIFY Invalid Mobile Action: %s, %s, %s, %s",
                    event.origin,
                    event.time_fired,
                    event.data,
                    event.context,
                )
                return

            _LOGGER.debug(
                "SUPERNOTIFY Mobile Action: %s, %s, %s, %s", event.origin, event.time_fired, event.data, event.context
            )
            event_parts: list[str] = event_name.split("_")
            if len(event_parts) < 4:
                _LOGGER.warning("SUPERNOTIFY Malformed mobile event action %s", event_name)
                return
            cmd = CommandType[event_parts[1]]
            recipient_type = RecipientType[event_parts[2]]
            # only a snooze takes minutes, so otherwise the whole remainder is the target, as it is
            # when a text input reply carries the minutes. For a snooze without one, a trailing number
            # is minutes, which is ambiguous for names ending in _<digits>
            reply_text: str | None = event.data.get(ATTR_REPLY_TEXT)
            reply_minutes: int | None = int(reply_text) if reply_text and reply_text.strip().isdigit() else None
            if event_parts[3] in QualifiedTargetType and len(event_parts) > 4:
                target_type = QualifiedTargetType[event_parts[3]]
                target_parts: list[str] = event_parts[4:]
                if (
                    cmd == CommandType.SNOOZE
                    and reply_text is None
                    and len(target_parts) > 1
                    and target_parts[-1].isdigit()
                ):
                    reply_minutes = int(target_parts[-1])
                    target_parts = target_parts[:-1]
                target = "_".join(target_parts)
            elif event_parts[3] in GlobalTargetType and len(event_parts) >= 4:
                target_type = GlobalTargetType[event_parts[3]]
                if reply_text is None and len(event_parts) == 5:
                    reply_minutes = int(event_parts[-1])
            if reply_minutes:
                snooze_for = timedelta(minutes=reply_minutes)

            if cmd is None or target_type is None or recipient_type is None:
                _LOGGER.warning("SUPERNOTIFY Invalid mobile event name %s", event_name)
                return

        except KeyError as ke:
            _LOGGER.warning("SUPERNOTIFY Unknown enum in event %s: %s", event, ke)
            return
        except Exception as e:
            _LOGGER.warning("SUPERNOTIFY Unable to analyze event %s: %s", event, e)
            return

        try:
            recipient: str | None = None
            if recipient_type == RecipientType.USER:
                target_people: list[str] = [
                    p.entity_id
                    for p in people
                    if p.user_id == event.context.user_id and event.context.user_id is not None and p.entity_id
                ]
                if target_people:
                    recipient = target_people[0]
                    _LOGGER.debug("SUPERNOTIFY Mobile action from %s mapped to %s", event.context.user_id, recipient)
                else:
                    _LOGGER.warning("SUPERNOTIFY Unable to find person for action from %s", event.context.user_id)
                    return

            self.register_snooze(cmd, target_type, target, recipient_type, recipient, snooze_for)

        except Exception as e:
            _LOGGER.warning("SUPERNOTIFY Unable to handle event %s: %s", event, e)

    def register_snooze(
        self,
        cmd: CommandType,
        target_type: TargetType,
        target: str | None,
        recipient_type: RecipientType,
        recipient: str | None,
        snooze_for: timedelta | None,
        reason: str = "User command",
    ) -> None:
        if target_type == QualifiedTargetType.TAG and target:
            # so the same tag however it was said or typed is one snooze, and can be resumed
            target = spoken_name(target)
        if target_type == QualifiedTargetType.PRIORITY:
            target = canonical_priority(target)
        if cmd == CommandType.SNOOZE:
            snooze = Snooze(target_type, recipient_type, target, recipient, snooze_for, reason=reason)
            self.snoozes[snooze.short_key()] = snooze
            self._persist()
        elif cmd == CommandType.SILENCE:
            snooze = Snooze(target_type, recipient_type, target, recipient, reason=reason)
            self.snoozes[snooze.short_key()] = snooze
            self._persist()
        elif cmd == CommandType.NORMAL:
            anti_snooze = Snooze(target_type, recipient_type, target, recipient)
            to_del: list[str] = [k for k, v in self.snoozes.items() if v.short_key() == anti_snooze.short_key()]
            for k in to_del:
                del self.snoozes[k]
            if to_del:
                self._persist()
        else:
            _LOGGER.warning(  # type: ignore[unreachable]
                "SUPERNOTIFY Invalid mobile cmd %s (target_type: %s, target: %s, recipient_type: %s)",
                cmd,
                target_type,
                target,
                recipient_type,
            )

    def purge_snoozes(self) -> None:
        to_del: list[str] = [k for k, v in self.snoozes.items() if not v.active() or self._mobile_app_gone(v)]
        for k in to_del:
            del self.snoozes[k]
        if to_del:
            self._persist()

    def _mobile_app_gone(self, snooze: Snooze) -> bool:
        """A snooze on a mobile device whose notify action no longer exists, e.g. re-paired under a new name"""
        return (
            snooze.target_type == QualifiedTargetType.MOBILE
            and isinstance(snooze.target, str)
            and self.hass_api is not None
            and not self.hass_api.mobile_app_action_exists(snooze.target)
        )

    def clear(self) -> int:
        cleared: int = len(self.snoozes)
        self.snoozes.clear()
        if cleared:
            self._persist()
        return cleared

    def export(self) -> list[dict[str, Any]]:
        """Active snoozes only: expired ones stay in memory until the nightly purge, and their
        time-only snooze_until would otherwise read as a snooze still to come."""
        return [s.export() for s in self.snoozes.values() if s.active()]

    def current_snoozes(self, priority: str, delivery: Delivery) -> list[Snooze]:
        inscope_snoozes: list[Snooze] = []

        for snooze in self.snoozes.values():
            if snooze.active():
                match snooze.target_type:
                    case GlobalTargetType.EVERYTHING:
                        inscope_snoozes.append(snooze)
                    case GlobalTargetType.NONCRITICAL:
                        if priority != PRIORITY_CRITICAL:
                            inscope_snoozes.append(snooze)
                    case QualifiedTargetType.DELIVERY:
                        if snooze.target == delivery.name:
                            inscope_snoozes.append(snooze)
                    case QualifiedTargetType.PRIORITY:
                        if snooze.target == priority:
                            inscope_snoozes.append(snooze)
                    case QualifiedTargetType.MOBILE:
                        inscope_snoozes.append(snooze)
                    case QualifiedTargetType.TRANSPORT:
                        if snooze.target == delivery.transport.name:
                            inscope_snoozes.append(snooze)
                    case QualifiedTargetType.CAMERA | QualifiedTargetType.TAG:
                        inscope_snoozes.append(snooze)
                    case _:
                        _LOGGER.warning("SUPERNOTIFY Unhandled target type %s", snooze.target_type)

        return inscope_snoozes

    def snoozed_mobile_app_ids(self) -> set[str]:
        """The mobile devices snoozed, whatever the priority or delivery, as for something that has neither"""
        return {
            str(s.target)
            for s in self.snoozes.values()
            if s.active() and s.target_type == QualifiedTargetType.MOBILE and s.target
        }

    def has_tag_snooze(self) -> bool:
        return any(s.active() and s.target_type == QualifiedTargetType.TAG for s in self.snoozes.values())

    def is_global_snooze(self, priority: str = PRIORITY_MEDIUM) -> bool:
        for snooze in self.snoozes.values():
            if snooze.active() and snooze.recipient_type == RecipientType.EVERYONE:
                match snooze.target_type:
                    case GlobalTargetType.EVERYTHING:
                        return True
                    case GlobalTargetType.NONCRITICAL:
                        if priority != PRIORITY_CRITICAL:
                            return True

        return False

    def is_delivery_snoozed(
        self,
        priority: str,
        delivery: Delivery,
        camera_entity_id: str | None = None,
        tags: set[str] | None = None,
    ) -> bool:
        """Everyone-scoped delivery, transport, priority, camera or tag snoozes stop the whole delivery"""
        for snooze in self.current_snoozes(priority, delivery):
            if snooze.recipient_type != RecipientType.EVERYONE:
                continue
            if snooze.target_type in (
                QualifiedTargetType.DELIVERY,
                QualifiedTargetType.TRANSPORT,
                QualifiedTargetType.PRIORITY,
            ):
                return True
            if _snoozes_subject(snooze, camera_entity_id, tags):
                return True
        return False

    def filter_recipients(
        self,
        recipients: Target,
        priority: str,
        delivery: Delivery,
        camera_entity_id: str | None = None,
        tags: set[str] | None = None,
    ) -> Target:
        inscope_snoozes: list[Snooze] = self.current_snoozes(priority, delivery)
        for snooze in inscope_snoozes:
            # everyone-scoped snoozes are checked by is_global_snooze and is_delivery_snoozed
            if snooze.recipient_type == RecipientType.USER and (
                (snooze.target_type == QualifiedTargetType.DELIVERY and snooze.target == delivery.name)
                or (snooze.target_type == QualifiedTargetType.TRANSPORT and snooze.target == delivery.transport.name)
                or (
                    snooze.target_type == QualifiedTargetType.PRIORITY
                    and (snooze.target == priority or (isinstance(snooze.target, list) and priority in snooze.target))
                )
                or _snoozes_subject(snooze, camera_entity_id, tags)
                or snooze.target_type == GlobalTargetType.EVERYTHING
                or (snooze.target_type == GlobalTargetType.NONCRITICAL and priority != PRIORITY_CRITICAL)
            ):
                recipients_to_remove: list[str] = []
                for recipient in recipients.person_ids:
                    if recipient == snooze.recipient:
                        recipients_to_remove.append(recipient)
                        _LOGGER.info("SUPERNOTIFY Snoozing %s", snooze.recipient)

                recipients.remove(ATTR_PERSON_ID, recipients_to_remove)

        return self.filter_mobile_app_ids(recipients, priority, delivery)

    def filter_mobile_app_ids(self, target: Target, priority: str, delivery: Delivery) -> Target:
        """Drop snoozed mobile devices, leaving everything else - person_ids included - in place

        Applied to the action's own targets, and again to each recipient's addresses as the
        person is resolved, since that's the first point a person's mobile devices are known
        """
        snoozed: set[str] = {
            str(s.target)
            for s in self.current_snoozes(priority, delivery)
            if s.target_type == QualifiedTargetType.MOBILE and s.target
        }
        if not snoozed:
            return target
        to_remove: list[str] = [m for m in target.mobile_app_ids if m.removeprefix("notify.") in snoozed]
        if not to_remove:
            return target
        _LOGGER.debug("SUPERNOTIFY Snoozing mobile devices %s", to_remove)
        return target - Target({ATTR_MOBILE_APP_ID: to_remove})


def _snoozes_subject(snooze: Snooze, camera_entity_id: str | None, tags: set[str] | None) -> bool:
    """Whether a camera or tag snooze is about this notification - tags are as spoken_name() has them"""
    match snooze.target_type:
        case QualifiedTargetType.CAMERA:
            return camera_entity_id is not None and snooze.target == camera_entity_id
        case QualifiedTargetType.TAG:
            return isinstance(snooze.target, str) and spoken_name(snooze.target) in (tags or set())
    return False
