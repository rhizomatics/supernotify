from __future__ import annotations

import asyncio
import datetime as dt
import logging
from dataclasses import dataclass
from traceback import format_exception
from typing import TYPE_CHECKING, Any, cast

import homeassistant.util.dt as dt_util
from homeassistant.const import ATTR_DEVICE_ID, ATTR_ENTITY_ID, CONF_EXCLUDE, CONF_URL
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.trace import trace_id_get
from homeassistant.util.ulid import ulid_now

from custom_components.supernotify.delivery import DeliveryProvenance
from custom_components.supernotify.schema import SelectionRank

from .archive import ArchivableObject
from .common import canonical_priority, ensure_list, nullable_ensure_list, sanitize, spoken_name, tracker_key
from .compat import humanize, vol
from .const import (
    ATTR_ACTION_GROUPS,
    ATTR_ACTIONS,
    ATTR_DATA,
    ATTR_DEBUG,
    ATTR_DELIVERY,
    ATTR_DELIVERY_SELECTION,
    ATTR_DRY_RUN,
    ATTR_FORCE_RESEND,
    ATTR_IMAGE,
    ATTR_INCLUDE_IDLE_DEVICES,
    ATTR_MEDIA,
    ATTR_MEDIA_CAMERA_ENTITY_ID,
    ATTR_MEDIA_CLIP_URL,
    ATTR_MEDIA_SNAPSHOT_URL,
    ATTR_MESSAGE_HTML,
    ATTR_MOBILE_APP_ID,
    ATTR_PERSON_ID,
    ATTR_PRIORITY,
    ATTR_RECIPIENTS,
    ATTR_SCENARIOS_APPLY,
    ATTR_SCENARIOS_CONSTRAIN,
    ATTR_SCENARIOS_REQUIRE,
    ATTR_SOURCE,
    ATTR_SPOKEN_MESSAGE,
    ATTR_TRACKER_DEVICE_ID,
    ATTR_TRACKER_ID,
    ATTR_TRACKING,
    ATTR_VIDEO,
    CONF_CONFIRM_RECEIPT,
    DELIVERY_SELECTION_EXPLICIT,
    DELIVERY_SELECTION_FIXED,
    DELIVERY_SELECTION_IMPLICIT,
    DRY_RUN_LIVE,
    DRY_RUN_SIMULATE,
    INCLUSION_DEFAULT,
    PRIORITY_CRITICAL,
    PRIORITY_MEDIUM,
    PRIORITY_VALUES,
    TARGET_USE_FIXED,
    TARGET_USE_MERGE_ALWAYS,
    TARGET_USE_MERGE_ON_DELIVERY_TARGETS,
    TARGET_USE_ON_NO_ACTION_TARGETS,
    TARGET_USE_ON_NO_DELIVERY_TARGETS,
)
from .envelope import Envelope
from .media_grab import snap_notification_image as _snap_notification_image
from .media_grab import snapshot_sources
from .model import (
    ConditionVariables,
    DebugTrace,
    DeliveryCustomization,
    SuppressionReason,
    Target,
    TargetRequired,
    TransportFeature,
)
from .schema import (
    ACTION_DATA_SCHEMA,
    CONFIRM_RECEIPT_SCHEMA,
    STRICT_ACTION_DATA_SCHEMA,
    DeliveryOutcome,
    EnvelopeOutcome,
    OutcomeSelection,
)
from .source import Source, parse_source
from .target import TargetEntityCategory

if TYPE_CHECKING:
    from homeassistant.core import Context as HAContext

    from .context import Context
    from .delivery import Delivery, DeliveryRegistry
    from .hass_api import HomeAssistantAPI
    from .media_grab import SnappedImage
    from .people import PeopleRegistry, Recipient
    from .scenario import Scenario
    from .transport import (
        Transport,
    )

_LOGGER = logging.getLogger(__name__)

_VERSION: str = "unknown"


def set_version(version: str) -> None:
    """Called once from async_setup_entry with the integration's manifest version.

    Avoids a blocking manifest.json read on the event loop at import time.
    """
    global _VERSION
    _VERSION = version


# supernotify specific data items not to be passed to transports in data
# the existence of this is probably an indication of something not quite right

type DeliveryName = str


@dataclass
class DeliveryTargetOverride:
    fixed: list[str]
    include: list[str]
    exclude: list[str]

    def as_dict(self, **_kwargs: Any) -> dict[str, Any]:
        return {"fixed": self.fixed, "include": self.include, "exclude": self.exclude}


def _original_trace() -> dict[str, str] | None:
    """The automation or script run in progress when the notification was made, for a link to its trace.

    Home Assistant sets this for the task an automation or script runs in, and the tasks and event
    listeners it starts, and never clears it, so it is the run in progress rather than proof of the
    sender - compare its trace's context with `original_context` to be sure. There's none for a call
    from the developer tools, the API or another integration's own task, and an automation without an
    `id` gets one keyed `automation.None` but no stored trace to link to"""
    trace_id: tuple[str, str] | None = trace_id_get()
    if trace_id is None or trace_id[0].endswith(".None"):
        return None
    return {"key": trace_id[0], "run_id": trace_id[1]}


class Notification(ArchivableObject):
    def __init__(
        self,
        context: Context,
        message: str | None = None,
        title: str | None = None,
        target: list[str] | str | dict[str, Any] | None = None,
        action_data: dict[str, Any] | None = None,
        ha_context: HAContext | None = None,
    ) -> None:
        self.created: dt.datetime = dt.datetime.now(tz=dt_util.get_default_time_zone())
        # taken out of the data before anything else has it, so it can't reach a transport or a debug trace as given
        self.source: Source = {}
        if action_data and ATTR_SOURCE in action_data:
            action_data = dict(action_data)
            self.source = parse_source(action_data.pop(ATTR_SOURCE), context.hass_api)
        self.debug_trace: DebugTrace = DebugTrace(
            message=message,
            title=title,
            data=action_data,
            target=target,
            debug=bool((action_data or {}).get(ATTR_DEBUG, False)),
        )
        self.message: str | None = message
        self.context: Context = context
        self.ha_context: HAContext | None = ha_context
        self.original_trace: dict[str, str] | None = _original_trace()
        self._senders: list[str] | None = None
        self.people_registry: PeopleRegistry = context.people_registry
        self.delivery_registry: DeliveryRegistry = context.delivery_registry
        action_data = action_data or {}

        if action_data.get(ATTR_RECIPIENTS) and not isinstance(target, dict):
            _LOGGER.warning(
                "SUPERNOTIFY recipients key in notify action data deprecated, list recipients in target instead"
            )
            target = ensure_list(target) + ensure_list(action_data.get(ATTR_RECIPIENTS))

        # what to leave out of the target, from the target selector's 'Exclude target' in Home
        # Assistant 2026.11 - resolved on first use, see _without_excluded()
        self._exclude: dict[str, Any] | None = None
        self._excluded: Target | None = None
        if isinstance(target, dict) and CONF_EXCLUDE in target:
            target = dict(target)
            self._exclude = target.pop(CONF_EXCLUDE) or None

        # an explicitly empty list of targets is a choice to have none, so the recipients aren't
        # used by default, leaving only targets from deliveries and scenarios. A missing or blank
        # target is not that choice.
        self._no_default_recipients: bool = isinstance(target, list) and not target
        target, action_data = self.convert_exposed_notify_entities(target, action_data)
        self._target: Target | None = Target(self.convert_notify_entities(target)) if target else None
        # targeting this integration's own device is never a real target - treat it as a request to
        # also apply each default delivery's own target alongside whatever else was targeted (see
        # Devices.is_own_device and the merge in generate_targets)
        self._apply_delivery_defaults: bool = False
        if self._target and self._target.device_ids:
            # a device picked from under a recipient is only linked to the one that can be notified
            for device_id in self._target.device_ids:
                if (original := context.hass_api.devices.original(device_id)) != device_id:
                    self._target.remove(ATTR_DEVICE_ID, [device_id])
                    self._target.extend(ATTR_DEVICE_ID, original)
            own_device_ids = [d for d in self._target.device_ids if context.hass_api.devices.is_own_device(d)]
            if own_device_ids:
                self._target.remove(ATTR_DEVICE_ID, own_device_ids)
                self._apply_delivery_defaults = True
        self._already_selected: Target = Target()
        self._recorded_person_ids: set[str] = set()  # recipients whose notify entity this notification has updated
        self._reached_person_ids: set[str] = set()  # recipients with a target in an envelope, see _attach_person_ids()
        self._title: str | None = title
        # unique without stored state and sorts by time, the same kind of id as HA's own context ids - see RFC 0009
        self.id: str = ulid_now()
        self.delivered: int = 0
        self.error_count: int = 0
        self._errors_by_delivery: dict[str, int] = {}
        self.skipped: int = 0
        self.missed: int = 0
        self.failed: int = 0
        self.suppressed: int = 0
        self.fallback: int = 0
        self.dupe: bool = False
        self.deliveries: dict[DeliveryName, dict[EnvelopeOutcome, list[str] | list[Envelope] | dict[str, Any]]] = {}
        self.delivery_exceptions: dict[DeliveryName, list[str]] = {}
        self.uncategorized_targets: dict[DeliveryName, list[str]] = {}
        self._skip_reasons: list[SuppressionReason] = []

        self.validate_action_data(action_data)
        # for compatibility with other notify calls, pass thru surplus data to underlying delivery transports
        self.extra_data: dict[str, Any] = {
            k: v for k, v in action_data.items() if k not in STRICT_ACTION_DATA_SCHEMA(action_data)
        }

        action_data = {k: v for k, v in action_data.items() if k not in self.extra_data}
        self.extra_data.update(action_data.get(ATTR_DATA, {}))  # nested `data` could be supernotify or target service

        self.priority: str = canonical_priority(action_data.get(ATTR_PRIORITY, PRIORITY_MEDIUM))
        self.message_html: str | None = action_data.get(ATTR_MESSAGE_HTML)
        self.spoken_message: str | None = action_data.get(ATTR_SPOKEN_MESSAGE)
        self.force_resend: bool = action_data.get(ATTR_FORCE_RESEND, False)
        # which notification this is, for a transport that can replace the last one sent with the same tracker
        self.tracker_device_id: str | None = str(action_data.get(ATTR_TRACKER_DEVICE_ID) or "") or None
        self.tracker_id: str | None = str(action_data.get(ATTR_TRACKER_ID) or "") or None
        self.include_idle_devices: bool = action_data.get(ATTR_INCLUDE_IDLE_DEVICES, False)
        # the call's own `tracking`, changing that of the deliveries selected - see confirm_receipt_for()
        self._tracking: dict[str, Any] = action_data.get(ATTR_TRACKING) or {}
        # what is being followed up for each delivery once sent, see tracking.py
        self.tracking: dict[str, dict[str, Any]] = {}
        # deliveries called as another's fallback, never followed up themselves
        self._fallen_back_to: set[str] = set()
        # deliveries whose `fallback:` list has been tried, never tried again
        self._fell_back_from: set[str] = set()
        # deliveries that failed, and fallbacks that failed before one sent, made good by a fallback
        self._recovered: set[str] = set()
        self.dry_run: str = action_data.get(ATTR_DRY_RUN, DRY_RUN_LIVE)
        self.required_scenario_names: list[str] = ensure_list(action_data.get(ATTR_SCENARIOS_REQUIRE))
        self.applied_scenario_names: list[str] = ensure_list(action_data.get(ATTR_SCENARIOS_APPLY))
        self.constrain_scenario_names: list[str] = ensure_list(action_data.get(ATTR_SCENARIOS_CONSTRAIN))
        self.delivery_selection: str | None = action_data.get(ATTR_DELIVERY_SELECTION)
        self.delivery_overrides: dict[str, DeliveryCustomization] = {}

        delivery_data: Any | None = action_data.get(ATTR_DELIVERY)
        if self.delivery_selection is None:
            # an empty list is a choice of no deliveries of its own, leaving only those a scenario
            # turns on, just as an empty list of targets leaves only those from deliveries and scenarios
            if isinstance(delivery_data, list) or (isinstance(delivery_data, str) and delivery_data):
                self.delivery_selection = DELIVERY_SELECTION_EXPLICIT
            else:
                self.delivery_selection = DELIVERY_SELECTION_IMPLICIT
        if isinstance(delivery_data, list):
            # a bare list of deliveries implies intent to restrict
            _LOGGER.debug("SUPERNOTIFY Defaulting delivery selection as explicit for list %s", delivery_data)
            self.delivery_overrides = {
                k: DeliveryCustomization(config=None, default_enabled=True) for k in action_data.get(ATTR_DELIVERY, [])
            }
        elif isinstance(delivery_data, str) and delivery_data:
            # a bare list of deliveries implies intent to restrict
            _LOGGER.debug("SUPERNOTIFY Defaulting delivery selection as explicit for single %s", delivery_data)
            self.delivery_overrides = {delivery_data: DeliveryCustomization(config=None, default_enabled=True)}
        elif isinstance(delivery_data, dict):
            # whereas a dict may be used to tune or restrict
            _LOGGER.debug("SUPERNOTIFY Defaulting delivery selection as implicit for mapping %s", delivery_data)
            self.delivery_overrides = {
                k: DeliveryCustomization(config={**(v or {})}, default_enabled=True)
                for k, v in action_data.get(ATTR_DELIVERY, {}).items()
            }
        elif delivery_data:
            _LOGGER.warning("SUPERNOTIFY Unable to interpret delivery data %s", delivery_data)

        self.action_groups: list[str] | None = nullable_ensure_list(action_data.get(ATTR_ACTION_GROUPS))
        # `media` can be a list, of different images: the first is the notification's own, and the rest
        # are sent as well by the transports that can send more than one. Copies, as each is changed later
        media_items: list[dict[str, Any]] = [dict(m or {}) for m in ensure_list(action_data.get(ATTR_MEDIA))]
        self.media: dict[str, Any] = media_items[0] if media_items else {}
        self.extra_media: list[dict[str, Any]] = media_items[1:]
        self.snapshot_sources: list[dict[str, Any]] = []
        self.debug: bool = action_data.get(ATTR_DEBUG, False)
        self.actions: list[dict[str, Any]] = ensure_list(action_data.get(ATTR_ACTIONS))

        self.selected_deliveries: dict[str, DeliveryTargetOverride | None] = {}
        # why select_deliveries() chose nothing, when it did, for the log and the archive
        self.no_delivery_reason: str | None = None
        self.implicit_only_deliveries: set[str] = set()
        # selected only to notify recipients' devices that they were chosen for
        self.device_only_deliveries: set[str] = set()
        self.enabled_scenarios: dict[str, Scenario] = {}
        self.selected_scenario_names: list[str] = []
        self._suppression_reason: SuppressionReason | None = None
        # each `media` item's image once snapped, by its place in the list, see media_grab.snap_media_image()
        self._snapped_images: dict[int, SnappedImage] = {}
        self._extra_images_lock = asyncio.Lock()
        self._delivery_error: list[str] | None = None
        self.condition_variables: ConditionVariables
        self.unknown_names: dict[str, list[str]] = self._unknown_names()

    @property
    def tracker(self) -> str | None:
        """The key of the notification's tracker, safe to use as an ID elsewhere, or None if it isn't tracked"""
        if not self.tracker_id and not self.tracker_device_id:
            return None
        return tracker_key(self.tracker_device_id, self.tracker_id)

    def _unknown_names(self) -> dict[str, list[str]]:
        """Delivery and scenario names in the call that aren't configured, which are otherwise ignored.

        An unknown applied or constraining scenario is only logged at debug, so a caller can name
        scenarios that the user may or may not have chosen to configure"""
        if not (
            self.delivery_overrides
            or self.required_scenario_names
            or self.applied_scenario_names
            or self.constrain_scenario_names
        ):
            return {}
        registry: DeliveryRegistry = self.delivery_registry
        known_deliveries: set[str] = {*registry.deliveries, *registry.transports}
        scenarios: list[str] = list(self.context.scenario_registry.scenarios)
        requested: dict[str, tuple[list[str], list[str]]] = {
            ATTR_DELIVERY: (
                [n for n in self.delivery_overrides if registry.resolve_name(n) not in known_deliveries],
                list(registry.deliveries),
            ),
            ATTR_SCENARIOS_REQUIRE: ([n for n in self.required_scenario_names if n not in scenarios], scenarios),
            ATTR_SCENARIOS_APPLY: ([n for n in self.applied_scenario_names if n not in scenarios], scenarios),
            ATTR_SCENARIOS_CONSTRAIN: ([n for n in self.constrain_scenario_names if n not in scenarios], scenarios),
        }
        unknown: dict[str, list[str]] = {}
        for field, (names, valid) in requested.items():
            if names:
                _LOGGER.log(
                    logging.WARNING if field in (ATTR_DELIVERY, ATTR_SCENARIOS_REQUIRE) else logging.DEBUG,
                    "SUPERNOTIFY Ignoring unknown %s %s, configured names are: %s",
                    field,
                    ", ".join(names),
                    ", ".join(valid) or "none",
                )
                unknown[field] = names
        return unknown

    async def initialize(self) -> None:
        """Async post-construction initialization"""
        self.occupancy: dict[str, list[Recipient]] = self.people_registry.determine_occupancy()
        self.condition_variables = ConditionVariables(
            self.applied_scenario_names,
            self.required_scenario_names,
            self.constrain_scenario_names,
            self.priority,
            self.occupancy,
            self.message,
            self._title,
            self.extra_data,
            self.camera_variables(),
            self.actions,
            self.action_groups,
            self.source,
        )  # requires occupancy first

        enabled_scenario_names: list[str] = list(self.applied_scenario_names) or []
        self.selected_scenario_names = await self.select_scenarios()
        enabled_scenario_names.extend(self.selected_scenario_names)
        if self.constrain_scenario_names:
            enabled_scenario_names = [
                s
                for s in enabled_scenario_names
                if (s in self.constrain_scenario_names or s in self.applied_scenario_names)
            ]
        if self.required_scenario_names and not any(s in enabled_scenario_names for s in self.required_scenario_names):
            _LOGGER.info("SUPERNOTIFY Suppressing notification, no required scenarios enabled")
            self.selected_deliveries = {}
            self.suppress(SuppressionReason.NO_SCENARIO)
        else:
            for s in enabled_scenario_names:
                scenario_obj: Scenario | None = self.context.scenario_registry.scenarios.get(s)
                if scenario_obj is not None:
                    self.enabled_scenarios[s] = scenario_obj

            self.selected_deliveries = self.select_deliveries()
            if self.context.snoozer.is_global_snooze(self.priority):
                self.suppress(SuppressionReason.SNOOZED)
            self.apply_enabled_scenarios()

        if not self.media:
            self.media = self.media_requirements(self.extra_data)
        # a list of snapshot URLs is tried in turn by snap_notification_image(), the first left in
        # media for the transports that pass the URL on rather than fetch it - in a copy of media,
        # which can be the caller's own or a scenario's
        self.snapshot_sources = snapshot_sources(self.media.get(ATTR_MEDIA_SNAPSHOT_URL))
        if isinstance(self.media.get(ATTR_MEDIA_SNAPSHOT_URL), list) and self.snapshot_sources:
            self.media = {**self.media, ATTR_MEDIA_SNAPSHOT_URL: self.snapshot_sources[0][CONF_URL]}
        # a scenario may have chosen the camera, too late for conditions but in time for templates
        self.condition_variables.camera = self.camera_variables()

    def media_item(self, index: int) -> dict[str, Any]:
        """The `media` item at `index`, the notification's own image being the first"""
        return self.media if index == 0 else self.extra_media[index - 1]

    def camera_variables(self) -> dict[str, Any]:
        """Camera of the notification for conditions and templates, with its `cameras` config if there is any"""
        entity_id: str | None = (self.media or {}).get(ATTR_MEDIA_CAMERA_ENTITY_ID)
        if not entity_id:
            return {}
        return {**self.context.cameras.get(entity_id, {}), "entity_id": entity_id}

    def _exposed_notify_entities(self) -> dict[str, tuple[str, str]]:
        """The notify entity of each scenario or delivery that has one, to its action data key and name"""
        return {
            exposable.notify_entity_id: (data_key, name)
            for data_key, configured in (
                (ATTR_SCENARIOS_APPLY, self.context.scenario_registry.scenarios),
                (ATTR_DELIVERY, self.delivery_registry.deliveries),
            )
            for name, exposable in configured.items()
            if exposable.notify_entity_id
        }

    def _short_circuit_own_entities(self, target: Target, delivery: Delivery) -> Target:
        """Short circuit this integration's own notify entities in a target that came from configuration,
        such as a delivery, scenario or recipient target, as convert_notify_entities() and
        convert_exposed_notify_entities() do for the action's own target, so they never go out through
        notify.send_message and come back as a new notification, possibly in a loop.

        A recipient's notify entity is replaced by the recipient, and their own targets for this
        delivery. A scenario or delivery's notify entity is dropped, since by now it's too late to
        apply the scenario or select the delivery.
        """
        exposed: dict[str, tuple[str, str]] = self._exposed_notify_entities()
        recipients: dict[str, Recipient] = self.people_registry.notify_entities()
        own: list[str] = [e for e in target.entity_ids if e in exposed or e in recipients]
        if not own:
            return target
        target = target.safe_copy()
        target.remove(ATTR_ENTITY_ID, own)
        for entity_id in own:
            if entity_id in exposed:
                _LOGGER.warning(
                    "SUPERNOTIFY Dropping %s from %s targets, Supernotify's own notify entity for %s %s",
                    entity_id,
                    delivery.name,
                    *exposed[entity_id],
                )
        person_ids: list[str] = [
            p
            for p in dict.fromkeys(recipients[e].entity_id for e in own if e in recipients)
            if p and p not in target.person_ids
        ]
        if person_ids:
            people: Target = self.context.snoozer.filter_recipients(
                Target({ATTR_PERSON_ID: person_ids}),
                self.priority,
                delivery,
                self.media.get(ATTR_MEDIA_CAMERA_ENTITY_ID),
                tags=self.snooze_tags(),
            )
            target += people
            for indirect_target in self.resolve_indirect_targets(people, delivery):
                target += indirect_target
            # only one level, so a recipient whose own targets name one of these can't recurse
            again: list[str] = [e for e in target.entity_ids if e in exposed or e in recipients]
            if again:
                target.remove(ATTR_ENTITY_ID, again)
        return target

    def convert_exposed_notify_entities(
        self, target: list[str] | str | dict[str, Any] | None, action_data: dict[str, Any]
    ) -> tuple[list[str] | str | dict[str, Any] | None, dict[str, Any]]:
        """Short circuit the notify entity of a scenario or delivery given as a target, see
        ExposedNotifyEntity in notify.py. It is taken out of the targets, and its scenario applied
        or delivery selected just as the entity itself would, rather than the entity being called
        and making a second notification.
        """
        if not target:
            return target, action_data
        exposed: dict[str, tuple[str, str]] = self._exposed_notify_entities()
        entity_ids: list[str] = ensure_list(target.get(ATTR_ENTITY_ID) if isinstance(target, dict) else target)
        found: list[str] = [e for e in entity_ids if e in exposed]
        if not found:
            return target, action_data
        remaining: list[str] = [e for e in entity_ids if e not in exposed]
        target = {**target, ATTR_ENTITY_ID: remaining} if isinstance(target, dict) else remaining
        action_data = dict(action_data)
        for data_key, name in (exposed[e] for e in found):
            if isinstance(action_data.get(data_key), dict):
                action_data[data_key] = {name: None, **action_data[data_key]}
            else:
                action_data[data_key] = [*ensure_list(action_data.get(data_key)), name]
        return target, action_data

    def convert_notify_entities(
        self, target: list[str] | str | dict[str, Any] | None = None
    ) -> list[str] | str | dict[str, Any] | None:
        """Short circuit supernotify notify entities so they're handled directly so not
        going round in circles via calls to notify.send_message. A genuine other-integration
        notify entity is left alone for NotifyEntityTransport to handle normally.

        Defined here rather than in models/Target since requires access to registries.

        supernotify.notify's `target:` field also accepts the dict shape Home Assistant's own
        target selector produces, e.g. {"entity_id": ["person.jey", "notify.recipient_alice"]} -
        unlike this integration's other dict-shaped targets (recipient/delivery config), that
        `entity_id` list is Home Assistant's raw picker output, not pre-sorted by category: a
        person entity picked that way still needs to end up as a `person_id`, same as if it had
        been typed directly into notify.supernotify's flat target list, or it would otherwise be
        silently dropped by Target() (whose entity_id category explicitly excludes the person
        domain - see Target.is_entity_id/is_person_id in model.py).
        """
        if not target:
            return target
        known_entities: dict[str, Recipient] = self.people_registry.notify_entities()

        if isinstance(target, dict):
            entity_ids = ensure_list(target.get(ATTR_ENTITY_ID))
            if not entity_ids:
                return target
            remaining_entity_ids: list[str] = []
            person_ids: list[str] = list(ensure_list(target.get(ATTR_PERSON_ID)))
            for e in entity_ids:
                if e in known_entities:
                    # e.g. switch to a person id if a notify entity for recipient
                    person_ids.append(known_entities[e].entity_id)
                elif Target.is_person_id(e):
                    person_ids.append(e)
                else:
                    remaining_entity_ids.append(e)
            updated_target: dict[str, list[str] | Any] = {**target, ATTR_ENTITY_ID: remaining_entity_ids}
            if person_ids:
                updated_target[ATTR_PERSON_ID] = person_ids
            return updated_target

        updated: list[str] = []
        changed: bool = False
        for t in ensure_list(target):
            if t in known_entities:
                # e.g. switch to a person id if a notify entity for recipient
                updated.append(known_entities[t].entity_id)
                changed = True
            else:
                updated.append(t)

        if changed:
            return updated
        return target

    def outcome(self) -> DeliveryOutcome:
        recovered_errors: int = sum(self._errors_by_delivery.get(name, 0) for name in self._recovered)
        if self.error_count > recovered_errors:
            return DeliveryOutcome.ERROR
        if not self.delivered:
            # only a dupe if nothing was sent, otherwise what was sent is the outcome
            return DeliveryOutcome.DUPE if self.dupe else DeliveryOutcome.NO_DELIVERY
        if self.fallback:
            return DeliveryOutcome.FALLBACK_DELIVERY
        if self.missed:
            return DeliveryOutcome.PARTIAL_DELIVERY
        return DeliveryOutcome.SUCCESS

    def diagnostics_selected(self, outcome_policy: OutcomeSelection) -> bool:
        """A notification sent with `debug: true` asked for its trace, so it is archived
        with the full diagnostic content whatever the configured `diagnostics` outcomes"""
        return bool(self.debug) or super().diagnostics_selected(outcome_policy)

    def media_requirements(self, data: dict[str, Any]) -> dict[str, Any]:
        """If no media defined, look for iOS / Android actions that have media defined

        Example is the Frigate blueprint, which generates `image`, `video` etc
        in the `data` section, that can also be used for email attachments
        """
        media_dict: dict[str, Any | None] = {}
        if not data:
            return {}
        if data.get(ATTR_IMAGE):
            media_dict[ATTR_MEDIA_SNAPSHOT_URL] = data.get(ATTR_IMAGE)
        if data.get(ATTR_VIDEO):
            media_dict[ATTR_MEDIA_CLIP_URL] = data.get(ATTR_VIDEO)
        if data.get("attachment", {}).get("url"):
            url = data["attachment"]["url"]
            if url and url.endswith(".mp4") and not media_dict.get(ATTR_MEDIA_CLIP_URL):
                media_dict[ATTR_MEDIA_CLIP_URL] = url
            elif url and (url.endswith((".jpg", ".jpeg", ".png"))) and not media_dict.get(ATTR_MEDIA_SNAPSHOT_URL):
                media_dict[ATTR_MEDIA_SNAPSHOT_URL] = url
        return media_dict

    def validate_action_data(self, action_data: dict[str, Any]) -> None:
        if action_data.get(ATTR_PRIORITY):
            if isinstance(action_data.get(ATTR_PRIORITY), (str, int, float)):
                if canonical_priority(action_data.get(ATTR_PRIORITY)) not in PRIORITY_VALUES:
                    _LOGGER.info("SUPERNOTIFY Custom priority %s", action_data.get(ATTR_PRIORITY))
            else:
                _LOGGER.info("SUPERNOTIFY Invalid priority %s", action_data.get(ATTR_PRIORITY))
                self.suppress(SuppressionReason.INVALID_ACTION_DATA)
                raise vol.Invalid("Priority value must be a simple value")
        try:
            humanize.validate_with_humanized_errors(action_data, cast("vol.Schema", ACTION_DATA_SCHEMA))
        except vol.Invalid as e:
            _LOGGER.warning("SUPERNOTIFY Invalid action data %s: %s", action_data, e)
            self.suppress(SuppressionReason.INVALID_ACTION_DATA)
            raise
        except vol.error.Error as e2:
            _LOGGER.warning("SUPERNOTIFY Failed to validate action data %s: %s", action_data, e2)
            self.suppress(SuppressionReason.INVALID_ACTION_DATA)
            raise vol.Invalid(f"Unable to validate action data - {e2}") from e2

    def apply_enabled_scenarios(self) -> None:
        """Set media and action_groups from scenario if defined, first come first applied - a scenario's
        `media` mapping merged into the notification's own image, as it always was, and a list added to
        the end of the notification's `media` list"""
        action_groups: list[str] = []
        for scenario in self.enabled_scenarios.values():
            if isinstance(scenario.media, list):
                # where the notification has no media, the scenario's first item is its own image
                media_items: list[dict[str, Any]] = (
                    [self.media, *self.extra_media] if self.media or self.extra_media else []
                )
                media_items.extend(dict(m or {}) for m in scenario.media)
                if media_items:
                    self.media, self.extra_media = media_items[0], media_items[1:]
            elif scenario.media:
                self.media.update(scenario.media)
            if scenario.action_groups:
                action_groups.extend(ag for ag in scenario.action_groups if ag not in action_groups)
        # self.action_groups only accessed from inside Envelope
        if self.action_groups:
            self.action_groups.extend(action_groups)
        else:
            self.action_groups = action_groups

    def select_deliveries(self) -> dict[str, DeliveryTargetOverride | None]:
        # 'DEFAULT_x' backward compatibility: a delivery referenced by its bare
        # transport name resolves to the auto-configured 'DEFAULT_x', if that's what
        # actually exists in the registry.
        resolve_name = self.context.delivery_registry.resolve_name

        scenario_enable_deliveries: list[str] = []
        scenario_disable_deliveries: list[str] = []
        default_enable_deliveries: list[str] = []
        recipients_enable_deliveries: list[str] = []
        recipients_disable_deliveries: list[str] = []
        # the recipients with a device to notify, by the delivery chosen for it
        device_deliveries: dict[str, list[str]] = {}
        all_recipients: list[Recipient] = self.all_recipients()

        trace: DebugTrace = self.debug_trace
        if self.delivery_selection != DELIVERY_SELECTION_FIXED:
            for scenario in self.enabled_scenarios.values():
                for d in scenario.enabling_deliveries():
                    name = resolve_name(d)
                    scenario_enable_deliveries.append(name)
                    trace.record_delivery_provenance(name, "enabled_by", f"scenario:{scenario.name}")
            for scenario in self.enabled_scenarios.values():
                for d in scenario.disabling_deliveries():
                    scenario_disable_deliveries.append(resolve_name(d))

            scenario_enable_deliveries = list(dict.fromkeys(scenario_enable_deliveries))
            scenario_disable_deliveries = list(dict.fromkeys(scenario_disable_deliveries))

            for recipient in all_recipients:
                for d in recipient.enabling_delivery_names():
                    name = resolve_name(d)
                    recipients_enable_deliveries.append(name)
                    trace.record_delivery_provenance(name, "enabled_by", f"recipient:{recipient.name}")
                # See also Recipient.target() for the disabled cases
                for d in recipient.disabling_delivery_names():
                    name = resolve_name(d)
                    recipients_disable_deliveries.append(name)
                    trace.record_delivery_provenance(name, "disabled_by", f"recipient:{recipient.name}")
            if self.delivery_selection == DELIVERY_SELECTION_IMPLICIT:
                # implicit_deliveries is already narrowed to transports declaring real
                # unique/fallback categories (or a delivery with explicit_inclusion, exempt from
                # the check - see implicit_deliveries) - here that's checked against what this
                # specific notification, the candidate delivery's own configured target, and its
                # recipients can actually offer, a cheap presence check, not full target
                # resolution (see _category_satisfied())
                notify_entity_ids: list[str] = list(self.people_registry.notify_entities())
                # targeting this integration's own device (see __init__/_apply_delivery_defaults)
                # is a request to also apply every default delivery's own recipients, same as an
                # empty target - all_recipients() alone wouldn't see that, since the call's own
                # target has no person_ids for it to match against
                pool_recipients: list[Recipient] = (
                    self.people_registry.enabled_recipients() if self._apply_delivery_defaults else all_recipients
                )
                for candidate in self.context.delivery_registry.implicit_deliveries:
                    if candidate.explicit_inclusion:
                        default_enable_deliveries.append(candidate.name)
                        trace.record_delivery_provenance(candidate.name, "enabled_by", "default")
                        continue
                    pool: Target = self._target.safe_copy() if self._target else Target()
                    if candidate.target:
                        pool += candidate.target
                    for recipient in pool_recipients:
                        pool += recipient.target(candidate.name)
                    if notify_entity_ids:
                        pool.extend(ATTR_ENTITY_ID, notify_entity_ids)
                    if self._category_satisfied(
                        candidate.transport.unique_target_categories, pool
                    ) or self._category_satisfied(candidate.transport.fallback_target_categories, pool):
                        default_enable_deliveries.append(candidate.name)
                        trace.record_delivery_provenance(candidate.name, "enabled_by", "default")
                for recipient in pool_recipients:
                    for name in recipient.device_delivery_names():
                        device_delivery = self.delivery_registry.deliveries.get(name)
                        if device_delivery is None:
                            continue
                        if (self._target and recipient.entity_id in self._target.person_ids) or (
                            recipient in self.people_registry.filter_recipients_by_occupancy(device_delivery.occupancy)
                        ):
                            device_deliveries.setdefault(name, []).append(recipient.entity_id)
                            trace.record_delivery_provenance(name, "enabled_by", f"device:{recipient.name}")

        trace.record_delivery_selection("scenario_enable_deliveries", scenario_enable_deliveries)
        trace.record_delivery_selection("scenario_disable_deliveries", scenario_disable_deliveries)
        trace.record_delivery_selection("default_enable_deliveries", default_enable_deliveries)
        trace.record_delivery_selection("recipient_enable_deliveries", recipients_enable_deliveries)

        override_enable_deliveries: list[str] = []
        override_disable_deliveries: list[str] = []

        # apply the deliveries defined in the notification action call
        for delivery_name, delivery_override in self.delivery_overrides.items():
            delivery = resolve_name(delivery_name)
            if delivery_override is not None and delivery_override.enabled is None:
                # an empty `enabled`, as in a scenario, only changes the delivery if it's selected anyway
                continue
            if (
                (delivery_override is None or delivery_override.enabled is not False)
                and delivery in self.context.delivery_registry.enabled_deliveries
            ) or (
                (delivery_override is not None and delivery_override.enabled is not False)
                and delivery in self.context.delivery_registry.disabled_deliveries
            ):
                override_enable_deliveries.append(delivery)
                trace.record_delivery_provenance(delivery, "enabled_by", "call")
            elif delivery_override is not None and delivery_override.enabled is False:
                override_disable_deliveries.append(delivery)
                trace.record_delivery_provenance(delivery, "disabled_by", "call")

        all_global_enabled: list[str] = list(
            dict.fromkeys(scenario_enable_deliveries + default_enable_deliveries + override_enable_deliveries)
        )
        all_enabled: list[str] = [*all_global_enabled, *recipients_enable_deliveries, *device_deliveries]
        # outside debug, only trace a scenario disable that actually switched something off - a
        # wildcard disable otherwise names every delivery it matched, selected or not
        for scenario in self.enabled_scenarios.values():
            for d in scenario.disabling_deliveries():
                name = resolve_name(d)
                if name in scenario_disable_deliveries and (self.debug or name in all_enabled):
                    trace.record_delivery_provenance(name, "disabled_by", f"scenario:{scenario.name}")
        # override_enable_deliveries takes precedence: if the action call explicitly
        # re-enables a delivery that a scenario disabled, remove it from all_disabled.
        all_disabled: list[str] = [
            d for d in scenario_disable_deliveries + override_disable_deliveries if d not in override_enable_deliveries
        ]
        override_enabled: list[str] = list(dict.fromkeys(scenario_enable_deliveries + override_enable_deliveries))
        trace.record_delivery_selection("override_disable_deliveries", override_disable_deliveries)
        trace.record_delivery_selection("override_enable_deliveries", override_enable_deliveries)

        unsorted_maybe_objs: list[Delivery | None] = [
            self.delivery_registry.deliveries.get(d) for d in all_enabled if d not in all_disabled
        ]
        unsorted_objs: list[Delivery] = []
        for maybe_obj in unsorted_maybe_objs:
            if maybe_obj is None:
                continue
            if not maybe_obj.transport.enabled:
                # a scenario can override a delivery's own enabled flag, but never its transport's -
                # a disabled transport is excluded outright, before any envelope is built
                trace.record_delivery_provenance(maybe_obj.name, "disabled_by", f"transport:{maybe_obj.transport.name}")
                continue
            if maybe_obj.enabled or maybe_obj.name in override_enabled:
                unsorted_objs.append(maybe_obj)

        explicitly_enabled: set[str] = {
            *scenario_enable_deliveries,
            *override_enable_deliveries,
            *recipients_enable_deliveries,
        }
        # a delivery only ever included by default (never asked for by call, scenario or
        # recipient) that turns out to have nothing to target is a routine non-event, not a
        # miss - see delivery_skip_reason()/record_result(). Unlike transport/enabled above,
        # this can't be excluded from selection itself: whether a target actually resolves is
        # call-specific runtime data (who's a recipient, who's home), not a standing rule, and
        # plenty of tests/behaviour deliberately rely on selection being independent of that.
        self.implicit_only_deliveries = {
            d.name
            for d in unsorted_objs
            if (d.name in default_enable_deliveries or d.name in device_deliveries) and d.name not in explicitly_enabled
        }
        self.device_only_deliveries = {
            d for d in device_deliveries if d not in all_global_enabled and d not in recipients_enable_deliveries
        }

        def tie_break(d: Delivery) -> tuple[bool, bool]:
            # within a rank, a fallback-category delivery sorts after its bucket-mates even
            # under an explicit rank override ("last of the first") - it should win ties among
            # equally-ranked peers, not jump ahead of a delivery that's unique by construction.
            # A user's own CONFIG-provenance delivery also sorts before an auto-generated
            # standard one at the same rank - a deliberate choice beats an auto-inferred default.
            return (self._is_fallback_only(d), d.provenance != DeliveryProvenance.CONFIG)

        first: list[str] = [
            d.name for d in sorted(unsorted_objs, key=tie_break) if d.selection_rank == SelectionRank.FIRST
        ]
        anywhere: list[str] = [
            d.name for d in sorted(unsorted_objs, key=tie_break) if d.selection_rank == SelectionRank.ANY
        ]
        last: list[str] = [
            d.name for d in sorted(unsorted_objs, key=tie_break) if d.selection_rank == SelectionRank.LAST
        ]
        selected: list[str] = first + anywhere + last
        trace.record_delivery_selection("ranked", selected)
        if not selected:
            # not suppress(): that would also stop fallback deliveries, which are for exactly this
            self.no_delivery_reason = self._why_nothing_selected(bool(all_enabled))
            self._skip_reasons.append(SuppressionReason.NO_DELIVERY_SELECTED)

        selected_deliveries: dict[str, DeliveryTargetOverride | None] = dict.fromkeys(selected)
        personal_deliveries = [d for d in selected if d in recipients_enable_deliveries or d in device_deliveries]
        for personal_delivery in personal_deliveries:
            fixed_targets: list[str] = []
            include_targets: list[str] = []
            exclude_targets: list[str] = []
            for recipient in all_recipients:
                if personal_delivery in (resolve_name(d) for d in recipient.enabling_delivery_names()):
                    if personal_delivery in all_global_enabled:
                        # delivery already selected, make sure this recipient also included
                        include_targets.append(recipient.entity_id)
                    else:
                        # this delivery has been explicitly enabled for individual recipients
                        fixed_targets.append(recipient.entity_id)
                elif personal_delivery in (resolve_name(d) for d in recipient.disabling_delivery_names()):
                    exclude_targets.append(recipient.entity_id)
            # in the same way, for the recipients with a device that this delivery is for
            reached = include_targets if personal_delivery in all_global_enabled else fixed_targets
            reached.extend(p for p in device_deliveries.get(personal_delivery, []) if p not in reached)
            selected_deliveries[personal_delivery] = DeliveryTargetOverride(
                fixed=fixed_targets, exclude=exclude_targets, include=include_targets
            )
        return selected_deliveries

    def _why_nothing_selected(self, any_enabled: bool) -> str:
        """What left select_deliveries() with nothing, in plain words"""
        if any_enabled:
            return "every delivery switched on was switched off, by a scenario, the call, or its own or its transport's setting"
        if self.delivery_selection != DELIVERY_SELECTION_IMPLICIT:
            parts: list[str] = [f"delivery selection is {self.delivery_selection}, so none by default"]
        elif self.context.delivery_registry.implicit_deliveries:
            parts = ["no default delivery had a target for it"]
        else:
            parts = ["no delivery is selected by default"]
        parts.append("the call named none it could use" if self.delivery_overrides else "the call named none")
        if self.delivery_selection != DELIVERY_SELECTION_FIXED:
            scenarios: str = ", ".join(self.enabled_scenarios)
            parts.append(f"active scenarios ({scenarios}) switched none on" if scenarios else "no scenario was active")
        return "; ".join(parts)

    def suppress(self, reason: SuppressionReason) -> None:
        self._suppression_reason = reason
        if reason not in self._skip_reasons:
            self._skip_reasons.append(reason)
        _LOGGER.info("SUPERNOTIFY Suppressing notification, reason:%s, id:%s", reason, self.id)

    async def deliver(self) -> bool:
        _LOGGER.debug(
            "Message: %s, notification: %s, deliveries: %s",
            self.message,
            self.id,
            self.selected_deliveries,
        )

        if self._suppression_reason is not None:
            _LOGGER.info("SUPERNOTIFY Suppressing globally silenced/snoozed notification (%s)", self.id)
            for delivery_name in self.selected_deliveries:
                delivery = self.context.delivery_registry.deliveries.get(delivery_name)
                self.record_result(delivery, suppression_reason=self._suppression_reason)
        else:
            # Deliveries for transports that call grab_image() are deferred so that
            # PTZ movement runs concurrently with non-image deliveries (chime, TTS, etc.)
            camera_configured = bool(
                self.media.get(ATTR_MEDIA_CAMERA_ENTITY_ID) or self.media.get(ATTR_MEDIA_SNAPSHOT_URL)
            )
            immediate_deliveries: dict[str, DeliveryTargetOverride | None] = {}
            deferred_deliveries: dict[str, DeliveryTargetOverride | None] = {}
            for delivery_name, details in self.selected_deliveries.items():
                d = self.context.delivery_registry.deliveries.get(delivery_name)
                if d and (
                    (camera_configured and d.supported_features & TransportFeature.SNAPSHOT_IMAGE)
                    # after the notification's own image, so the extra images are snapped after it, in list order
                    or (self.extra_media and d.supported_features & TransportFeature.EXTRA_IMAGES)
                ):
                    deferred_deliveries[delivery_name] = details
                else:
                    immediate_deliveries[delivery_name] = details

            # Start image grab immediately so PTZ runs while immediate deliveries execute
            image_task: asyncio.Task[Any] | None = None
            if deferred_deliveries:
                image_task = asyncio.create_task(
                    _snap_notification_image(self, self.context, ha_context=self.ha_context)
                )

            _LOGGER.debug("SUPERNOTIFY Scheduling %s immediate deliveries", len(deferred_deliveries))
            await self._schedule_deliveries(immediate_deliveries)

            # Ensure image is ready before running image-requiring deliveries
            if image_task is not None:
                wait_timeout: int = 30
                try:
                    _LOGGER.debug("SUPERNOTIFY Waiting up to %s for image grab to complete", wait_timeout)
                    async with asyncio.timeout(wait_timeout):  # TODO: configurable time-out
                        await image_task
                except Exception:
                    _LOGGER.exception("SUPERNOTIFY Failed to pre-grab image")
                    if not image_task.done():
                        image_task.cancel()

            _LOGGER.debug("SUPERNOTIFY Scheduling %s deferred deliveries", len(deferred_deliveries))
            await self._schedule_deliveries(deferred_deliveries)
            await self._fall_back()

        if self.delivered == 0 and not self._suppression_reason:
            if self.failed == 0 and not self.dupe:
                for delivery in self.context.delivery_registry.fallback_by_default_deliveries:
                    _LOGGER.info(
                        "SUPERNOTIFY No delivery succeeded, activating fallback_by_default: %s",
                        delivery.name,
                    )
                    if delivery.name not in self.selected_deliveries and delivery.name not in self.deliveries:
                        await self.call_transport(delivery)
                        self.fallback += 1

            if self.failed > 0:
                for delivery in self.context.delivery_registry.fallback_on_error_deliveries:
                    _LOGGER.warning(
                        "SUPERNOTIFY Delivery failed, activating fallback_on_error: %s",
                        delivery.name,
                    )
                    if delivery.name not in self.selected_deliveries and delivery.name not in self.deliveries:
                        await self.call_transport(delivery)
                        self.fallback += 1

        return self.delivered > 0

    async def _fall_back(self) -> None:
        """A delivery's own `fallback:` list - when it errored and sent nothing, try those deliveries
        in order until one sends. Only one level: a fallback's own `fallback:` isn't followed, and a
        delivery already tried for this notification isn't tried again."""
        registry = self.context.delivery_registry
        for name, outcomes in list(self.deliveries.items()):
            delivery: Delivery | None = registry.deliveries.get(name)
            failed: bool = bool(outcomes.get(EnvelopeOutcome.ERROR)) or name in self.delivery_exceptions
            if delivery is None or not delivery.fallback or outcomes.get(EnvelopeOutcome.SUCCESS) or not failed:
                continue
            await self._try_fallbacks(name, delivery, "failed")

    async def fall_back_no_receipt(self, name: str) -> list[str]:
        """Try a delivery's `fallback:` list when it was sent but never confirmed as received, unless
        it already fell back, returning the fallbacks tried"""
        delivery: Delivery | None = self.context.delivery_registry.deliveries.get(name)
        if delivery is None or name in self._fell_back_from:
            return []
        return await self._try_fallbacks(name, delivery, "was not confirmed as received")

    def confirm_receipt_for(self, delivery: Delivery) -> dict[str, Any] | None:
        """How to confirm this delivery arrived, if at all - the call's own `confirm_receipt` replacing
        the delivery's, and none for a delivery called as another's fallback"""
        if delivery.name in self._fallen_back_to:
            return None
        source: dict[str, Any] = self._tracking if CONF_CONFIRM_RECEIPT in self._tracking else delivery.tracking
        conf: Any = source.get(CONF_CONFIRM_RECEIPT, False)
        if conf is None or isinstance(conf, dict):
            return cast("dict[str, Any]", CONFIRM_RECEIPT_SCHEMA(conf or {}))
        # true for all the defaults, false (or 0, off) for none
        return CONFIRM_RECEIPT_SCHEMA({}) if cv.boolean(conf) else None

    async def _try_fallbacks(self, name: str, delivery: Delivery, reason: str) -> list[str]:
        """Try a delivery's `fallback:` list in order until one sends, returning those tried"""
        registry = self.context.delivery_registry
        self._fell_back_from.add(name)
        tried: list[str] = []
        for fallback_name in delivery.fallback:
            fallback: Delivery | None = registry.deliveries.get(fallback_name)
            if (
                fallback is None
                or not fallback.enabled
                or fallback_name in self.deliveries
                # already being tried, for another delivery whose wait ran out at the same time
                or fallback_name in self._fallen_back_to
            ):
                continue
            _LOGGER.info("SUPERNOTIFY Delivery %s %s, falling back to %s", name, reason, fallback_name)
            self.debug_trace.record_delivery_provenance(fallback_name, "enabled_by", f"fallback:{name}")
            self._fallen_back_to.add(fallback_name)
            tried.append(fallback_name)
            await self.call_transport(fallback, skip_already_sent=True)
            self.fallback += 1
            if self.deliveries.get(fallback_name, {}).get(EnvelopeOutcome.SUCCESS):
                self._recovered.update([name, *tried[:-1]])
                break
        return tried

    async def _schedule_deliveries(self, deliveries: dict[str, DeliveryTargetOverride | None]) -> None:
        delivery_coros = []
        for delivery_name, target_overrides in deliveries.items():
            delivery = self.context.delivery_registry.deliveries.get(delivery_name)
            if delivery:
                delivery_coros.append(self.call_transport(delivery, target_overrides))
            else:
                _LOGGER.error("SUPERNOTIFY Unexpected missing delivery %s", delivery_name)
        if delivery_coros:
            results = await asyncio.gather(*delivery_coros, return_exceptions=True)
            for result in results:
                if isinstance(result, BaseException):
                    _LOGGER.error("SUPERNOTIFY Unexpected error in parallel delivery: %s", result)

    def snooze_tags(self) -> set[str]:
        """What a tag snooze can name this notification by - its scenarios, what the entities it's
        about are called, from `entity_id` in its data or its camera, and the automation or script
        that sent it"""
        tags: set[str] = {spoken_name(s) for s in self.enabled_scenarios}
        entity_ids: list[str] = [str(e) for e in ensure_list(self.extra_data.get(ATTR_ENTITY_ID))]
        if self.media.get(ATTR_MEDIA_CAMERA_ENTITY_ID):
            entity_ids.append(self.media[ATTR_MEDIA_CAMERA_ENTITY_ID])
        if self.context.snoozer.has_tag_snooze():  # the sender is looked up only when it could matter
            entity_ids.extend(self.senders())
        for entity_id in entity_ids:
            tags.update(self.context.hass_api.entity_spoken_names(entity_id))
        return tags

    def senders(self) -> list[str]:
        """The automations or scripts that sent this notification, found once from its context - a later
        run of the same automation would change the context its state carries"""
        if self._senders is None:
            self._senders = self.context.hass_api.sender_entity_ids(self.ha_context)
        return self._senders

    def delivery_skip_reason(self, delivery: Delivery) -> SuppressionReason | None:
        """Why a selected delivery won't be attempted at all, checked before any targets are worked out"""
        if not delivery.transport.enabled:
            return SuppressionReason.TRANSPORT_DISABLED
        if self.context.snoozer.is_delivery_snoozed(
            self.priority,
            delivery,
            self.media.get(ATTR_MEDIA_CAMERA_ENTITY_ID),
            tags=self.snooze_tags(),
        ):
            return SuppressionReason.SNOOZED
        if self.delivery_selection != DELIVERY_SELECTION_FIXED:
            delivery_priorities: list[str] = delivery.priority
            if self.priority and delivery_priorities and self.priority not in delivery_priorities:
                return SuppressionReason.PRIORITY
            if not delivery.evaluate_conditions(self.condition_variables):
                return SuppressionReason.DELIVERY_CONDITION
            if not self.people_registry.occupancy_permits_delivery(delivery.occupancy, self.occupancy):
                return SuppressionReason.OCCUPANCY
        return None

    def _is_fallback_only(self, delivery: Delivery) -> bool:
        """A delivery whose transport only ever claims things as a last resort (e.g.
        notify_entity's bare `notify.*` catch-all), rather than because a value/entity is
        provably exclusive to it. Unlike a unique-category delivery, such a delivery's
        categories don't prove exclusivity on their own, so - unlike before OPTION_UNIQUE_
        TARGETS was removed - it must never re-claim something an earlier-processed delivery
        (of any transport) already took; see generate_targets()'s use of this."""
        return not delivery.transport.unique_target_categories and bool(delivery.transport.fallback_target_categories)

    def _category_satisfied(self, categories: list[str | TargetEntityCategory], pool: Target) -> bool:
        """Whether the match pool has something for any of these categories - a cheap presence
        check for implicit selection, not the real target resolution `Target.select()` does
        later, so this can be generous (a plain-string category needs a non-empty value list; a
        `TargetEntityCategory` needs any pool entity_id whose domain/platform matches, group
        entities expanded first since a bare `group.*` id's own domain never matches anything -
        it's the members' domain that counts, and area/floor/label selectors resolved to their
        entities, so a TV in the targeted area counts)."""
        if not categories:
            return False
        hass_api: HomeAssistantAPI = self.context.hass_api
        pool = pool.resolve_selectors(hass_api)
        entity_ids: list[str] = hass_api.expand_group(pool.entity_ids) if pool.entity_ids else []
        for category in categories:
            if isinstance(category, TargetEntityCategory):
                if any(category.matches(entity_id, hass_api) for entity_id in entity_ids):
                    return True
            elif pool.for_category(category):
                return True
        return False

    def _target_required(self, delivery: Delivery) -> TargetRequired:
        """delivery.target_required, except an auto-generated standard delivery (never a
        user's own CONFIG-provenance one) that's both OPTIONAL and implicit-only for this
        call (never asked for by call, scenario or recipient) is treated as ALWAYS, if it
        actually declares target_categories. Such a delivery (e.g. mqtt's standard delivery)
        has no other chance to prove itself irrelevant to this notification.

        Left alone (still OPTIONAL) in two legitimate cases: a delivery with no
        target_categories at all (a fixed-action, fire-and-forget `generic` delivery with
        nothing to target in the first place); and a delivery someone actually configured or
        asked for - a user's own mqtt delivery with a fixed topic baked into its `data:`
        (CONFIG provenance), or a call that explicitly names the standard delivery with a
        `data:`-only target - both legitimately mean to fire with nothing resolved.

        One selected only for recipients' devices is always ALWAYS, so isn't sent if none of them
        is left, such as when they're all snoozed.
        """
        if delivery.name in self.device_only_deliveries:
            return TargetRequired.ALWAYS
        if (
            delivery.target_required == TargetRequired.OPTIONAL
            and delivery.provenance != DeliveryProvenance.CONFIG
            and delivery.name in self.implicit_only_deliveries
            and delivery.target_categories
        ):
            return TargetRequired.ALWAYS
        return delivery.target_required

    def _already_sent(self, envelope: Envelope) -> bool:
        """Whether another delivery of this notification has already sent exactly this - same transport,
        action, targets and content - so sending it again would only repeat it"""
        key: str = envelope.content_key()
        return any(
            sent.content_key() == key
            for outcomes in self.deliveries.values()
            for sent in outcomes.get(EnvelopeOutcome.SUCCESS) or []
            if isinstance(sent, Envelope)
        )

    async def call_transport(
        self,
        delivery: Delivery,
        target_override: DeliveryTargetOverride | None = None,
        skip_already_sent: bool = False,
    ) -> None:
        try:
            transport: Transport = delivery.transport
            skip_reason: SuppressionReason | None = self.delivery_skip_reason(delivery)
            if skip_reason is not None:
                self.record_result(delivery, suppression_reason=skip_reason)
                _LOGGER.debug("SUPERNOTIFY Skipping delivery %s, %s", delivery.name, skip_reason)
                return

            targets: list[Target] = self.generate_targets(delivery, target_override)
            envelopes: list[Envelope] = self.generate_envelopes(delivery, targets)
            if not envelopes:
                if self._target_required(delivery) == TargetRequired.ALWAYS and (
                    not targets or not any(t.has_resolved_target() for t in targets)
                ):
                    reason: SuppressionReason = SuppressionReason.NO_TARGET
                else:
                    reason = SuppressionReason.UNKNOWN
                self.record_result(delivery, targets=targets, suppression_reason=reason)
                return

            for envelope in envelopes:
                if skip_already_sent and self._already_sent(envelope):
                    # a fallback that would only repeat what another delivery of this notification already sent
                    _LOGGER.debug("SUPERNOTIFY Skipping %s, already sent the same by another delivery", delivery.name)
                    self.record_result(delivery, envelope, suppression_reason=SuppressionReason.DUPE)
                    continue
                # clearing one alerts nobody, and skipping it would leave it showing
                clears: bool = envelope.tracker is not None and transport.clears_tracked(delivery)
                if not (envelope.force_resend or clears) and self.context.dupe_checker.check(
                    envelope,
                    dry_run=self.dry_run == DRY_RUN_SIMULATE,
                    replaces=envelope.tracker is not None and transport.replaces_tracked(delivery),
                ):
                    _LOGGER.debug("SUPERNOTIFY Suppressing dupe envelope, %s", self.message)
                    self.record_result(delivery, envelope, suppression_reason=SuppressionReason.DUPE)
                    continue
                try:
                    if self.dry_run == DRY_RUN_SIMULATE:
                        _LOGGER.info(
                            "SUPERNOTIFY ********** SIMULATE - %s via %s not actually sent **********",
                            delivery.name,
                            type(transport).__name__,
                        )
                        envelope.delivered = 1
                        delivered = True
                    else:
                        delivered = await transport.deliver(envelope, debug_trace=self.debug_trace)
                    if delivered:
                        self.context.dupe_checker.record(envelope, dry_run=self.dry_run == DRY_RUN_SIMULATE)
                        self.record_result(delivery, envelope)
                    else:
                        _LOGGER.info("SUPERNOTIFY No delivery for %s (id: %s)", delivery.name, envelope.notification_id)
                        # keep a reason the transport gave, such as NO_TARGET when every target was skipped
                        self.record_result(
                            delivery, envelope, suppression_reason=envelope.skip_reason or SuppressionReason.UNKNOWN
                        )
                except Exception as e2:
                    envelope.error_count = envelope.error_count + 1
                    transport.record_error(str(e2), method="deliver")
                    transport.log_delivery_failure(e2, "SUPERNOTIFY Failed to deliver %s", delivery.name)
                    envelope.delivery_error = format_exception(e2)
                    self.record_result(delivery, envelope)

        except Exception as e:
            _LOGGER.exception(
                "SUPERNOTIFY Failed to notify using delivery %s via %s",
                delivery.name,
                type(delivery.transport).__name__,
            )
            self.delivery_exceptions.setdefault(delivery.name, [])
            self.delivery_exceptions[delivery.name].append("\n".join(format_exception(e)))
            self.record_result(delivery, None, suppression_reason=SuppressionReason.ERROR)

    def record_result(
        self,
        delivery: Delivery | None,
        envelope: Envelope | None = None,
        targets: list[Target] | None = None,
        suppression_reason: SuppressionReason | None = None,
    ) -> None:
        """Debugging (and unit test) support for notifications that failed or were skipped"""
        if delivery and envelope:
            self.delivered += envelope.delivered
            self.error_count += envelope.error_count
            if envelope.error_count:
                self._errors_by_delivery[delivery.name] = (
                    self._errors_by_delivery.get(delivery.name, 0) + envelope.error_count
                )
            self.deliveries.setdefault(delivery.name, {})
            if envelope.delivered:
                cast("list[Envelope]", self.deliveries[delivery.name].setdefault(EnvelopeOutcome.SUCCESS, [])).append(
                    envelope
                )
                envelope.record_recipient_notifications(self._recorded_person_ids)
            else:
                if suppression_reason:
                    envelope.skip_reason = suppression_reason
                    if suppression_reason not in self._skip_reasons:
                        self._skip_reasons.append(suppression_reason)
                    if suppression_reason == SuppressionReason.DUPE:
                        self.dupe = True
                if envelope.error_count:
                    cast("list[Envelope]", self.deliveries[delivery.name].setdefault(EnvelopeOutcome.ERROR, [])).append(
                        envelope
                    )
                    self.failed += 1
                else:
                    cast(
                        "list[Envelope]", self.deliveries[delivery.name].setdefault(EnvelopeOutcome.SUPPRESSED, [])
                    ).append(envelope)
                    self.suppressed += 1

        if not envelope:
            delivery_name: str = delivery.name if delivery else "!UNKNOWN!"
            skip_summary: dict[str, Any] = {
                "target_required": delivery.target_required if delivery else "!UNKNOWN!",
                "suppression_reason": str(suppression_reason),
            }
            self.deliveries.setdefault(delivery_name, {})
            if targets:
                skip_summary["targets"] = targets
            self.deliveries[delivery_name][EnvelopeOutcome.SKIPPED] = skip_summary
            self.skipped += 1
            if suppression_reason and suppression_reason not in self._skip_reasons:
                self._skip_reasons.append(suppression_reason)
            implicit_no_target = suppression_reason == SuppressionReason.NO_TARGET and delivery_name in (
                self.implicit_only_deliveries
            )
            if not implicit_no_target and not (suppression_reason and suppression_reason.is_rule):
                # a rule-based skip (occupancy, priority, a delivery condition, snoozed, a
                # disabled transport) is exactly what was configured to happen, and a
                # never-explicitly-asked-for delivery with nothing to target is a routine
                # non-event - neither counts as a miss. Only something that should have gone
                # out but couldn't - because it was actually requested - does.
                self.missed += 1
            if suppression_reason == SuppressionReason.ERROR:
                self.error_count += 1
                self._errors_by_delivery[delivery_name] = self._errors_by_delivery.get(delivery_name, 0) + 1
                self.failed += 1

    def delivery_outcomes(self) -> dict[DeliveryName, tuple[EnvelopeOutcome, str | None]]:
        """One outcome for each delivery that took part in this notification, with the reason when
        skipped: success if any of its envelopes was delivered, else error if any failed (or the
        delivery itself raised), else skipped - its envelopes suppressed, or none generated."""
        outcomes: dict[DeliveryName, tuple[EnvelopeOutcome, str | None]] = {}
        for name, results in self.deliveries.items():
            if results.get(EnvelopeOutcome.SUCCESS):
                outcomes[name] = (EnvelopeOutcome.SUCCESS, None)
                continue
            if results.get(EnvelopeOutcome.ERROR):
                outcomes[name] = (EnvelopeOutcome.ERROR, None)
                continue
            reason: str | None = None
            skipped = results.get(EnvelopeOutcome.SKIPPED)
            if isinstance(skipped, dict):
                reason = skipped.get("suppression_reason")
            suppressed = results.get(EnvelopeOutcome.SUPPRESSED)
            if not reason or reason == "None":
                reason = next(
                    (str(e.skip_reason) for e in suppressed or [] if isinstance(e, Envelope) and e.skip_reason), None
                )
            if reason == SuppressionReason.ERROR:
                outcomes[name] = (EnvelopeOutcome.ERROR, None)
            else:
                outcomes[name] = (EnvelopeOutcome.SKIPPED, reason)
        return outcomes

    def contents(self, diagnostics: bool = False, **_kwargs: Any) -> dict[str, Any]:
        """ArchiveableObject implementation"""
        minimal = not diagnostics
        object_refs = ["context", "ha_context", "people_registry", "delivery_registry"]
        keys_only = ["enabled_scenarios"]
        debug_only = ["debug_trace", "condition_variables"]
        exposed_if_populated = [
            "_delivery_error",
            "message_html",
            "spoken_message",
            "extra_data",
            "actions",
            "_suppression_reason",
            "no_delivery_reason",
            "delivery_provenance",
            "unknown_names",
            "source",
            "original_trace",
            "tracking",
            "tracker_device_id",
            "tracker_id",
        ]
        # fine tune dict order to ease the eye-burden when reviewing archived notifications
        preferred_order = [
            "id",
            "outcome",
            "created",
            "title",
            "message",
            "spoken_message",
            "message_html",
            "priority",
            "source",
            "tracker_device_id",
            "tracker_id",
            "target",
            "stats",
            "delivered",
            "failed",
            "suppressed",
            "skipped",
            "missed",
            "fallback",
            "error_count",
            "dupe",
            "force_resend",
            "delivery_selection",
            "delivery_overrides",
            "delivery_selection",
            "selected_deliveries",
            "no_delivery_reason",
            "delivery_provenance",
            "applied_scenario_names",
            "constrain_scenario_names",
            "required_scenario_names",
            "enabled_scenarios",
            "selected_scenario_names",
            "delivery_exceptions",
            "uncategorized_targets",
            "unassigned_targets",
            "unknown_names",
            "extra_data",
            "deliveries",
            "tracking",
            "actions",
            "delivery_exceptions",
            "original_context",
            "original_trace",
            "version",
        ]
        # preferred fields
        raw: dict[str, Any] = dict(self.__dict__)
        raw["target"] = self._target.as_dict() if self._target else None
        raw["unassigned_targets"] = self._unassigned_targets()
        raw["stats"] = self._delivery_stats()
        raw["version"] = _VERSION
        raw["title"] = self._title
        raw["outcome"] = self.outcome()
        raw["delivery_provenance"] = self.debug_trace.delivery_provenance

        result: dict[str, Any] = {}
        if self.ha_context is not None:
            # Context.as_dict() takes no kwargs, so it can't go through sanitize() like everything else
            original_context = dict(self.ha_context.as_dict())
            user_id = original_context.get("user_id")
            if user_id:
                user_name = self.people_registry.name_for_user_id(user_id)
                if user_name:
                    original_context["user"] = user_name
            raw["original_context"] = original_context
        result.update({
            k: sanitize(raw[k], minimal=minimal, occupancy_only=True, top_level_keys_only=(minimal and k in keys_only))
            for k in preferred_order
            if k in raw and (k not in exposed_if_populated or raw[k])
        })

        # all the rest not explicitly excluded
        result.update({
            k: sanitize(v, minimal=minimal, occupancy_only=True)
            for k, v in raw.items()
            if k not in result
            and k not in exposed_if_populated
            and k not in object_refs
            and not k.startswith("_")
            and (not minimal or k not in keys_only)
            and (not minimal or k not in debug_only)
        })
        # the exposed only if populated fields not already placed by preferred_order
        result.update({
            k: sanitize(raw[k], minimal=minimal, occupancy_only=True)
            for k in exposed_if_populated
            if k not in result and raw.get(k)
        })
        return result

    def _delivery_stats(self) -> dict[str, Any]:
        # delivery_stats: aggregate delivery metrics
        result: dict[str, Any] = {}
        try:
            all_durations: dict[str, float] = {}
            total_ok = 0
            total_all = 0
            for d_name, outcomes in self.deliveries.items():
                for envelope in outcomes.get(EnvelopeOutcome.SUCCESS, []):
                    dur = sum(c.contents().get("elapsed", 0) for c in getattr(envelope, "calls", [])) * 1000
                    all_durations[d_name] = dur
                    total_ok += 1
                    total_all += 1
                for _envelope in outcomes.get(EnvelopeOutcome.ERROR, []):
                    all_durations.setdefault(d_name, 0)
                    total_all += 1
                if outcomes.get(EnvelopeOutcome.SKIPPED):
                    total_all += 1
            if all_durations:
                result = {
                    "total_duration_ms": round(sum(all_durations.values()), 1),
                    "slowest_delivery": max(all_durations, key=lambda k: all_durations[k]),
                    "fastest_delivery": min(all_durations, key=lambda k: all_durations[k]),
                    "delivery_success_rate": round(total_ok / total_all, 2) if total_all else 1.0,
                }
        except Exception as e:
            _LOGGER.warning("SUPERNOTIFY delivery_stats computation failed: %s", e)
        return result

    def base_filename(self) -> str:
        """ArchiveableObject implementation"""
        return f"{self.created.isoformat()[:16].replace(':', '-')}_{self.id}"

    def delivery_data(self, delivery: Delivery | None) -> dict[str, Any]:
        if delivery is None:
            return {}
        delivery_override: DeliveryCustomization | None = self.delivery_overrides.get(delivery.name)
        if delivery_override is None:
            delivery_override = self.delivery_overrides.get(delivery.transport.name)
        # a copy: callers (Envelope.__init__) pop message/title out of this, and the same
        # override can now be shared by more than one delivery on the same transport
        return dict(delivery_override.data) if delivery_override and delivery_override.data else {}

    @property
    def delivered_envelopes(self) -> list[Envelope]:
        result: list[Envelope] = []
        for delivery_result in self.deliveries.values():
            result.extend(cast("list[Envelope]", delivery_result.get(EnvelopeOutcome.SUCCESS, [])))
        return result

    @property
    def undelivered_envelopes(self) -> list[Envelope]:
        result: list[Envelope] = []
        for delivery_result in self.deliveries.values():
            result.extend(cast("list[Envelope]", delivery_result.get(EnvelopeOutcome.SUPPRESSED, [])))
            result.extend(cast("list[Envelope]", delivery_result.get(EnvelopeOutcome.ERROR, [])))
        return result

    async def select_scenarios(self) -> list[str]:
        return [
            s.name for s in self.context.scenario_registry.scenarios.values() if s.evaluate(self.condition_variables)
        ]

    def _filter_resolve_select_targets(
        self, computed_target: Target, delivery: Delivery, stages: tuple[str, str, str, str]
    ) -> Target:
        """Snooze-filter, resolve indirect/scenario targets, then apply delivery target selection."""
        # before the people are resolved to their own targets, and again after selection has
        # resolved areas, floors, labels and groups to entities
        computed_target = self._without_excluded(computed_target)
        computed_target = self.context.snoozer.filter_recipients(
            computed_target,
            self.priority,
            delivery,
            self.media.get(ATTR_MEDIA_CAMERA_ENTITY_ID),
            tags=self.snooze_tags(),
        )
        self.debug_trace.record_target(delivery.name, stages[0], computed_target)
        for indirect_target in self.resolve_indirect_targets(computed_target, delivery):
            computed_target += indirect_target
        self.debug_trace.record_target(delivery.name, stages[1], computed_target)
        computed_target += self.resolve_scenario_targets(delivery)
        computed_target = self._short_circuit_own_entities(computed_target, delivery)
        self.debug_trace.record_target(delivery.name, stages[2], computed_target)
        computed_target = self._without_excluded(delivery.select_targets(computed_target))
        self.debug_trace.record_target(delivery.name, stages[3], computed_target)
        return computed_target

    def _without_excluded(self, target: Target) -> Target:
        if not self._exclude:
            return target
        if self._excluded is None:
            entity_ids, device_ids = self.context.hass_api.resolve_target_exclusion(self._exclude)
            self._excluded = Target({
                ATTR_ENTITY_ID: sorted(entity_ids),
                ATTR_PERSON_ID: sorted(entity_ids),
                ATTR_DEVICE_ID: sorted(device_ids),
            })
        return target - self._excluded

    def generate_targets(
        self, delivery: Delivery, target_override: DeliveryTargetOverride | None = None
    ) -> list[Target]:

        if self._target_required(delivery) == TargetRequired.NEVER:
            # don't waste time computing targets for deliveries that don't need them
            return [Target(None, target_data=delivery.data)]

        computed_target: Target

        if delivery.target_usage == TARGET_USE_FIXED:
            if delivery.target:
                computed_target = delivery.target.safe_copy()
                self.debug_trace.record_target(delivery.name, "100_delivery_default_fixed", computed_target)
            else:
                computed_target = Target(None, target_data=delivery.data)
                self.debug_trace.record_target(delivery.name, "101_delivery_default_fixed_empty", computed_target)
        elif target_override is not None and target_override.fixed:
            # personal deliveries
            computed_target = Target(target_override.fixed)
            self.debug_trace.record_target(delivery.name, "102_delivery_default_fixed", computed_target)

        elif not self._target:
            # Unless there are explicit targets, include everyone on the people registry
            computed_target = self.default_person_ids(delivery)
            self.debug_trace.record_target(delivery.name, "201_no_action_target", computed_target)
        else:
            computed_target = self._target.safe_copy()
            if target_override is not None:
                if target_override.include:
                    computed_target += Target(target_override.include)
                if target_override.exclude:
                    computed_target -= Target(target_override.exclude)
            self.debug_trace.record_target(delivery.name, "202_action_target", computed_target)
            if self._apply_delivery_defaults and INCLUSION_DEFAULT in delivery.inclusion:
                computed_target += self.default_person_ids(delivery)
                self.debug_trace.record_target(delivery.name, "203_action_target_plus_defaults", computed_target)

        # 1st round of filtering for snooze and resolving people->direct targets
        computed_target = self._filter_resolve_select_targets(
            computed_target,
            delivery,
            ("300_post_snooze", "310_resolve_indirect", "320_resolved_scenario_targets", "330_delivery_selection"),
        )
        primary_count = len(computed_target)

        if delivery.target_usage == TARGET_USE_ON_NO_DELIVERY_TARGETS:
            # person_ids survive selection, but aren't targets to deliver to in their own right
            if not computed_target.has_resolved_target() and delivery.target:
                computed_target += delivery.target
                self.debug_trace.record_target(
                    delivery.name, "400_delivery_default_no_delivery_targets", computed_target
                )
        elif delivery.target_usage == TARGET_USE_ON_NO_ACTION_TARGETS:
            if not self._target and delivery.target:
                computed_target += delivery.target
                self.debug_trace.record_target(delivery.name, "401_delivery_default_no_action_targets", computed_target)
        elif delivery.target_usage == TARGET_USE_MERGE_ON_DELIVERY_TARGETS:
            # merge in the delivery defaults if there's a target defined in action call
            if computed_target.has_resolved_target() and delivery.target:
                computed_target += delivery.target
                self.debug_trace.record_target(delivery.name, "402_delivery_merge_on_delivery_targets", computed_target)
        elif delivery.target_usage == TARGET_USE_MERGE_ALWAYS:
            # merge in the delivery defaults even if there's not a target defined in action call
            if delivery.target:
                computed_target += delivery.target
                self.debug_trace.record_target(delivery.name, "403_delivery_merge_always_targets", computed_target)
        elif delivery.target_usage == TARGET_USE_FIXED:
            _LOGGER.debug("SUPERNOTIFY Fixed target on delivery %s", delivery.name)
            self.debug_trace.record_target(delivery.name, "404_fixed_target", computed_target)
        else:
            self.debug_trace.record_target(delivery.name, "405_no_target_usage_match", computed_target)
            _LOGGER.debug("SUPERNOTIFY No useful target definition for delivery %s", delivery.name)

        if len(computed_target) > primary_count:
            _LOGGER.debug(
                "SUPERNOTIFY Delivery config added %s targets for %s",
                len(computed_target) - primary_count,
                delivery.name,
            )

            # 2nd round of filtering for snooze and resolving people->direct targets after delivery target applied
            computed_target = self._filter_resolve_select_targets(
                computed_target,
                delivery,
                ("501_post_snooze", "502_resolve_indirect", "503_resolved_scenario_targets", "504_delivery_selection"),
            )

        # If the action call explicitly specified a target for this delivery, it takes
        # precedence over all resolved/merged targets above.
        delivery_override: DeliveryCustomization | None = self.delivery_overrides.get(delivery.name)
        if delivery_override is None:
            # if override doesn't use a valid delivery name, try a transport name instead
            delivery_override = self.delivery_overrides.get(delivery.transport.name)
        if delivery_override and delivery_override.target and delivery_override.target.has_targets():
            # exclusively scoped to this one delivery, so safe to claim an unqualified value
            override_target = delivery.reclassify_unqualified_target(delivery_override.target)
            self._record_uncategorized(delivery, override_target)
            # handle and resolve indirect targets, like person->mobile device or email
            for indirect_target in self.resolve_indirect_targets(override_target, delivery):
                override_target += indirect_target
            computed_target = delivery.select_targets(self._short_circuit_own_entities(override_target, delivery))
            self.debug_trace.record_target(delivery.name, "600_delivery_override_target", computed_target)

        split_targets: list[Target] = computed_target.split_by_target_data()
        self.debug_trace.record_target(delivery.name, "610_delivery_split_targets", split_targets)

        direct_targets: list[Target] = [t.direct() for t in split_targets]
        self.debug_trace.record_target(delivery.name, "620_narrow_to_direct", direct_targets)

        if self._is_fallback_only(delivery):
            direct_targets = [t - self._already_selected for t in direct_targets]
            self.debug_trace.record_target(delivery.name, "630_fallback_excludes_already_selected", direct_targets)
        for direct_target in direct_targets:
            self._already_selected += direct_target
        # after the uniqueness bookkeeping above, so that only ever deals in what's delivered to
        self._attach_person_ids(delivery, computed_target.person_ids, direct_targets)
        self.debug_trace.record_target(delivery.name, "999_final_cut", direct_targets)
        return direct_targets

    def _attach_person_ids(self, delivery: Delivery, person_ids: list[str], envelope_targets: list[Target]) -> None:
        """Record on each envelope target which of the notification's recipients it reaches

        A recipient is only added to the envelope targets holding one of their own targets
        for this delivery, so one with nothing this delivery can send to, or whose addresses
        were all already sent in an earlier envelope, isn't counted as notified by this one.
        """
        for person_id in person_ids:
            recipient: Recipient | None = self.people_registry.people.get(person_id)
            if recipient is None:
                continue
            recipient_targets: set[str] = set(recipient.target(delivery.name).resolved_targets())
            for envelope_target in envelope_targets:
                if recipient_targets.intersection(envelope_target.resolved_targets()):
                    envelope_target.extend(ATTR_PERSON_ID, person_id)
                    self._reached_person_ids.add(person_id)

    def resolve_scenario_targets(self, delivery: Delivery) -> Target:
        resolved: Target = Target()
        for scenario in self.enabled_scenarios.values():
            customization: DeliveryCustomization | None = scenario.delivery_customization(delivery.name)
            if customization and customization.target and customization.target.has_targets():
                # exclusively scoped to this one delivery, so safe to claim an unqualified value
                reclassified = delivery.reclassify_unqualified_target(customization.target)
                self._record_uncategorized(delivery, reclassified)
                resolved += reclassified
        return resolved

    def _record_uncategorized(self, delivery: Delivery, target: Target) -> None:
        """Track a delivery-scoped target's leftover uncategorised values, once

        `Delivery.reclassify_unqualified_target()` has had its one chance to place them (it
        already logs a warning) - collected here so the caller (`SupernotifyEngine.
        async_send_message()`) can raise a single `UncategorizedTargetError` for the whole
        notification, once delivery has fully finished and everything deliverable is sent.
        """
        if target.has_unknown_targets():
            self.uncategorized_targets.setdefault(delivery.name, [])
            self.uncategorized_targets[delivery.name].extend(target.custom_ids(Target.UNKNOWN_CUSTOM_CATEGORY))

    def _unassigned_targets(self) -> dict[str, list[str]]:
        """Archive-only diagnostic: requested target values with a recognisable category

        (entity_id, email, phone, mobile_app_id, device_id, or an explicit custom category)
        that never ended up in any envelope across the whole notification - as opposed to
        `uncategorized_targets`, which tracks values with no recognisable shape at all - and
        recipients asked for whose own targets didn't reach any delivery. Grouped by category, like `uncategorized_targets`, so a gap is easy to place when
        debugging. Computed here rather than tracked as an instance attribute, since it's
        only ever needed for the archive.
        """
        if not self._target:
            return {}
        result: dict[str, list[str]] = {}
        for category, targets in self._target.direct().targets.items():
            if category == Target.UNKNOWN_CUSTOM_CATEGORY:
                continue
            unassigned = [t for t in targets if t not in self._already_selected.targets.get(category, [])]
            if unassigned:
                result[category] = unassigned
        # a recipient asked for, that no delivery had a target of theirs for
        if unreached := [p for p in self._target.person_ids if p not in self._reached_person_ids]:
            result[ATTR_PERSON_ID] = unreached
        return result

    def all_recipients(self) -> list[Recipient]:
        recipients: list[Recipient] = []
        if self._target:
            # explicit targets given
            recipients.extend(
                self.people_registry.people[pers_ent_id]
                for pers_ent_id in self._target.person_ids
                if pers_ent_id in self.people_registry.people and self.people_registry.people[pers_ent_id].enabled
            )
        elif not self._no_default_recipients:
            # default to all known recipients
            recipients = self.people_registry.enabled_recipients()
        return recipients

    def default_person_ids(self, delivery: Delivery) -> Target:
        # If target not specified on service call or delivery, then default to std list of recipients
        if self._no_default_recipients:
            return Target()
        people: list[Recipient] = self.people_registry.filter_recipients_by_occupancy(delivery.occupancy)
        return Target({
            ATTR_PERSON_ID: [
                p.entity_id for p in people if p.entity_id and delivery.name not in p.disabling_delivery_names()
            ]
        })

    def resolve_indirect_targets(self, target: Target, delivery: Delivery) -> list[Target]:
        # enrich data selected in configuration for this delivery, from direct target definition or attrs like email or phone
        resolved: Target = Target()
        additional: list[Target] = []

        for person_id in target.person_ids:
            recipient: Recipient | None = self.people_registry.people.get(person_id)
            if recipient and recipient.enabled:
                # the person's own mobile devices only appear now, after the snooze filter has run on
                # the action's targets, so a snoozed device is dropped here - the person stays in the
                # target, as the link back to who is being notified
                recipient_target = self.context.snoozer.filter_mobile_app_ids(
                    recipient.target(delivery.name, devices_only=delivery.name in self.device_only_deliveries),
                    self.priority,
                    delivery,
                )
                recipient_target = self._without_idle_devices(recipient, recipient_target, delivery)
                if recipient_target.target_specific_data:
                    additional.append(recipient_target)
                else:
                    resolved += recipient_target
            else:
                _LOGGER.debug("SUPERNOTIFY Skipping recipient %s with enabled switched off", person_id)

        return [resolved, *additional]

    def _without_idle_devices(self, recipient: Recipient, target: Target, delivery: Delivery) -> Target:
        """Drop the person's devices that nobody is using, such as a sleeping Mac or a
        watch that isn't worn - unless critical, or asked for with `include_idle_devices`

        Only the person's own devices, as they're resolved: a mobile_app_id given directly in
        the action is always notified. One that isn't a mobile app has a delivery of its own, so is only
        dropped where a mobile app delivery reaches the person instead
        """
        if self.include_idle_devices or self.priority == PRIORITY_CRITICAL:
            return target
        idle_apps: dict[str, str] = recipient.idle_mobile_app_ids(target.mobile_app_ids, self.context.hass_api)
        idle_others: dict[str, str] = {}
        if delivery.name in self.device_only_deliveries:
            idle_others = recipient.idle_device_ids(target.device_ids, self.context.hass_api)
            if idle_others and not self._reached_on_mobile_app(recipient):
                idle_others = {}
        idle: dict[str, str] = {**idle_apps, **idle_others}
        if not idle:
            return target
        _LOGGER.debug("SUPERNOTIFY Skipping idle devices of %s: %s", recipient.entity_id, idle)
        skipped: dict[str, str] = self.debug_trace.delivery_artefacts.get(delivery.name, {}).get(
            "idle_mobile_devices", {}
        )
        self.debug_trace.record_delivery_artefact(delivery.name, "idle_mobile_devices", {**skipped, **idle})
        return target - Target({ATTR_MOBILE_APP_ID: list(idle_apps), ATTR_DEVICE_ID: list(idle_others)})

    def _reached_on_mobile_app(self, recipient: Recipient) -> bool:
        """Whether this notification goes to any of the person's mobile devices, at least one of which is always
        notified, even where they're all idle"""
        snoozer = self.context.snoozer
        for name in self.selected_deliveries:
            delivery: Delivery | None = self.delivery_registry.deliveries.get(name)
            if (
                delivery is None
                or ATTR_MOBILE_APP_ID not in delivery.target_categories
                or name in recipient.disabling_delivery_names()
                or self.delivery_skip_reason(delivery) is not None
                or recipient not in self.people_registry.filter_recipients_by_occupancy(delivery.occupancy)
            ):
                continue
            person = snoozer.filter_recipients(
                Target({ATTR_PERSON_ID: [recipient.entity_id]}),
                self.priority,
                delivery,
                self.media.get(ATTR_MEDIA_CAMERA_ENTITY_ID),
                tags=self.snooze_tags(),
            )
            if (
                person.person_ids
                and snoozer.filter_mobile_app_ids(recipient.target(name), self.priority, delivery).mobile_app_ids
            ):
                return True
        return False

    def generate_envelopes(self, delivery: Delivery, targets: list[Target]) -> list[Envelope]:
        # now the list of recipients determined, resolve this to target addresses or entities

        envelopes: list[Envelope] = []
        target_required = self._target_required(delivery)
        for target in targets:
            # a target is always generated, even if there are no recipients
            if target.has_resolved_target() or target_required != TargetRequired.ALWAYS:
                envelope_data = {}

                # least priority - delivery derived data
                envelope_data.update(delivery.data)
                # next least priority - target derived data
                if target.target_data and not target.target_data_is_specific:
                    envelope_data.update(target.target_data)

                # scenario applied at cross-delivery level in apply_enabled_scenarios
                for scenario in self.enabled_scenarios.values():
                    customization: DeliveryCustomization | None = scenario.delivery_customization(delivery.name)
                    if customization and customization.data:
                        envelope_data.update(customization.data)

                # a recipient's own data for the delivery wins over any scenario's
                if target.target_data and target.target_data_is_specific:
                    envelope_data.update(target.target_data)

                # apply data from action call last to prioritize it
                envelope_data.update(self.extra_data)  # action call data

                envelopes.append(
                    Envelope(delivery, self, target, envelope_data, context=self.context, ha_context=self.ha_context)
                )

        return envelopes
