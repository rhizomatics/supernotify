"""Following a delivery up once it has been sent - for now, whether it arrived (`confirm_receipt`).

The Android companion app fires `mobile_app_notification_received` when a notification sent with
`confirmation: true` arrives. A delivery waits for those receipts, and when they don't come in
time, falls back to the deliveries in its `fallback:` list, as if it had failed. Nothing is kept
across restarts: a wait still open when Supernotify unloads is abandoned, without falling back.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from functools import partial
from typing import TYPE_CHECKING, Any

from .const import (
    CONF_CONFIRM_RECEIPT,
    CONF_WAIT,
    CONF_WHEN,
    RECEIPT_ABANDONED,
    RECEIPT_NO_RECEIPT,
    RECEIPT_PENDING,
    RECEIPT_RECEIVED,
    WHEN_ANY_MISSING,
)

if TYPE_CHECKING:
    import datetime as dt
    from collections.abc import Callable, Coroutine

    from homeassistant.core import CALLBACK_TYPE, Event

    from .hass_api import HomeAssistantAPI
    from .notification import Notification

    OnDone = Callable[[Notification], Coroutine[Any, Any, None]]
    OnNoReceipt = Callable[[Notification, str], Coroutine[Any, Any, None]]

_LOGGER = logging.getLogger(__name__)


@dataclass
class ReceiptWait:
    """Waiting for the devices a delivery was sent to say it arrived"""

    notification_id: str
    delivery: str
    conf: dict[str, Any]
    tag: str
    # the companion app's own device id, which its receipts carry, to the device's mobile_app_id
    awaited: dict[str, str] = field(default_factory=dict)
    received: set[str] = field(default_factory=set)
    # None until the delivery is done and the wait starts
    status: str | None = None
    cancel: CALLBACK_TYPE | None = None
    # over, including any fallback for it
    done: bool = False

    def met(self) -> bool:
        if self.conf[CONF_WHEN] == WHEN_ANY_MISSING:
            return self.received >= set(self.awaited)
        return bool(self.received)

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            CONF_WAIT: self.conf[CONF_WAIT],
            CONF_WHEN: self.conf[CONF_WHEN],
            "awaited": sorted(self.awaited.values()),
            "received": sorted(self.awaited[d] for d in self.received),
            # filled in once the wait is over without the receipts it needed
            "missing": sorted(m for d, m in self.awaited.items() if d not in self.received)
            if self.status == RECEIPT_NO_RECEIPT
            else [],
        }


class ReceiptTracker:
    """The receipt waits of every notification whose deliveries are still being followed up"""

    def __init__(self, hass_api: HomeAssistantAPI) -> None:
        self.hass_api: HomeAssistantAPI = hass_api
        self._waits: dict[str, dict[str, ReceiptWait]] = {}
        self._notifications: dict[str, Notification] = {}
        self._on_no_receipt: dict[str, OnNoReceipt] = {}
        self._on_done: dict[str, OnDone] = {}
        # set on unload, after which nothing more is waited for
        self.closed: bool = False

    def expect(
        self,
        notification_id: str,
        delivery_name: str,
        conf: dict[str, Any],
        tag: str,
        app_device_id: str,
        mobile_app_id: str,
    ) -> None:
        """Wait for a receipt from this device - called before sending to it, as a receipt can come
        back before the rest of the notification has gone"""
        if self.closed:
            return
        waits: dict[str, ReceiptWait] = self._waits.setdefault(notification_id, {})
        wait: ReceiptWait = waits.setdefault(delivery_name, ReceiptWait(notification_id, delivery_name, conf, tag))
        wait.awaited[app_device_id] = mobile_app_id

    def forget_device(self, notification_id: str, delivery_name: str, app_device_id: str) -> None:
        """Stop waiting for a device that the notification couldn't be sent to"""
        waits: dict[str, ReceiptWait] = self._waits.get(notification_id, {})
        wait: ReceiptWait | None = waits.get(delivery_name)
        if wait is None:
            return
        wait.awaited.pop(app_device_id, None)
        wait.received.discard(app_device_id)
        if not wait.awaited:
            del waits[delivery_name]
            if not waits:
                del self._waits[notification_id]

    def start(self, notification: Notification, on_no_receipt: OnNoReceipt, on_done: OnDone) -> bool:
        """Start the clock on each of this notification's waits, once delivered, returning whether
        any is still open. `on_no_receipt` is called for each delivery whose wait runs out, and
        `on_done` once all are over"""
        waits: dict[str, ReceiptWait] | None = self._waits.get(notification.id)
        if not waits or self.closed:
            return False
        self._notifications[notification.id] = notification
        for wait in waits.values():
            if wait.met():
                wait.status = RECEIPT_RECEIVED
                wait.done = True
            else:
                wait.status = RECEIPT_PENDING
                wait.cancel = self.hass_api.call_later(wait.conf[CONF_WAIT], partial(self._expired, wait))
            self._publish(wait)
        if not self._open(notification.id):
            self._forget(notification.id)
            return False
        self._on_no_receipt[notification.id] = on_no_receipt
        self._on_done[notification.id] = on_done
        return True

    async def on_receipt(self, event: Event) -> None:
        """A device saying a notification arrived - matched by tag and device, so a tag that two
        notifications still waiting share is confirmed for both"""
        tag: str | None = event.data.get("tag")
        device_id: str | None = event.data.get("device_id")
        if not tag or not device_id:
            return
        for notification_id, waits in list(self._waits.items()):
            for wait in waits.values():
                if wait.tag != tag or device_id not in wait.awaited or wait.status not in (None, RECEIPT_PENDING):
                    continue
                _LOGGER.debug("SUPERNOTIFY %s received %s for %s", wait.awaited[device_id], tag, wait.delivery)
                wait.received.add(device_id)
                if wait.status == RECEIPT_PENDING and wait.met():
                    if wait.cancel is not None:
                        wait.cancel()
                        wait.cancel = None
                    wait.status = RECEIPT_RECEIVED
                    wait.done = True
                    self._publish(wait)
            if not self._open(notification_id):
                await self._finish(notification_id)

    async def _expired(self, wait: ReceiptWait, _now: dt.datetime) -> None:
        if wait.status != RECEIPT_PENDING:
            return  # already over, the timer was due as a receipt came in, or on unload
        wait.cancel = None
        wait.status = RECEIPT_NO_RECEIPT
        _LOGGER.info(
            "SUPERNOTIFY No receipt for %s of %s from %s",
            wait.delivery,
            wait.notification_id,
            wait.as_dict()["missing"],
        )
        self._publish(wait)
        try:
            await self._on_no_receipt[wait.notification_id](self._notifications[wait.notification_id], wait.delivery)
        finally:
            wait.done = True
            if not self._open(wait.notification_id):
                await self._finish(wait.notification_id)

    def abandon(self) -> None:
        """Stop waiting, on unload - each notification is still archived, without falling back"""
        self.closed = True
        for notification_id, on_done in list(self._on_done.items()):
            notification: Notification = self._notifications[notification_id]
            for wait in self._waits[notification_id].values():
                if wait.cancel is not None:
                    wait.cancel()
                    wait.cancel = None
                if wait.status == RECEIPT_PENDING:
                    wait.status = RECEIPT_ABANDONED
                    self._publish(wait)
                wait.done = True
            self.hass_api.create_task(on_done(notification), f"supernotify_tracking_{notification_id}")
        self._waits.clear()
        self._notifications.clear()
        self._on_no_receipt.clear()
        self._on_done.clear()

    def _open(self, notification_id: str) -> bool:
        return any(not w.done for w in self._waits.get(notification_id, {}).values())

    def _publish(self, wait: ReceiptWait) -> None:
        notification: Notification | None = self._notifications.get(wait.notification_id)
        if notification is not None:
            notification.tracking[wait.delivery] = {CONF_CONFIRM_RECEIPT: wait.as_dict()}

    def _forget(self, notification_id: str) -> None:
        self._waits.pop(notification_id, None)
        self._notifications.pop(notification_id, None)
        self._on_no_receipt.pop(notification_id, None)
        self._on_done.pop(notification_id, None)

    async def _finish(self, notification_id: str) -> None:
        if notification_id not in self._on_done:
            return  # already finished, or abandoned while a fallback ran
        notification: Notification = self._notifications[notification_id]
        on_done: OnDone = self._on_done[notification_id]
        self._forget(notification_id)
        await on_done(notification)
