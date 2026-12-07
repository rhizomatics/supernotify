"""Binary sensor platform: scenario and recipient state as real Home Assistant entities.

Forwarded to from async_setup_entry in __init__.py once the SupernotifyEngine (entry.
runtime_data) is fully initialized - scenario_registry.scenarios and people_registry.people are
already populated by then, mirroring notify.py's own async_setup_entry for recipient notify
entities.

These replace the raw entity registry and hass.states.async_set() writes previously used
for these binary_sensors (see upstream issue #175, "Part B"): real
BinarySensorEntity objects grouped under a single SuperNotify device, instead of a bare
entity_registry entry with a hand-written state and no Entity object behind it.

Both are read-only: enabling and disabling a scenario or recipient is done by its switch entity
(switch.py). The scenario binary_sensor is the only place a scenario's state - whether its
conditions currently hold, as opposed to whether it is enabled - is exposed, so is kept for
everyone, for any scenario that hasn't opted out with expose_state. For a scenario with conditions
it is read-only, while one without conditions has a manual binary_sensor, which is the control for
whether it applies, set from outside Supernotify. The recipient binary_sensor only mirrors the switch, so is deprecated, and only kept
for an existing install that already has it, never created for a new one. A one-off repair tells
anyone with it enabled that it will be removed in a future version (see repairs.py).

The delivery and transport binary_sensors are deprecated in the same way: enabling and disabling
moved to their switches, so these only mirror whether each is enabled, are kept only for an
existing install that already has them, and only for a delivery or transport that is loaded. A
one-off repair tells anyone with one enabled that they will be removed in a future version.

entity_id and unique_id are chosen deliberately to line up with the raw state writes these
entities replaced (binary_sensor.supernotify_scenario_<name> / _recipient_<name>, unique_id
"scenario_<name>" / "recipient_<name>" / "delivery_<name>" / "transport_<name>" with no
config-entry prefix) so that upgrading an existing installation adopts the same registry entry
and history instead of creating a duplicate.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.const import STATE_OFF, STATE_ON, EntityCategory, Platform
from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.restore_state import RestoreEntity

from . import DOMAIN
from .common import sanitize
from .const import (
    CONF_DEPRECATED_ENTITIES,
    CONF_HOUSEKEEPING,
    DELIVERY_UNRECORDED_ATTRIBUTES,
    OVERRIDE_KIND_DELIVERY,
    OVERRIDE_KIND_TRANSPORT,
    TRANSPORT_UNRECORDED_ATTRIBUTES,
)
from .hass_api import ha_device_info
from .repairs import (
    DELIVERY_TRANSPORT_BINARY_SENSOR_DEPRECATED_ISSUE_ID,
    RECIPIENT_BINARY_SENSOR_DEPRECATED_ISSUE_ID,
    async_create_delivery_transport_binary_sensor_deprecated_issue,
    async_create_recipient_binary_sensor_deprecated_issue,
)

_LOGGER = logging.getLogger(__name__)

if TYPE_CHECKING:
    from homeassistant.core import Event, HomeAssistant
    from homeassistant.helpers.device_registry import DeviceInfo
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
    from homeassistant.helpers.event import EventStateChangedData

    from . import SupernotifyConfigEntry
    from .delivery import Delivery, DeliveryRegistry
    from .people import PeopleRegistry, Recipient
    from .scenario import Scenario, ScenarioRegistry
    from .transport import Transport

# Entities are pushed, never polled, and their actions only change local state
PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SupernotifyConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Expose the state of each scenario, and keep the deprecated recipient, delivery and
    transport binary_sensors for an install that has them."""
    service = entry.runtime_data
    device_info = ha_device_info(entry.entry_id)

    entity_registry = er.async_get(hass)
    entities: list[BinarySensorEntity] = []
    for scenario in service.context.scenario_registry.scenarios.values():
        if service.context.scenario_registry.scenario_has_state(scenario):
            sensor_class = (
                SupernotifyScenarioManualBinarySensor if scenario.is_manual else SupernotifyScenarioBinarySensor
            )
            entities.append(sensor_class(scenario, service.context.scenario_registry, device_info))
        elif entity_id := entity_registry.async_get_entity_id(
            Platform.BINARY_SENSOR, DOMAIN, f"scenario_{scenario.name}"
        ):
            # an install from before that has since opted out with expose_state - remove it
            # rather than leave it as an entity that's no longer provided
            _LOGGER.info("SUPERNOTIFY Removing binary_sensor for scenario %s, it has no state to show", scenario.name)
            entity_registry.async_remove(entity_id)
            hass.states.async_remove(entity_id)

    # The recipient, delivery and transport binary_sensors are deprecated, so only kept for an
    # existing install that already has them, and never published for anyone new - which
    # includes a recipient, delivery or transport added to an existing install. Whether an entity
    # exists is known from its registry entry, which is only created by adding the entity.
    # Housekeeping's deprecated_entities switched off removes them, for good.
    if not entry.options.get(CONF_HOUSEKEEPING, {}).get(CONF_DEPRECATED_ENTITIES, True):
        async_remove_deprecated_entities(hass, entry.entry_id)
        async_add_entities(entities)
        return
    in_use = False
    for recipient in service.context.people_registry.people.values():
        registry_entry = _existing_row(entity_registry, f"recipient_{recipient.name}")
        if registry_entry is not None:
            entities.append(SupernotifyRecipientBinarySensor(recipient, service.context.people_registry, device_info))
            # only worth a warning if somebody could still be relying on it
            in_use = in_use or registry_entry.disabled_by is None

    delivery_registry = service.context.delivery_registry
    legacy_in_use = False
    legacy_sensors: list[SupernotifyLegacyBinarySensor] = [
        SupernotifyTransportBinarySensor(transport, delivery_registry, device_info)
        for transport in delivery_registry.transports.values()
    ]
    legacy_sensors.extend(
        SupernotifyDeliveryBinarySensor(delivery, delivery_registry, device_info)
        for delivery in delivery_registry.deliveries.values()
    )
    for legacy_sensor in legacy_sensors:
        registry_entry = _existing_row(entity_registry, legacy_sensor.unique_id or "")
        if registry_entry is not None:
            entities.append(legacy_sensor)
            legacy_in_use = legacy_in_use or registry_entry.disabled_by is None

    async_add_entities(entities)
    if in_use:
        async_create_recipient_binary_sensor_deprecated_issue(hass)
    if legacy_in_use:
        async_create_delivery_transport_binary_sensor_deprecated_issue(hass)


def _existing_row(entity_registry: er.EntityRegistry, unique_id: str) -> er.RegistryEntry | None:
    """The registry entry of one of our binary_sensors, if an earlier version already created it."""
    entity_id = entity_registry.async_get_entity_id(Platform.BINARY_SENSOR, DOMAIN, unique_id)
    return entity_registry.async_get(entity_id) if entity_id else None


class SupernotifyScenarioBinarySensor(BinarySensorEntity):
    """A scenario's evaluated condition state - whether it currently applies, as opposed to
    whether it is enabled, which is the scenario switch. A scenario with no conditions to
    evaluate gets SupernotifyScenarioManualBinarySensor instead.

    Read-only: writing its state does not enable or disable the scenario.

    See ScenarioRegistry._scenario_state()/scenario_is_on() for how ON/OFF/unknown is derived,
    and async_refresh_scenario_states() for what triggers a re-read of this entity's state.
    """

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_translation_key = "scenario"
    _attr_should_poll = False

    def __init__(self, scenario: Scenario, registry: ScenarioRegistry, device_info: DeviceInfo) -> None:
        self._scenario = scenario
        self._registry = registry
        self._attr_unique_id = f"scenario_{scenario.name}"
        self._attr_device_info = device_info
        self._attr_translation_placeholders = {"scenario": scenario.alias or scenario.name}
        # Setting entity_id directly is not preferred Home Assistant practice - see
        # SupernotifyScenarioSwitch for why it's done anyway, and why it can't change the
        # entity_id of an existing install.
        self.entity_id = f"binary_sensor.{DOMAIN}_scenario_{scenario.name}"

    @property
    def is_on(self) -> bool | None:
        return self._registry.scenario_is_on(self._scenario)

    @property
    def extra_state_attributes(self) -> dict[str, object]:
        attributes: dict[str, object] = sanitize(self._scenario.attributes(include_condition=False))
        return attributes

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._registry.register_entity(self._scenario.name, self)

    async def async_will_remove_from_hass(self) -> None:
        self._registry.unregister_entity(self._scenario.name)
        await super().async_will_remove_from_hass()


class SupernotifyScenarioManualBinarySensor(SupernotifyScenarioBinarySensor, RestoreEntity):
    """The state of a scenario that has no conditions of its own to evaluate, set from outside
    Supernotify - typically a script or automation writing its state, or calling a service on it.

    Unlike the condition binary_sensor, this is the control: whatever it is set to is applied
    back to the scenario, which then evaluates true while it is on, in the same way as one whose
    conditions hold. It is restored across a restart. Whether the scenario is enabled is still
    the scenario switch, and a disabled scenario never applies whatever this is set to.
    """

    _attr_translation_key = "scenario_manual"

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last_state = await self.async_get_last_state()
        if last_state is not None and last_state.state in (STATE_ON, STATE_OFF):
            self._scenario.manual_active = last_state.state == STATE_ON
        self.async_on_remove(async_track_state_change_event(self.hass, [self.entity_id], self._async_state_changed))

    @callback
    def _async_state_changed(self, event: Event[EventStateChangedData]) -> None:
        """Apply a state written to this entity from outside back to the scenario"""
        new_state = event.data["new_state"]
        if new_state is None or new_state.state not in (STATE_ON, STATE_OFF):
            return
        active = new_state.state == STATE_ON
        if active != self._scenario.manual_active:
            _LOGGER.info("SUPERNOTIFY Scenario %s manually set %s", self._scenario.name, new_state.state)
            self._scenario.manual_active = active
            # put back the entity's own attributes, which a plain state write would have replaced,
            # attributed to whatever wrote the state
            self.async_set_context(event.context)
            self.async_write_ha_state()


class SupernotifyRecipientBinarySensor(BinarySensorEntity):
    """Whether a recipient is currently enabled for delivery. Deprecated, see the recipient switch.

    Read-only: writing its state no longer enables or disables the recipient.
    """

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    # No device_class: CONNECTIVITY (a previous version of this class) is semantically wrong
    # here - it means online/offline device reachability, not "enabled for delivery", and made
    # a disabled recipient show as "Disconnected" in the dashboard. Icon (see icons.json) and
    # translation_key below already carry the meaning without borrowing a misleading one.
    _attr_translation_key = "recipient"
    _attr_should_poll = False

    def __init__(self, recipient: Recipient, registry: PeopleRegistry, device_info: DeviceInfo) -> None:
        self._recipient = recipient
        self._registry = registry
        self._attr_unique_id = f"recipient_{recipient.name}"
        self._attr_device_info = device_info
        self._attr_translation_placeholders = {"recipient": recipient.alias or recipient.name}
        # Setting entity_id directly is not preferred Home Assistant practice - see
        # SupernotifyScenarioSwitch for why it's done anyway, and why it can't change the
        # entity_id of an existing install.
        self.entity_id = f"binary_sensor.{DOMAIN}_recipient_{recipient.name}"

    @property
    def is_on(self) -> bool:
        return self._recipient.enabled

    @property
    def extra_state_attributes(self) -> dict[str, object]:
        attributes: dict[str, object] = sanitize(self._recipient.attributes())
        return attributes

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._registry.register_entity(self._recipient.name, self)

    async def async_will_remove_from_hass(self) -> None:
        self._registry.unregister_entity(self._recipient.name)
        await super().async_will_remove_from_hass()


class SupernotifyLegacyBinarySensor(BinarySensorEntity):
    """Whether a delivery or transport is currently enabled. Deprecated, see its switch.

    Read-only: writing its state no longer enables or disables anything. No entity_id is set,
    as none is needed: an existing registry entry, found by unique_id, always provides it.
    """

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False
    _attr_should_poll = False

    def __init__(
        self, kind: str, model: Delivery | Transport, registry: DeliveryRegistry, device_info: DeviceInfo
    ) -> None:
        self._model = model
        self._registry = registry
        self._key = f"{kind}_{model.name}"
        self._attr_unique_id = self._key
        self._attr_device_info = device_info
        self._attr_translation_placeholders = {kind: model.alias or model.name}

    @property
    def is_on(self) -> bool:
        return bool(self._model.enabled)

    @property
    def extra_state_attributes(self) -> dict[str, object]:
        attributes: dict[str, object] = sanitize(self._model.attributes())
        return attributes

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._registry.register_entity(self._key, self)

    async def async_will_remove_from_hass(self) -> None:
        self._registry.unregister_entity(self._key)
        await super().async_will_remove_from_hass()


class SupernotifyDeliveryBinarySensor(SupernotifyLegacyBinarySensor):
    """Whether a delivery is currently enabled. Deprecated, see the delivery switch."""

    _attr_translation_key = "delivery"
    _unrecorded_attributes = DELIVERY_UNRECORDED_ATTRIBUTES

    def __init__(self, delivery: Delivery, registry: DeliveryRegistry, device_info: DeviceInfo) -> None:
        super().__init__(OVERRIDE_KIND_DELIVERY, delivery, registry, device_info)


class SupernotifyTransportBinarySensor(SupernotifyLegacyBinarySensor):
    """Whether a transport is currently enabled. Deprecated, see the transport switch."""

    _attr_translation_key = "transport"
    _unrecorded_attributes = TRANSPORT_UNRECORDED_ATTRIBUTES

    def __init__(self, transport: Transport, registry: DeliveryRegistry, device_info: DeviceInfo) -> None:
        super().__init__(OVERRIDE_KIND_TRANSPORT, transport, registry, device_info)


_DEPRECATED_UNIQUE_ID_PREFIXES = ("recipient_", "delivery_", "transport_")


def deprecated_entity_ids(hass: HomeAssistant, entry_id: str) -> list[str]:
    """The deprecated recipient, delivery and transport binary_sensors this entry still has"""
    return [
        e.entity_id
        for e in er.async_entries_for_config_entry(er.async_get(hass), entry_id)
        if e.domain == Platform.BINARY_SENSOR and e.unique_id.startswith(_DEPRECATED_UNIQUE_ID_PREFIXES)
    ]


def async_remove_deprecated_entities(hass: HomeAssistant, entry_id: str) -> None:
    """Remove the deprecated binary_sensors, and the repairs asking for them to be replaced"""
    entity_registry = er.async_get(hass)
    for entity_id in deprecated_entity_ids(hass, entry_id):
        _LOGGER.info("SUPERNOTIFY Removing deprecated %s", entity_id)
        entity_registry.async_remove(entity_id)
        hass.states.async_remove(entity_id)
    for issue_id in (RECIPIENT_BINARY_SENSOR_DEPRECATED_ISSUE_ID, DELIVERY_TRANSPORT_BINARY_SENSOR_DEPRECATED_ISSUE_ID):
        ir.async_delete_issue(hass, DOMAIN, issue_id)
