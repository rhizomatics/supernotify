"""Supernotify service, extending BaseNotificationService"""

from __future__ import annotations

import json
import logging
from contextvars import ContextVar
from dataclasses import asdict
from traceback import format_exception
from typing import TYPE_CHECKING, Any

from homeassistant.const import (
    EVENT_HOMEASSISTANT_STOP,
)
from homeassistant.core import (
    Context as HAContext,
)
from homeassistant.core import (
    Event,
    HomeAssistant,
    callback,
)
from homeassistant.helpers.json import ExtendedJSONEncoder
from homeassistant.helpers.typing import ConfigType
from homeassistant.util import dt as dt_util

from .archive import NotificationArchive
from .common import DupeChecker, spoken_name
from .const import (
    ATTR_DATA,
    CONF_ACTION_GROUPS,
    CONF_ARCHIVE,
    CONF_CALLER_TEMPLATES,
    CONF_CAMERAS,
    CONF_DELIVERY,
    CONF_DELIVERY_CONTROL,
    CONF_DUPE_CHECK,
    CONF_HOUSEKEEPING,
    CONF_HOUSEKEEPING_TIME,
    CONF_MEDIA_MAX_SIZE,
    CONF_MEDIA_PATH,
    CONF_MEDIA_STORAGE_DAYS,
    CONF_MEDIA_URL_PREFIX,
    CONF_MOBILE_DISCOVERY,
    CONF_RECIPIENTS,
    CONF_RECIPIENTS_DISCOVERY,
    CONF_SCENARIO_CONTROL,
    CONF_SCENARIOS,
    CONF_SNAPSHOT_URL_LOCAL,
    CONF_SNOOZE,
    CONF_TEMPLATE_PATH,
    CONF_TRANSPORTS,
    DRY_RUN_LIVE,
    EVENT_MOBILE_APP_NOTIFICATION_ACTION,
    EVENT_MOBILE_APP_NOTIFICATION_RECEIVED,
    EVENT_NOTIFICATION,
    MEDIA_MAX_SIZE_DEFAULT,
    OVERRIDE_KIND_DELIVERY,
    OVERRIDE_KIND_RECIPIENT,
    OVERRIDE_KIND_SCENARIO,
    OVERRIDE_KIND_TRANSPORT,
    OVERRIDE_KINDS,
    PRIORITY_MEDIUM,
)
from .context import Context
from .delivery import DeliveryRegistry
from .exceptions import UncategorizedTargetError
from .hass_api import HomeAssistantAPI
from .live import LiveTracker
from .media_grab import MediaStorage
from .model import ConditionVariables, SuppressionReason
from .notification import Notification
from .pending import MOBILE_PREFIX, Inbox, Pending
from .people import PeopleRegistry, Recipient
from .scenario import ScenarioRegistry
from .schema import EnvelopeOutcome
from .sensor import SupernotifyCounterSensor
from .snoozer import Snoozer
from .static_config import TRANSPORTS

if TYPE_CHECKING:
    import datetime as dt
    from collections.abc import Iterable

    from .switch import Overridable, SupernotifyOverridableSwitch
    from .transport import Transport

_LOGGER = logging.getLogger(__name__)

# set while a notification is being delivered, and inherited by any task started from it, such
# as a non-blocking action call - see async_send_message()
_DELIVERING: ContextVar[bool] = ContextVar("supernotify_delivering", default=False)


class SupernotifyEngine:
    """Owns the Context/registries/transports and actually delivers notifications.

    This is the shared engine behind every entrypoint - notify.supernotify (via the
    SuperNotificationService legacy shim), supernotify.notify, and the NotifyEntity platform
    (RecipientNotifyEntity) - so it deliberately has no dependency on
    BaseNotificationService or anything else specific to the legacy notify platform. If/when
    HA core drops BaseNotificationService, only SuperNotificationService and its wiring in
    __init__.py need to go; this class and everything else built on it are unaffected.
    """

    def __init__(
        self,
        hass: HomeAssistant,
        deliveries: dict[str, dict[str, Any]] | None = None,
        template_path: str | None = None,
        media_path: str | None = None,
        media_url_prefix: str | None = None,
        archive: dict[str, Any] | None = None,
        housekeeping: dict[str, Any] | None = None,
        recipients_discovery: bool = True,
        mobile_discovery: bool = True,
        recipients: list[dict[str, Any]] | None = None,
        mobile_actions: dict[str, Any] | None = None,
        scenarios: dict[str, dict[str, Any]] | None = None,
        transport_configs: dict[str, Any] | None = None,
        cameras: list[dict[str, Any]] | None = None,
        dupe_check: dict[str, Any] | None = None,
        snooze: dict[str, Any] | None = None,
        scenario_control: dict[str, Any] | None = None,
        delivery_control: dict[str, Any] | None = None,
        media_max_size: int = MEDIA_MAX_SIZE_DEFAULT,
        snapshot_url_local: bool = False,
        caller_templates: bool = True,
    ) -> None:
        """Initialize the service."""
        self.last_notification: Notification | None = None
        # the full configuration it was built from, for supernotify.enquire_configuration - set by async_setup_entry
        self.full_config: dict[str, Any] = {}
        # the config entry's configuration now in use, by which an update needs a reload - see _async_update_listener
        self.applied_config: dict[str, Any] = {}
        self.housekeeping: dict[str, Any] = housekeeping or {}
        # The counts live only in these entities, which restore their own value across restarts;
        # sensor.py hands them to Home Assistant once its platform loads
        self.notifications_sensor = SupernotifyCounterSensor("notifications", "notifications")
        self.failures_sensor = SupernotifyCounterSensor("failures", "failures")
        # Every switch overriding a configured enabled flag, by unique_id - populated by switch.py
        # as each is added to Home Assistant
        self.override_switches: dict[str, SupernotifyOverridableSwitch] = {}
        hass_api = HomeAssistantAPI(hass)

        people_registry = PeopleRegistry(
            recipients or [], hass_api, discover=recipients_discovery, mobile_discovery=mobile_discovery
        )
        self.context = Context(
            hass_api,
            people_registry,
            ScenarioRegistry(scenarios or {}, scenario_control, people_registry),
            DeliveryRegistry(deliveries or {}, transport_configs or {}, TRANSPORTS, delivery_control=delivery_control),
            DupeChecker(dupe_check or {}),
            NotificationArchive(archive or {}, hass_api),
            MediaStorage(
                media_path,
                media_url_prefix=media_url_prefix,
                max_size=media_max_size,
                snapshot_url_local=snapshot_url_local,
                days=self.housekeeping.get(CONF_MEDIA_STORAGE_DAYS, 7),
            ),
            Snoozer(snooze),
            recipients or [],
            mobile_actions,
            # like the media and archive paths, relative to the Home Assistant config directory
            hass_api.config_path(template_path) if template_path else None,
            cameras=cameras,
            caller_templates=caller_templates,
        )
        # the live activities under way, kept apart from notifications, see live.py
        self.inbox = Inbox(hass_api, people_registry, self._remind)
        self.live = LiveTracker(hass_api, people_registry, self.context.delivery_registry, self.context.snoozer)

    async def initialize(self) -> None:
        await self.context.initialize()
        self.context.hass_api.initialize()
        await self.context.people_registry.initialize()
        await self.context.delivery_registry.initialize(self.context)
        self.context.people_registry.check_device_deliveries(self.context.delivery_registry.deliveries)
        await self.context.scenario_registry.initialize(
            self.context.delivery_registry,
            self.context.mobile_actions,
            self.context.hass_api,
        )
        await self.context.archive.initialize()
        await self.context.media_storage.initialize(self.context.hass_api)
        await self.context.snoozer.initialize(self.context.hass_api)
        await self.live.initialize()
        await self.inbox.initialize()

        # Every entity - switches, binary_sensors and counters - is a real platform entity, added
        # once this method returns (see __init__.py), and keeps its own state current
        action_events: dict[tuple[str, str], Transport] = {
            (d.transport.name, event_type): d.transport
            for d in self.context.delivery_registry.deliveries.values()
            if (event_type := d.transport.action_event(d.options))
        }
        for (_transport_name, event_type), transport in action_events.items():
            self.context.hass_api.subscribe_event(event_type, transport.on_action_event)
        self.context.hass_api.subscribe_event(EVENT_MOBILE_APP_NOTIFICATION_ACTION, self.on_pending_action)
        self.context.hass_api.subscribe_event(EVENT_MOBILE_APP_NOTIFICATION_RECEIVED, self.context.receipts.on_receipt)
        self.context.hass_api.subscribe_mobile_app_changes(
            self.on_mobile_app_change,
            is_tracked=lambda device_id: self.context.people_registry.owner_of_device(device_id) is not None,
        )

        housekeeping_schedule = self.housekeeping.get(CONF_HOUSEKEEPING_TIME)
        if housekeeping_schedule:
            _LOGGER.info("SUPERNOTIFY Setting up housekeeping schedule at: %s", housekeeping_schedule)
            self.context.hass_api.subscribe_time(
                housekeeping_schedule.hour,
                housekeeping_schedule.minute,
                housekeeping_schedule.second,
                self.async_nightly_tasks,
            )
        else:
            _LOGGER.info(
                "SUPERNOTIFY Housekeeping disabled. Storage must be manually managed if using attachments or image snapshots"
            )

        self.context.hass_api.subscribe_event(EVENT_HOMEASSISTANT_STOP, self.async_shutdown)

    async def async_shutdown(self, event: Event) -> None:
        _LOGGER.info("SUPERNOTIFY Shutting down, %s (%s)", event.event_type, event.time_fired)
        self.shutdown()

    def shutdown(self) -> None:
        self.context.receipts.abandon()
        self.inbox.shutdown()
        self.live.shutdown()
        for scenario in self.context.scenario_registry.scenarios.values():
            scenario.unload_conditions()
        for delivery in self.context.delivery_registry.deliveries.values():
            delivery.unload_conditions()
        self.context.hass_api.disconnect()
        _LOGGER.info("SUPERNOTIFY Shut down")

    @property
    def counter_sensors(self) -> list[SupernotifyCounterSensor]:
        return [self.notifications_sensor, self.failures_sensor]

    @property
    def sent(self) -> int:
        return self.notifications_sensor.count

    @property
    def failures(self) -> int:
        return self.failures_sensor.count

    def keep_pending(
        self,
        pending: dict[str, Any],
        revision: str,
        message: str,
        title: str | None,
        priority: str,
        *,
        delivered: set[str] | None = None,
    ) -> None:
        """Share one lifecycle across standalone messages and successful live deliveries."""
        now = dt_util.utcnow()
        expiry = pending["expires_in"]
        delay = pending["remind_in"]
        route = pending["reminder_delivery"]
        if route and delivered is not None and route not in delivered:
            _LOGGER.warning("SUPERNOTIFY Skipping reminder route without a successful initial delivery")
            route = None
        self.inbox.put(
            Pending(
                notification_id=pending["notification_id"],
                revision=revision,
                message=message,
                title=title or "",
                priority=priority,
                person=None,
                created=now.isoformat(),
                expires=(now + expiry).isoformat() if expiry else None,
                clear_on_read=pending["clear_on_read"],
                mobile_ack=pending["mobile_ack"],
                default_snooze=(pending["default_snooze"] or self.context.snoozer.snooze_period).total_seconds(),
                remind_at=(now + delay).isoformat() if delay and route else None,
                reminder_delivery=route,
            ),
            pending["people"],
        )

    async def _remind(self, item: Pending) -> str | None:
        """Re-use one successful route without exposing private content or creating a new inbox item."""
        if item.reminder_delivery not in self.context.delivery_registry.enabled_deliveries:
            return None
        if item.person:
            recipient = self.context.people_registry.people.get(item.person)
            if recipient is None or not recipient.enabled:
                return None
        result = await self.async_send_message(
            "A message is waiting.",
            target=item.person,
            reminder=item,
            data={
                "delivery": [item.reminder_delivery],
                "priority": item.priority,
                "delivery_selection": "fixed",
                "force_resend": True,
                "data": {"instance_id": item.notification_id},
            },
        )
        return result.id if result and result.delivered else None

    async def async_send_message(
        self,
        message: str = "",
        title: str | None = None,
        target: list[str] | str | dict[str, Any] | None = None,
        context: HAContext | None = None,
        via_notify: str | None = None,
        pending: dict[str, Any] | None = None,
        reminder: Pending | None = None,
        **kwargs: Any,
    ) -> Notification | None:
        """Send a message via chosen transport, returning the notification, if one could be made

        `via_notify` is the `notify.*` entity or action of this integration's own that the message
        came in through. It's refused while a notification is being delivered, since that can only
        be a delivery calling back into Supernotify, which could otherwise go round in a loop.
        """
        if via_notify and _DELIVERING.get():
            _LOGGER.warning(
                "SUPERNOTIFY Ignoring %s, called while delivering a notification, to avoid a loop", via_notify
            )
            return None
        data = kwargs.get(ATTR_DATA, {})
        notification = None
        _LOGGER.debug("SUPERNOTIFY Message: %s, target: %s, data: %s", message, target, data)

        if context is None:
            # only reachable when async_send_message is invoked directly rather than via a
            # registered action (e.g. SuperNotificationService._async_notify_message_service, or
            # supernotify.notify in async_setup_supplemental_actions) - without this fallback,
            # downstream service calls for this notification would each get their own
            # unrelated Context, leaving them unlinked in the logbook/recorder
            _LOGGER.debug("SUPERNOTIFY No context supplied, generating new one")
            context = HAContext()

        try:
            notification = Notification(self.context, message, title, target, action_data=data, ha_context=context)
            if pending:
                notification.pending_for = pending["person"]
                notification.pending_id = pending["notification_id"]
                notification._mobile_ack = pending["mobile_ack"]
            elif reminder:
                notification.pending_for = reminder.person
                notification.pending_id = reminder.notification_id
                notification._mobile_ack = reminder.mobile_ack
            await notification.initialize()
            delivering = _DELIVERING.set(True)
            try:
                delivered = await notification.deliver()
            finally:
                _DELIVERING.reset(delivering)
            if delivered:
                if notification.dry_run == DRY_RUN_LIVE:
                    self.notifications_sensor.increment()
            elif notification.failed:
                _LOGGER.error(
                    "SUPERNOTIFY Failed to deliver %s, error count %s", notification.id, notification.error_count
                )
            else:
                if notification.delivered == 0:
                    codes: list[SuppressionReason] = notification._skip_reasons
                    reason: str = ",".join(str(code) for code in codes)
                    if notification.no_delivery_reason:
                        reason = f"{reason} ({notification.no_delivery_reason})"
                    # a dupe, or what the configuration says should happen, isn't a problem
                    unexpected: list[SuppressionReason] = [
                        code for code in codes if code != SuppressionReason.DUPE and not code.is_rule
                    ]
                    if len(unexpected) < len(codes) and not notification.missed:
                        # nor is a delivery nobody asked for having no target, when others did
                        unexpected = [code for code in unexpected if code != SuppressionReason.NO_TARGET]
                    problem: bool = not codes or bool(unexpected)
                else:
                    problem = True
                    reason = "No delivery envelopes generated"
                if problem:
                    _LOGGER.warning("SUPERNOTIFY No deliveries made for %s: %s", notification.id, reason)
                else:
                    _LOGGER.info("SUPERNOTIFY Deliveries suppressed for %s: %s", notification.id, reason)

        except Exception as err:
            # fault barrier of last resort, integration failures should be caught within envelope delivery
            _LOGGER.exception("SUPERNOTIFY Failed to send message %s", message)
            self.failures_sensor.increment()
            if notification is not None:
                notification._delivery_error = format_exception(err)

        if notification is None:
            _LOGGER.warning("SUPERNOTIFY NULL Notification, %s", message)
        else:
            if notification.dry_run == DRY_RUN_LIVE:
                if pending and notification.delivered:
                    self.keep_pending(
                        pending,
                        notification.id,
                        notification.message or message,
                        title,
                        notification.priority,
                        delivered={e.delivery.name for e in notification.delivered_envelopes},
                    )
                self.last_notification = notification
                self._record_delivery_outcomes(notification)
                if not self.context.receipts.start(notification, self._async_no_receipt, self._async_tracking_done):
                    # otherwise archived once it is known whether the deliveries arrived
                    await self.context.archive.archive(notification)
                self.context.hass_api.fire_event(
                    EVENT_NOTIFICATION,
                    {
                        "notification_id": notification.id,
                        "summary": ""
                        if notification.pending_for
                        else (notification._title or notification.message or "")[:100],
                        "outcome": str(notification.outcome()),
                        "deliveries": sorted({e.delivery.name for e in notification.delivered_envelopes}),
                    },
                    context=context,
                )
            _LOGGER.debug(
                "SUPERNOTIFY %s deliveries, %s failed, %s skipped, %s missed, %s suppressed",
                notification.delivered,
                notification.failed,
                notification.skipped,
                notification.missed,
                notification.suppressed,
            )
            if notification.uncategorized_targets:
                # raised only now, at the very end - every target that could be delivered
                # already has been, so one uncategorized target must never get in the way
                # of the rest of the notification going out
                raise UncategorizedTargetError(notification.delivered, notification.uncategorized_targets)
        return notification

    async def _async_no_receipt(self, notification: Notification, delivery_name: str) -> None:
        """A delivery whose receipt wait ran out falls back, as if it had failed - recorded only on
        the fallbacks, as the other deliveries may have sent newer notifications since"""
        delivering = _DELIVERING.set(True)
        try:
            tried: list[str] = await notification.fall_back_no_receipt(delivery_name)
        finally:
            _DELIVERING.reset(delivering)
        if tried:
            self._record_delivery_outcomes(notification, only=tried)

    async def _async_tracking_done(self, notification: Notification) -> None:
        """Archive a notification once every receipt wait of its deliveries is over"""
        await self.context.archive.archive(notification)

    @callback
    def refresh_entities(self) -> None:
        """Re-publish the current state of every entity SuperNotify provides.

        Entities are only refreshed once added to Home Assistant, so this is a safe no-op for any
        whose platform hasn't loaded (e.g. in tests that build SupernotifyEngine directly without
        a config entry). Must run in the event loop, as it writes entity state.
        """
        self.notifications_sensor.refresh()
        self.failures_sensor.refresh()
        self.context.scenario_registry.async_refresh_scenario_states()
        for entity in self.context.people_registry.recipient_entities():
            entity.async_write_ha_state()
        for legacy_entity in self.context.delivery_registry.legacy_entities():
            legacy_entity.async_write_ha_state()
        for switch in self.override_switches.values():
            switch.async_write_ha_state()

    @callback
    def _record_delivery_outcomes(self, notification: Notification, only: Iterable[str] | None = None) -> None:
        """Keep on each delivery, or `only` these, when it last sent and how this live notification
        went for it, and show it on the delivery's switch"""
        try:
            now = dt_util.utcnow()
            registry = self.context.delivery_registry
            for name, (outcome, reason) in notification.delivery_outcomes().items():
                delivery = registry.deliveries.get(name)
                if delivery is None or (only is not None and name not in only):
                    continue
                delivery.record_outcome(
                    str(outcome), at=now, sent=outcome == EnvelopeOutcome.SUCCESS, skip_reason=reason
                )
                switch = self.override_switches.get(f"{OVERRIDE_KIND_DELIVERY}_{name}")
                if switch is not None:
                    switch.async_write_ha_state()
        except Exception:
            _LOGGER.exception("SUPERNOTIFY Failed to record delivery outcomes for %s", notification.id)

    def _overridables(self, kind: str) -> Iterable[Overridable]:
        overridables: dict[str, Iterable[Overridable]] = {
            OVERRIDE_KIND_SCENARIO: self.context.scenario_registry.scenarios.values(),
            OVERRIDE_KIND_RECIPIENT: self.context.people_registry.people.values(),
            OVERRIDE_KIND_DELIVERY: self.context.delivery_registry.deliveries.values(),
            OVERRIDE_KIND_TRANSPORT: self.context.delivery_registry.transports.values(),
        }
        return overridables[kind]

    @callback
    def reset_overrides(
        self, kinds: Iterable[str] = OVERRIDE_KINDS, context: HAContext | None = None
    ) -> dict[str, list[str]]:
        """Put everything switched on or off at runtime back to its configured enabled state,
        returning the names reset for each kind. The state changes are attributed to `context`,
        the action call or button press asking for the reset, if given.

        Walks the scenarios, recipients, deliveries and transports themselves rather than their
        switches, so one whose switch is disabled in the entity registry is reset too.
        """
        reset: dict[str, list[str]] = {}
        for kind in kinds:
            names = reset[kind] = []
            for item in self._overridables(kind):
                if item.enabled == item.config_enabled:
                    continue
                switch = self.override_switches.get(f"{kind}_{item.name}")
                if switch is not None:
                    switch.async_set_enabled(item.config_enabled, context)
                else:
                    item.enabled = item.config_enabled
                    self._async_refresh_related(kind, item.name, context)
                names.append(item.name)
        return reset

    @callback
    def _async_refresh_related(self, kind: str, name: str, context: HAContext | None = None) -> None:
        """Re-publish the binary_sensor following the enabled flag of something with no switch
        to do it - the same as that switch's own _refresh_related()."""
        if kind == OVERRIDE_KIND_SCENARIO:
            self.context.scenario_registry.async_refresh_entity(name, context)
        elif kind == OVERRIDE_KIND_RECIPIENT:
            self.context.people_registry.async_refresh_entity(name)
        else:
            self.context.delivery_registry.async_refresh_entity(f"{kind}_{name}")

    def enquire_implicit_deliveries(self) -> dict[str, Any]:
        v: dict[str, list[str]] = {}
        for t in self.context.delivery_registry.transports:
            for d in self.context.delivery_registry.implicit_deliveries:
                if d.transport.name == t:
                    v.setdefault(t, [])
                    v[t].append(d.name)
        return v

    def enquire_deliveries_by_scenario(self) -> dict[str, dict[str, list[str]]]:
        return {
            name: {
                "enabled": scenario.enabling_deliveries(),
                "disabled": scenario.disabling_deliveries(),
                "applies": scenario.relevant_deliveries(),
            }
            for name, scenario in self.context.scenario_registry.scenarios.items()
            if scenario.enabled
        }

    async def enquire_occupancy(self) -> dict[str, list[dict[str, Any]]]:
        occupancy = self.context.people_registry.determine_occupancy()
        return {k: [v.as_dict() for v in vs] for k, vs in occupancy.items()}

    async def enquire_active_scenarios(self) -> list[str]:
        occupiers: dict[str, list[Recipient]] = self.context.people_registry.determine_occupancy()
        cvars = ConditionVariables([], [], [], PRIORITY_MEDIUM, occupiers, None, None)
        return [s.name for s in self.context.scenario_registry.scenarios.values() if s.evaluate(cvars)]

    async def trace_active_scenarios(self) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
        occupiers: dict[str, list[Recipient]] = self.context.people_registry.determine_occupancy()
        cvars = ConditionVariables([], [], [], PRIORITY_MEDIUM, occupiers, None, None)

        def safe_json(v: Any) -> Any:  # ruff: ignore[any-type]
            return json.loads(json.dumps(v, cls=ExtendedJSONEncoder))

        enabled = []
        disabled = []
        dcvars = asdict(cvars)
        for s in self.context.scenario_registry.scenarios.values():
            if await s.trace(cvars):
                enabled.append(safe_json(s.attributes(include_trace=True)))
            else:
                disabled.append(safe_json(s.attributes(include_trace=True)))
        return enabled, disabled, dcvars

    def enquire_scenarios(self) -> dict[str, dict[str, Any]]:
        return {
            s.name: s.attributes(include_condition=False) for s in self.context.scenario_registry.scenarios.values()
        }

    def enquire_snoozes(self) -> list[dict[str, Any]]:
        return self.context.snoozer.export()

    def clear_snoozes(self) -> int:
        return self.context.snoozer.clear()

    def tag_matches(self, tag: str) -> list[str]:
        """The scenarios and entities a tag snooze would cover now, as scenario names and entity_ids"""
        wanted: str = spoken_name(tag)
        scenarios: list[str] = [s for s in self.context.scenario_registry.scenarios if spoken_name(s) == wanted]
        return scenarios + self.context.hass_api.entity_ids_named(tag)

    def enquire_recipients(self) -> list[dict[str, Any]]:
        return [p.as_dict() for p in self.context.people_registry.people.values()]

    @callback
    def on_pending_action(self, event: Event) -> None:
        action = event.data.get("action")
        if isinstance(action, str) and action.startswith(MOBILE_PREFIX):
            self.inbox.mobile_action(action.removeprefix(MOBILE_PREFIX), event.context)

    @callback
    async def on_mobile_app_change(self) -> None:
        _LOGGER.info("SUPERNOTIFY Mobile app devices changed, rediscovering")
        self.context.people_registry.refresh_mobile_devices()
        self.context.snoozer.purge_snoozes()

    async def async_nightly_tasks(self, now: dt.datetime) -> None:
        _LOGGER.info("SUPERNOTIFY Housekeeping starting as scheduled at %s", now)
        await self.context.archive.cleanup()
        self.context.snoozer.purge_snoozes()
        self.live.purge()
        await self.context.media_storage.cleanup()
        _LOGGER.info("SUPERNOTIFY Housekeeping completed")


def build_supernotify_engine(hass: HomeAssistant, config: ConfigType) -> SupernotifyEngine:
    """Construct a SupernotifyEngine from a fully validated FULL_CONFIG_SCHEMA config dict.

    Used by the config-entry setup (async_setup_entry in __init__.py), the sole owner of
    registering notify.supernotify.
    """
    return SupernotifyEngine(
        hass,
        deliveries=config[CONF_DELIVERY],
        template_path=config[CONF_TEMPLATE_PATH],
        media_path=config[CONF_MEDIA_PATH],
        media_url_prefix=config.get(CONF_MEDIA_URL_PREFIX),
        archive=config[CONF_ARCHIVE],
        housekeeping=config[CONF_HOUSEKEEPING],
        mobile_discovery=config[CONF_MOBILE_DISCOVERY],
        recipients_discovery=config[CONF_RECIPIENTS_DISCOVERY],
        recipients=config[CONF_RECIPIENTS],
        mobile_actions=config[CONF_ACTION_GROUPS],
        scenarios=config[CONF_SCENARIOS],
        transport_configs=config[CONF_TRANSPORTS],
        cameras=config[CONF_CAMERAS],
        dupe_check=config[CONF_DUPE_CHECK],
        snooze=config[CONF_SNOOZE],
        scenario_control=config.get(CONF_SCENARIO_CONTROL),
        delivery_control=config.get(CONF_DELIVERY_CONTROL),
        media_max_size=config.get(CONF_MEDIA_MAX_SIZE, MEDIA_MAX_SIZE_DEFAULT),
        snapshot_url_local=config.get(CONF_SNAPSHOT_URL_LOCAL, False),
        caller_templates=config.get(CONF_CALLER_TEMPLATES, True),
    )
