"""Pending messages are independent of delivery history and mobile receipt tracking."""

from __future__ import annotations

import datetime as dt
import logging
from dataclasses import asdict, dataclass, field, replace
from typing import TYPE_CHECKING, Any

from homeassistant.exceptions import ServiceValidationError
from homeassistant.util import dt as dt_util

from .common import spoken_name
from .const import PRIORITY_CRITICAL, PRIORITY_VALUES

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from homeassistant.core import CALLBACK_TYPE, Context

    from .hass_api import HomeAssistantAPI
    from .people import PeopleRegistry

_LOGGER = logging.getLogger(__name__)
STORAGE_KEY = "supernotify.pending"
MOBILE_PREFIX = "SUPERNOTIFY_PENDING_"


@dataclass
class Pending:
    notification_id: str
    revision: str
    message: str
    title: str
    priority: str
    person: str | None
    created: str
    expires: str | None
    clear_on_read: bool
    mobile_ack: bool = False
    read: bool = False
    default_snooze: float = 3600
    acknowledged_at: str | None = None
    status: str = "pending"
    closed: str | None = None
    remind_at: str | None = None
    reminder_delivery: str | None = None
    reminder_ids: list[str] = field(default_factory=list)
    reminder_result: str | None = None

    @property
    def key(self) -> tuple[str, str | None]:
        return self.notification_id, self.person

    def matches(self, name: str) -> bool:
        wanted = spoken_name(name)
        return bool(wanted) and wanted in (spoken_name(self.title), spoken_name(self.notification_id))


class Inbox:
    """One current revision per stable id. All mutations run on the HA event loop."""

    def __init__(
        self, api: HomeAssistantAPI, people: PeopleRegistry, remind: Callable[[Pending], Awaitable[str | None]]
    ) -> None:
        self.api = api
        self.people = people
        self.remind = remind
        self.items: dict[tuple[str, str | None], Pending] = {}
        self.history: list[Pending] = []
        self.stopped = False
        self.cancel: CALLBACK_TYPE | None = None

    async def initialize(self) -> None:
        for row in await self.api.load_storage(STORAGE_KEY) or []:
            try:
                item = Pending(**row)
                for value in (item.created, item.expires, item.remind_at, item.closed):
                    if value is not None and dt.datetime.fromisoformat(value).tzinfo is None:
                        raise ValueError("Missing timestamp timezone")
                if not isinstance(item.notification_id, str) or not isinstance(item.message, str):
                    raise TypeError("Missing notification id or text")
            except TypeError, ValueError:
                _LOGGER.warning("SUPERNOTIFY Skipping an invalid pending notification")
                continue
            if item.closed:
                self.history.append(item)
            else:
                self.items[item.key] = item
        self._schedule()
        self.api.fire_event("supernotify_inbox_changed", {})

    def shutdown(self) -> None:
        self.stopped = True
        if self.cancel:
            self.cancel()
            self.cancel = None

    def _schedule(self) -> None:
        if self.cancel:
            self.cancel()
            self.cancel = None
        deadlines = [
            dt.datetime.fromisoformat(value)
            for item in self.items.values()
            for value in (item.expires, item.remind_at)
            if value
        ]
        if self.history:
            deadlines.append(dt.datetime.fromisoformat(self.history[0].closed or "") + dt.timedelta(days=30))
        if deadlines and not self.stopped:
            self.cancel = self.api.call_later(max(0, (min(deadlines) - dt_util.utcnow()).total_seconds()), self._due)

    async def _due(self, _now: dt.datetime) -> None:
        if self.stopped:
            return
        self.cancel = None
        now = dt_util.utcnow()
        cutoff = (now - dt.timedelta(days=30)).isoformat()
        changed = bool(self.history and (self.history[0].closed or "") <= cutoff)
        if changed:
            self.history = [item for item in self.history if (item.closed or "") > cutoff]
        due = []
        for item in list(self.items.values()):
            if item.expires and dt.datetime.fromisoformat(item.expires) <= now:
                changed = True
                self._change([item], "expired", save=False)
            elif item.remind_at and dt.datetime.fromisoformat(item.remind_at) <= now:
                item.remind_at = None
                if item.reminder_delivery:
                    item.reminder_result = "unconfirmed"
                    due.append(item)
                changed = True
                self._change([item], "resumed" if item.status == "snoozed" else "reminder_due", save=False)
        self._schedule()
        if changed:
            self.api.fire_event("supernotify_inbox_changed", {})
            # Consume the timer durably before calling any external destination.
            await self.api.async_save_storage(STORAGE_KEY, self._snapshot())
            for item in due:
                if self.stopped or self.items.get(item.key) is not item or item.status != "pending":
                    continue
                await self._send_reminder(item)

    async def _send_reminder(self, item: Pending) -> None:
        send_id = await self.remind(item)
        if self.stopped:
            return
        if send_id:
            item.reminder_ids.append(send_id)
        item.reminder_result = "sent" if send_id else "failed"
        if self.items.get(item.key) is item or item.closed:
            self._change([item], "reminder_result")

    def _snapshot(self) -> list[dict[str, Any]]:
        return [asdict(item) for item in (*self.items.values(), *self.history)]

    def _save(self) -> None:
        self.api.save_storage(STORAGE_KEY, self._snapshot())
        self.api.fire_event("supernotify_inbox_changed", {})

    def _change(self, items: list[Pending], action: str, *, save: bool = True) -> None:
        for item in items:
            if action in ("acknowledged", "snoozed"):
                item.acknowledged_at = dt_util.utcnow().isoformat()
            if action == "read":
                item.read = True
            elif action in ("dismissed", "acknowledged", "expired"):
                del self.items[item.key]
                item.status = action
                item.closed = dt_util.utcnow().isoformat()
                item.remind_at = None
                self.history.append(item)
            elif action in ("snoozed", "resumed"):
                item.status = "snoozed" if action == "snoozed" else "pending"
                if action == "resumed":
                    item.remind_at = None
            # Private text belongs only in a scoped query, never on the shared lifecycle bus.
            payload = asdict(item)
            if item.person:
                for key in ("message", "title"):
                    del payload[key]
            self.api.fire_event(f"supernotify_notification_{action}", payload)
        if items and save:
            self._save()

    def validate_audience(self, key: str, people: list[str | None]) -> None:
        active = {p for k, p in self.items if k == key}
        if active and active != set(people):
            raise ServiceValidationError("A pending notification cannot change audience while active")

    def put(self, item: Pending, people: list[str | None]) -> None:
        self.validate_audience(item.notification_id, people)
        changed = False
        for person in people:
            copy = replace(item, person=person, reminder_ids=[])
            previous = self.items.get(copy.key)
            if previous and previous.revision >= copy.revision:
                continue
            self.items[copy.key] = copy
            self._change([copy], "updated" if previous else "created", save=False)
            changed = True
        if changed:
            self._save()
            self._schedule()

    def can_access(self, person: str | list[str] | None, context: Context | None) -> bool:
        if person is None:
            return True
        current = self.people.person_id_for_user_id(context.user_id) if context else None
        return current is not None and (current in person if isinstance(person, list) else current == person)

    def visible(
        self, context: Context | None, priority: str | None = None, *, include_snoozed: bool = False
    ) -> list[Pending]:
        person = self.people.person_id_for_user_id(context.user_id) if context else None
        return self.visible_for(person, priority, include_snoozed=include_snoozed)

    def visible_for(self, person: str | None, priority: str | None, *, include_snoozed: bool = False) -> list[Pending]:
        items = [
            item
            for item in self.items.values()
            if item.person in (None, person)
            and (not priority or item.priority == priority)
            and (include_snoozed or item.status != "snoozed")
        ]
        return sorted(items, key=lambda item: (-PRIORITY_VALUES.get(item.priority, 0), item.created))

    def snooze(self, items: list[Pending], duration: dt.timedelta | None = None) -> None:
        """Acknowledge this alert until the next reminder. Expiry always takes precedence."""
        now = dt_util.utcnow()
        for item in items:
            delay = duration if duration is not None else dt.timedelta(seconds=item.default_snooze)
            item.remind_at = (now + delay).isoformat()
        self.change(items, "snoozed")

    def acknowledge_delivery(
        self, send_id: str, context: Context, person: str | None, *, snooze: bool, duration: dt.timedelta | None
    ) -> None:
        if not context.user_id or (person and not self.can_access(person, context)):
            return
        items = [
            i for i in self.visible(context, include_snoozed=True) if send_id == i.revision or send_id in i.reminder_ids
        ]
        if snooze or duration is not None:
            self.snooze(items, duration)
        else:
            self.change(items, "acknowledged")

    def change(self, items: list[Pending], action: str) -> None:
        if not items:
            return
        if action == "read":
            self._change([item for item in items if not item.read], "read")
            self._change([item for item in items if item.clear_on_read], "acknowledged")
        else:
            self._change(items, action)
        self._schedule()

    def clearable(self, context: Context | None) -> list[Pending]:
        """Require a specific request to clear a critical notification."""
        return [item for item in self.visible(context) if item.priority != PRIORITY_CRITICAL]

    def mobile_action(self, button: str, context: Context) -> None:
        # A button in an old push must never acknowledge a newer message under the same id.
        action, _, revision = button.partition("_")
        items = [
            item
            for item in self.visible(context, include_snoozed=True)
            if (item.revision == revision or revision in item.reminder_ids) and item.mobile_ack
        ]
        if action == "snooze":
            self.snooze(items)
        elif action in ("acknowledged", "dismissed"):
            self.change(items, action)


PENDING_ACTIONS = {
    "get_pending_notifications": "list",
    "get_notification_history": "history",
    "snooze_notification": "snooze",
    "resume_notification": "resumed",
    "mark_notification_read": "read",
    "acknowledge_notification": "acknowledged",
    "dismiss_notification": "dismissed",
    "dismiss_all_notifications": "clear",
}


def pending_options(data: dict[str, Any], message: str, target: object, inbox: Inbox) -> dict[str, Any] | None:
    """Only the typed supernotify.notify action opts in. Leave transport-specific nested data alone."""
    if not data.pop("persistent", False):
        return None
    key = data.pop("notification_id", "").strip()
    if not key or not message.strip():
        raise ServiceValidationError("Persistent messages need a notification_id and message")
    audience = data.pop("pending_for", None)
    if not audience and (target or data.get("recipients")):
        raise ServiceValidationError("For targeted messages set pending_for to household or a person entity")
    people = audience if isinstance(audience, list) else [audience]
    if not people or len(set(people)) != len(people):
        raise ServiceValidationError("Provide one or more distinct recipients")
    if people == ["household"]:
        people = [None]
    if any(p is not None and (p not in inbox.people.people or not inbox.people.people[p].enabled) for p in people):
        raise ServiceValidationError("Unknown or disabled pending notification recipient")
    inbox.validate_audience(key, people)
    expiry = data.pop("expires_in", None)
    delay = data.pop("remind_in", None)
    route = data.pop("reminder_delivery", None)
    if expiry is not None and expiry.total_seconds() <= 0:
        raise ServiceValidationError("expires_in must be positive")
    if delay is not None and (not route or delay.total_seconds() <= 0 or (expiry and delay >= expiry)):
        raise ServiceValidationError("Set a reminder delivery and a positive reminder interval before expiry")
    return {
        "notification_id": key,
        "person": people[0] if len(people) == 1 else people,
        "people": people,
        "expires_in": expiry,
        "remind_in": delay,
        "default_snooze": data.pop("default_snooze", None),
        "reminder_delivery": route,
        "mobile_ack": data.pop("mobile_ack", False),
        "clear_on_read": data.pop("clear_on_read", False),
    }
