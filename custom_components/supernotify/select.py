"""Select platform: which sensor says whether a recipient's device is in use.

Only for a device whose sensor Supernotify doesn't find for itself, as it does for a Mac or a Wear OS watch. Whether to
notify the device anyway is its own switch, see switch.py. Like that one, this changes the configuration itself, in the
recipient's subentry, so there's nothing to restore.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.components.select import DOMAIN as SELECT_DOMAIN
from homeassistant.components.select import SelectEntity
from homeassistant.const import EntityCategory
from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo

from .const import CONF_DELIVERY, CONF_IN_USE_ENTITY, CONF_MOBILE_APP_ID
from .recipient_devices import async_change_device_setting, async_track_device_entities, linked_device

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from . import SupernotifyConfigEntry
    from .people import Recipient

# Entities are pushed, never polled, and their actions only change local state
PARALLEL_UPDATES = 0

OPTION_NOT_SET = "not_set"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SupernotifyConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add a choice of sensor for each device that can be left out when idle, and has sensors to choose from."""
    devices = entry.runtime_data.context.hass_api.devices

    @callback
    def selects_for(recipient: Recipient, key: str, device: dict[str, Any]) -> list[SupernotifyInUseSensorSelect]:
        if not (device.get(CONF_MOBILE_APP_ID) or device.get(CONF_DELIVERY)):
            # nothing notifies it that could leave it out
            return []
        known: str | None = devices.known_in_use_entity(key)
        chosen: bool = device.get(CONF_IN_USE_ENTITY) != known
        if chosen or (known is None and devices.binary_sensors(key)):
            return [SupernotifyInUseSensorSelect(entry, recipient, key)]
        return []

    async_track_device_entities(hass, entry, async_add_entities, selects_for, SELECT_DOMAIN, CONF_IN_USE_ENTITY)


class SupernotifyInUseSensorSelect(SelectEntity):
    """The binary_sensor that's off when nobody is using a recipient's device, from those the device has"""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.CONFIG
    _attr_should_poll = False
    _attr_translation_key = "device_in_use_entity"

    def __init__(self, entry: SupernotifyConfigEntry, recipient: Recipient, key: str) -> None:
        self._entry = entry
        self._recipient = recipient
        self.device_key = key
        self._attr_unique_id = f"device_{key}_{CONF_IN_USE_ENTITY}"
        self._attr_device_info = DeviceInfo(**linked_device(entry, key))

    @property
    def available(self) -> bool:
        return self.device_key in self._recipient.devices

    @property
    def _chosen(self) -> str | None:
        return self._recipient.devices.get(self.device_key, {}).get(CONF_IN_USE_ENTITY)

    def _sensors(self) -> dict[str, str]:
        """The entity_id of each sensor there is to choose, by name, or by entity_id where two have the same name"""
        sensors = self._entry.runtime_data.context.hass_api.devices.binary_sensors(self.device_key)
        if self._chosen and self._chosen not in sensors:
            # given in YAML, or since moved to another device
            sensors[self._chosen] = self._chosen
        names = list(sensors.values())
        return {
            entity_id if names.count(name) > 1 or name == OPTION_NOT_SET else name: entity_id
            for entity_id, name in sensors.items()
        }

    @property
    def options(self) -> list[str]:
        return [OPTION_NOT_SET, *sorted(self._sensors())]

    @property
    def current_option(self) -> str | None:
        return next((name for name, entity_id in self._sensors().items() if entity_id == self._chosen), OPTION_NOT_SET)

    async def async_select_option(self, option: str) -> None:
        sensor: str | None = self._sensors().get(option)
        async_change_device_setting(
            self.hass, self._entry, self._recipient, self.device_key, CONF_IN_USE_ENTITY, sensor
        )
