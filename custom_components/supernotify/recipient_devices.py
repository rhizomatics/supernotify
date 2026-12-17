"""The devices shown under each recipient in the integration, each linked to the original device that Home Assistant
has for it, and their settings, which are kept in the recipient's subentry

These access Home Assistant directly rather than by HomeAssistantAPI, since they're the config entry's own devices
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from . import DOMAIN
from .const import CONF_IN_USE_ENTITY, CONF_MOBILE_APP_ID, CONF_MOBILE_DEVICES, OVERRIDE_KIND_RECIPIENT
from .device import ha_missing_device_id

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from . import SupernotifyConfigEntry
    from .people import Recipient
    from .select import SupernotifyInUseSensorSelect
    from .switch import SupernotifyDeviceSwitch

_LOGGER = logging.getLogger(__name__)


def linked_device(entry: SupernotifyConfigEntry, key: str) -> dict[str, Any]:
    """A device to show under its recipient, which Home Assistant links to the original by the identifiers and
    connections they share. One that's gone from Home Assistant is still shown, so it can be removed. As a dict, for a DeviceInfo"""
    device = entry.runtime_data.context.hass_api.find_device(key)
    if device is None:
        owner = entry.runtime_data.context.people_registry.owner_of_device(key)
        name = owner.devices[key].get(CONF_MOBILE_APP_ID) if owner else None
        return {"identifiers": {ha_missing_device_id(entry.entry_id, key)}, "name": name or key}
    return {
        "identifiers": set(device.identifiers),
        "connections": set(device.connections),
        "name": device.name_by_user or device.name or key,
        "manufacturer": device.manufacturer,
        "model": device.model,
        "model_id": device.model_id,
    }


@callback
def async_sync_devices(hass: HomeAssistant, entry: SupernotifyConfigEntry) -> None:
    """Make the devices shown under the recipients match the devices they have now, with their current names"""
    registry = dr.async_get(hass)
    people = entry.runtime_data.context.people_registry
    subentry_ids = people.subentry_ids(entry.subentries)
    existing = [
        d
        for d in dr.async_entries_for_config_entry(registry, entry.entry_id)
        if isinstance(d, dr.DeviceEntry) and _is_recipient_device(entry, d)
    ]
    wanted: set[str] = set()
    for recipient in people.people.values():
        subentry_id = subentry_ids.get(recipient.key or "")
        for key in recipient.devices:
            info = linked_device(entry, key)
            for device in existing:
                if device.identifiers & info["identifiers"] and device.config_subentry_id != subentry_id:
                    _async_move_device(hass, device, subentry_id)
            linked = registry.async_get_or_create(
                config_entry_id=entry.entry_id, config_subentry_id=subentry_id, **info
            )
            wanted.add(linked.id)
    # kept while only their notify action is missing, as when mobile_app is slow to start
    unreachable = {
        identifier
        for recipient in people.people.values()
        for key in recipient.unreachable_device_ids
        for identifier in linked_device(entry, key)["identifiers"]
    }
    for device in existing:
        if device.id in wanted or device.identifiers & unreachable:
            continue
        _LOGGER.info("SUPERNOTIFY Removing device %s, no longer a recipient's", device.name)
        registry.async_remove_device(device.id)


@callback
def async_track_device_entities(
    hass: HomeAssistant,
    entry: SupernotifyConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
    entities_for: Callable[
        [Recipient, str, dict[str, Any]], Sequence[SupernotifyDeviceSwitch | SupernotifyInUseSensorSelect]
    ],
    domain: str,
    optional_setting: str,
) -> None:
    """Add a platform's entities for each recipient's device, now and whenever a phone is added, removed or renamed,
    and remove any no longer of use to a device that's still there, including the one for `optional_setting` where it
    stopped being of use before a restart"""
    people = entry.runtime_data.context.people_registry
    subentry_ids = people.subentry_ids(entry.subentries)
    registry = er.async_get(hass)
    tracked: dict[str, SupernotifyDeviceSwitch | SupernotifyInUseSensorSelect] = {}

    @callback
    def async_update() -> None:
        async_sync_devices(hass, entry)
        wanted: set[str] = set()
        for recipient in people.people.values():
            added: list[SupernotifyDeviceSwitch | SupernotifyInUseSensorSelect] = []
            for key, device in recipient.devices.items():
                for entity in entities_for(recipient, key, device):
                    unique_id = str(entity.unique_id)
                    wanted.add(unique_id)
                    if unique_id not in tracked:
                        tracked[unique_id] = entity
                        added.append(entity)
                    elif tracked[unique_id].hass:
                        tracked[unique_id].async_write_ha_state()
            if added:
                async_add_entities(added, config_subentry_id=subentry_ids.get(recipient.key or ""))
        for unique_id in tracked.keys() - wanted:
            entity = tracked[unique_id]
            if not entity.entity_id or registry.async_get(entity.entity_id) is None:
                # Home Assistant removed it with its device
                del tracked[unique_id]
            elif people.owner_of_device(entity.device_key) is not None:
                registry.async_remove(entity.entity_id)
                del tracked[unique_id]
            else:
                # the device can't be notified for now, so is kept, as unavailable
                entity.async_write_ha_state()

    people.on_devices_changed.append(async_update)
    async_update()
    for recipient in people.people.values():
        for key in recipient.devices:
            unique_id = f"device_{key}_{optional_setting}"
            if unique_id not in tracked and (entity_id := registry.async_get_entity_id(domain, DOMAIN, unique_id)):
                registry.async_remove(entity_id)


def _async_move_device(hass: HomeAssistant, device: dr.DeviceEntry, subentry_id: str | None) -> None:
    """Show a device under another recipient, with its switches first, since Home Assistant removes any left
    behind, and with them any change made to their names"""
    entity_registry = er.async_get(hass)
    for switch in er.async_entries_for_device(entity_registry, device.id, include_disabled_entities=True):
        if switch.config_entry_id == device.config_entry_id:
            entity_registry.async_update_entity(switch.entity_id, config_subentry_id=subentry_id)
    dr.async_get(hass).async_update_device(device.id, new_config_subentry_id=subentry_id)


def _is_recipient_device(entry: SupernotifyConfigEntry, device: dr.AnyDeviceEntry) -> bool:
    """False for the integration's own device, and the transports'"""
    missing_prefix = ha_missing_device_id(entry.entry_id, "")[1]
    return all(i[0] != DOMAIN or i[1].startswith(missing_prefix) for i in device.identifiers)


@callback
def async_save_devices(
    hass: HomeAssistant,
    entry: SupernotifyConfigEntry,
    recipient: Recipient,
    devices: list[dict[str, Any]],
    reload: bool = True,
) -> None:
    """Store the configuration of a recipient's devices in their subentry, which reloads the integration, unless
    it's in use already, or another change that will do so is about to be made"""
    engine = entry.runtime_data
    subentry_id = engine.context.people_registry.subentry_ids(entry.subentries)[recipient.key or ""]
    subentry = entry.subentries[subentry_id]
    data = {**subentry.data, CONF_MOBILE_DEVICES: devices}
    if not reload:
        engine.applied_config[subentry_id] = (subentry.title, data)
    hass.config_entries.async_update_subentry(entry, subentry, data=data)


@callback
def async_change_device_setting(
    hass: HomeAssistant,
    entry: SupernotifyConfigEntry,
    recipient: Recipient,
    key: str,
    setting: str,
    value: bool | str | None,
) -> None:
    """Change a setting of a recipient's device, and store it, putting it to use here rather than by a reload"""
    engine = entry.runtime_data
    devices = recipient.configure_device(key, **{setting: value})
    engine.context.people_registry.resolve_mobile_devices()
    async_save_devices(hass, entry, recipient, devices, reload=False)
    # the recipient's own switch lists their devices
    if switch := engine.override_switches.get(f"{OVERRIDE_KIND_RECIPIENT}_{recipient.name}"):
        switch.async_write_ha_state()
    if setting == CONF_IN_USE_ENTITY:
        # the switch for notifying it anyway comes and goes with its sensor
        engine.context.people_registry.async_update_device_entities()


@callback
def async_remove_device(hass: HomeAssistant, entry: SupernotifyConfigEntry, device: dr.AnyDeviceEntry) -> bool:
    """Whether Home Assistant may delete a device, having removed it from its recipient. Not one that was
    discovered, since it would only be back, nor the integration's own"""
    if not _is_recipient_device(entry, device):
        return False
    people = entry.runtime_data.context.people_registry
    for recipient in people.people.values():
        for key in recipient.devices:
            if not linked_device(entry, key)["identifiers"] & device.identifiers:
                continue
            if key in recipient.discovered_device_ids:
                raise HomeAssistantError(
                    translation_domain=DOMAIN,
                    translation_key="device_discovered",
                    translation_placeholders={"device": device.name_by_user or device.name or key},
                )
            _released, devices = recipient.release_device(key)
            async_save_devices(hass, entry, recipient, devices)
            return True
    return True
