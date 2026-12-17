"""Devices that can be notified: discovery, the mobile apps found, and Supernotify's own devices

What Home Assistant knows of a device is read through HomeAssistantAPI, never from `hass` here
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from homeassistant.const import ATTR_DEVICE_ID, CONF_ACTION, CONF_DEVICE_ID, STATE_UNAVAILABLE
from homeassistant.helpers import device_registry as dr
from homeassistant.util import slugify

from . import DOMAIN
from .const import (
    ATTR_MOBILE_APP_ID,
    ATTR_USER_ID,
    CONF_DEVICE_LABELS,
    CONF_DEVICE_TRACKER,
    CONF_IN_USE_ENTITY,
    CONF_MOBILE_APP_ID,
    CONF_USER_ID,
    IN_USE_SENSOR_IDS,
    MANUFACTURER_APPLE,
)
from .model import SelectionRule
from .options import (
    OPTION_DEVICE_AREA_SELECT,
    OPTION_DEVICE_DISCOVERY,
    OPTION_DEVICE_DOMAIN,
    OPTION_DEVICE_LABEL_SELECT,
    OPTION_DEVICE_MANUFACTURER_SELECT,
    OPTION_DEVICE_MODEL_SELECT,
    OPTION_DEVICE_OS_SELECT,
)
from .target import Target

if TYPE_CHECKING:
    from collections.abc import Iterable

    from homeassistant.helpers.device_registry import AnyDeviceEntry, DeviceEntry, DeviceRegistry
    from homeassistant.helpers.entity_registry import EntityRegistry

    from .hass_api import HomeAssistantAPI

# avoid importing from homeassistant.components.mobile_app.const and triggering dependency chain

ATTR_OS_NAME = "os_name"
ATTR_OS_VERSION = "os_version"
ATTR_APP_VERSION = "app_version"
ATTR_DEVICE_NAME = "device_name"
ATTR_MANUFACTURER = "manufacturer"
ATTR_MODEL = "model"

MOBILE_APP_DOMAIN = "mobile_app"
_MISSING_DEVICE_MARK = "_device_"

_LOGGER = logging.getLogger(__name__)


@dataclass
class TrackedDeviceDetails:
    device_id: str
    device_labels: list[str] | None = None
    mobile_app_id: str | None = None
    device_name: str | None = None
    device_tracker: str | None = None
    action: str | None = None
    user_id: str | None = None
    area_id: str | None = None
    manufacturer: str | None = None
    model: str | None = None
    os_name: str | None = None
    os_version: str | None = None
    app_version: str | None = None
    identifiers: set[tuple[str, str]] | None = None
    in_use_entity: str | None = None

    def as_dict(self) -> dict[str, str | list[str] | None]:
        return {
            CONF_MOBILE_APP_ID: self.mobile_app_id,
            ATTR_DEVICE_NAME: self.device_name,
            CONF_DEVICE_ID: self.device_id,
            CONF_USER_ID: self.user_id,
            CONF_DEVICE_TRACKER: self.device_tracker,
            CONF_ACTION: self.action,
            ATTR_OS_NAME: self.os_name,
            ATTR_OS_VERSION: self.os_version,
            ATTR_APP_VERSION: self.app_version,
            ATTR_MANUFACTURER: self.manufacturer,
            ATTR_MODEL: self.model,
            CONF_DEVICE_LABELS: self.device_labels,
            CONF_IN_USE_ENTITY: self.in_use_entity,
        }

    def __eq__(self, other: object) -> bool:
        """Test support"""
        as_dict = getattr(other, "as_dict", None)
        return other is not None and callable(as_dict) and as_dict() == self.as_dict()


def companion_sensor_id(unique_id: str | None) -> str | None:
    """The sensor's own id in the Companion app, from a `mobile_app` entity's unique id

    mobile_app registers each sensor as `<webhook_id>_<sensor id>`, and a webhook id is
    hex, so has no underscore of its own
    """
    if not unique_id or "_" not in unique_id:
        return None
    return unique_id.split("_", 1)[1]


def ha_device_info(entry_id: str) -> dr.DeviceInfo:
    """Home Assistant device-registry DeviceInfo for the single 'SuperNotify' device.

    Groups the platform entities in binary_sensor.py/sensor.py/switch.py (scenario/recipient
    state and control, notification/failure counters) under one device in the HA device
    registry. Unrelated to `TrackedDeviceDetails` above, which describes a discovered mobile_app
    device for targeting.
    """
    return dr.DeviceInfo(
        identifiers={(DOMAIN, entry_id)},
        name="Supernotify",
        manufacturer="Supernotify",
        entry_type=dr.DeviceEntryType.SERVICE,
    )


def ha_transport_device_info(entry_id: str, name: str, title: str) -> dr.DeviceInfo:
    """Home Assistant device-registry DeviceInfo for one transport, as a service, holding its
    switch and its deliveries', in its subentry - as the SMTP integration has a service device
    for each mail server"""
    return dr.DeviceInfo(
        identifiers={(DOMAIN, f"{entry_id}_transport_{name}")},
        name=title,
        manufacturer="Supernotify",
        model="Transport",
        entry_type=dr.DeviceEntryType.SERVICE,
    )


def ha_missing_device_id(entry_id: str, key: str) -> tuple[str, str]:
    """Identifies the device shown under a recipient for one that Home Assistant doesn't have, so there's none to link to"""
    return (DOMAIN, f"{entry_id}{_MISSING_DEVICE_MARK}{key}")


def device_key(config: Mapping[str, Any]) -> str:
    """What a device of a recipient is known by - its device id, else for one not found whatever it was configured with"""
    return str(config.get(CONF_DEVICE_ID) or config.get(CONF_MOBILE_APP_ID) or config.get(CONF_DEVICE_TRACKER) or "")


class Devices:
    """The devices Home Assistant has that can be notified, with a cache of its mobile apps"""

    def __init__(self, hass_api: HomeAssistantAPI) -> None:
        self._hass_api: HomeAssistantAPI = hass_api
        self._mobile_apps_by_tracker: dict[str, TrackedDeviceDetails] = {}
        self._mobile_apps_by_app_id: dict[str, TrackedDeviceDetails] = {}
        self._mobile_apps_by_device_id: dict[str, TrackedDeviceDetails] = {}
        self._mobile_apps_by_user_id: dict[str, list[TrackedDeviceDetails]] = {}

    def mobile_app_by_tracker(self, device_tracker: str) -> TrackedDeviceDetails | None:
        """The mobile app with this device_tracker entity, if any"""
        return self._mobile_apps_by_tracker.get(device_tracker)

    def mobile_app_by_id(self, mobile_app_id: str) -> TrackedDeviceDetails | None:
        """The mobile app with this id, e.g. `mobile_app_pixel`, or its notify action, `notify.mobile_app_pixel`"""
        mobile_app_id = (
            mobile_app_id.replace("notify.", "", 1) if mobile_app_id.startswith("notify.") else mobile_app_id
        )
        return self._mobile_apps_by_app_id.get(mobile_app_id)

    def mobile_app_by_device_id(self, device_id: str) -> TrackedDeviceDetails | None:
        """The mobile app of this device, if any"""
        return self._mobile_apps_by_device_id.get(device_id)

    def known_in_use_entity(self, device_id: str) -> str | None:
        """The sensor found for a device that says whether anyone is using it, with nothing configured"""
        mobile_app = self.mobile_app_by_device_id(device_id)
        return mobile_app.in_use_entity if mobile_app else None

    def binary_sensors(self, device_id: str) -> dict[str, str]:
        """The names of a device's own binary sensors, by entity_id, without any that are disabled

        Nor those of the Companion App on an Apple device, since Focus and Kiosk Mode say nothing about whether it's
        in use, and the one that does is found automatically"""
        entity_registry: EntityRegistry | None = self._hass_api.entity_registry()
        if entity_registry is None:
            return {}
        mobile_app = self.mobile_app_by_device_id(device_id)
        apple_app: bool = mobile_app is not None and mobile_app.manufacturer == MANUFACTURER_APPLE
        sensors: dict[str, str] = {}
        for entry in entity_registry.entities.get_entries_for_device_id(device_id):
            if entry.domain == "binary_sensor" and not (apple_app and entry.platform == "mobile_app"):
                state = self._hass_api.get_state(entry.entity_id)
                sensors[entry.entity_id] = state.name if state else entry.entity_id
        return sensors

    def mobile_app_for(self, config: Mapping[str, Any]) -> TrackedDeviceDetails | None:
        """The mobile app that an entry in a recipient's `mobile_devices` is for, if it can be found

        By its device, which stays the same when the phone is renamed, else by the `mobile_app_id` or
        `device_tracker`, for one from YAML, or that has since been paired again as a new device"""
        return (
            self.mobile_app_by_device_id(str(config.get(CONF_DEVICE_ID)))
            or self.mobile_app_by_id(str(config.get(CONF_MOBILE_APP_ID)))
            or self.mobile_app_by_tracker(str(config.get(CONF_DEVICE_TRACKER)))
        )

    def identified(self, config: Mapping[str, Any]) -> dict[str, Any]:
        """An entry in a recipient's `mobile_devices` with the device, and its current `mobile_app_id`, filled in if found"""
        identified: dict[str, Any] = dict(config)
        if (mobile_app := self.mobile_app_for(config)) is not None:
            identified[CONF_DEVICE_ID] = mobile_app.device_id
            identified[CONF_MOBILE_APP_ID] = mobile_app.mobile_app_id
        elif mobile_app_id := config.get(CONF_MOBILE_APP_ID):
            # given as its notify action in some YAML
            identified[CONF_MOBILE_APP_ID] = str(mobile_app_id).removeprefix("notify.")
        return identified

    def mobile_app_by_user_id(self, user_id: str) -> list[TrackedDeviceDetails] | None:
        """The mobile apps registered by this Home Assistant user, if any"""
        return self._mobile_apps_by_user_id.get(user_id)

    def build_mobile_app_cache(self) -> None:
        """All enabled mobile apps"""
        entity_registry: EntityRegistry | None = self._hass_api.entity_registry()
        if not entity_registry:
            _LOGGER.warning("SUPERNOTIFY Unable to discover mobile apps - no entity registry found")
            return

        # rebuilt from scratch, so a device that has gone, or been re-paired under a new name, goes too
        self._mobile_apps_by_tracker.clear()
        self._mobile_apps_by_app_id.clear()
        self._mobile_apps_by_device_id.clear()
        self._mobile_apps_by_user_id.clear()
        found: int = 0
        complete: int = 0
        for mobile_app_info in self.discover_devices(MOBILE_APP_DOMAIN):
            try:
                mobile_app_id: str = f"mobile_app_{slugify(mobile_app_info.device_name)}"
                device_tracker: str | None = None
                notify_action: str | None = None
                if self._hass_api.has_service("notify", mobile_app_id):
                    notify_action = f"notify.{mobile_app_id}"
                else:
                    _LOGGER.debug("SUPERNOTIFY No notify action <%s>, so not a notifiable mobile app", mobile_app_id)

                in_use_entity: str | None = None
                registry_entries = entity_registry.entities.get_entries_for_device_id(mobile_app_info.device_id)
                for reg_entry in registry_entries:
                    if reg_entry.platform == "mobile_app" and reg_entry.domain == "device_tracker":
                        device_tracker = reg_entry.entity_id
                    elif (
                        reg_entry.platform == "mobile_app"
                        and reg_entry.domain == "binary_sensor"
                        and not reg_entry.disabled_by
                        and companion_sensor_id(reg_entry.unique_id) in IN_USE_SENSOR_IDS
                    ):
                        in_use_entity = reg_entry.entity_id

                if device_tracker and notify_action:
                    complete += 1

                mobile_app_info.mobile_app_id = mobile_app_id
                mobile_app_info.device_tracker = device_tracker
                mobile_app_info.action = notify_action
                mobile_app_info.in_use_entity = in_use_entity

                found += 1
                self._mobile_apps_by_app_id[mobile_app_id] = mobile_app_info
                self._mobile_apps_by_device_id[mobile_app_info.device_id] = mobile_app_info
                if device_tracker:
                    self._mobile_apps_by_tracker[device_tracker] = mobile_app_info
                if mobile_app_info.user_id is not None:
                    self._mobile_apps_by_user_id.setdefault(mobile_app_info.user_id, [])
                    self._mobile_apps_by_user_id[mobile_app_info.user_id].append(mobile_app_info)

            except Exception as e:
                _LOGGER.error("SUPERNOTIFY Failure examining device %s: %s", mobile_app_info, e)

        _LOGGER.info("SUPERNOTIFY Found %s enabled mobile app devices, %s complete config", found, complete)

    def discover_devices(
        self,
        discover_domain: str,
        device_model_select: SelectionRule | None = None,
        device_manufacturer_select: SelectionRule | None = None,
        device_os_select: SelectionRule | None = None,
        device_area_select: SelectionRule | None = None,
        device_label_select: SelectionRule | None = None,
    ) -> list[TrackedDeviceDetails]:
        """Enabled devices registered by this integration, e.g. `mobile_app`, that every given
        selection rule matches, by model, manufacturer, OS, area and labels"""
        devices: list[TrackedDeviceDetails] = []
        dev_reg: DeviceRegistry | None = self._hass_api.device_registry()
        if dev_reg is None or not hasattr(dev_reg, "devices"):
            _LOGGER.warning("SUPERNOTIFY Unable to discover devices for %s - no device registry found", discover_domain)
            return []

        all_devs = enabled_devs = found_devs = skipped_devs = 0
        all_ha_devices: Iterable[Any] = self._all_devices(dev_reg)
        for dev in all_ha_devices:
            all_devs += 1

            if self.is_linked_copy(dev):
                _LOGGER.debug("SUPERNOTIFY Excluded own linked device %s", dev.name)
            elif dev.disabled:
                _LOGGER.debug("SUPERNOTIFY Excluded disabled device %s", dev.name)
            else:
                enabled_devs += 1
                for identifier in dev.identifiers:
                    if identifier and len(identifier) > 1 and identifier[0] == discover_domain:
                        _LOGGER.debug("SUPERNOTIFY Discovered %s device %s for id %s", dev.model, dev.name, identifier)
                        found_devs += 1
                        if dev.entry_type == dr.DeviceEntryType.SERVICE:
                            # an integration's own account or hub device, such as alexa_devices' one per
                            # Amazon account, which isn't something its actions can send to
                            _LOGGER.info(
                                "SUPERNOTIFY Skipped %s device %s, a service device not a notification target",
                                discover_domain,
                                dev.id,
                            )
                            skipped_devs += 1
                            continue
                        if device_model_select is not None and not device_model_select.match(dev.model):
                            _LOGGER.debug("SUPERNOTIFY Skipped dev %s, no model %s match", dev.name, dev.model)
                            skipped_devs += 1
                            continue
                        if device_manufacturer_select is not None and not device_manufacturer_select.match(
                            dev.manufacturer
                        ):
                            _LOGGER.debug(
                                "SUPERNOTIFY Skipped dev %s, no manufacturer %s match", dev.name, dev.manufacturer
                            )
                            skipped_devs += 1
                            continue
                        device_config_info = self._hass_api.device_config_info(dev)
                        if device_os_select is not None and not device_os_select.match(
                            device_config_info[ATTR_OS_NAME]
                        ):
                            _LOGGER.debug(
                                "SUPERNOTIFY Skipped dev %s, no OS %s match", dev.name, device_config_info[ATTR_OS_NAME]
                            )
                            skipped_devs += 1
                            continue
                        if device_area_select is not None and not device_area_select.match(dev.area_id):
                            _LOGGER.debug("SUPERNOTIFY Skipped dev %s, no area %s match", dev.name, dev.area_id)
                            skipped_devs += 1
                            continue
                        if device_label_select is not None and not device_label_select.match(dev.labels):
                            _LOGGER.debug("SUPERNOTIFY Skipped dev %s, no label %s match", dev.name, dev.labels)
                            skipped_devs += 1
                            continue
                        devices.append(
                            TrackedDeviceDetails(
                                device_id=dev.id,
                                device_name=dev.name,
                                manufacturer=dev.manufacturer,
                                model=dev.model,
                                area_id=dev.area_id,
                                user_id=device_config_info[ATTR_USER_ID],
                                os_name=device_config_info[ATTR_OS_NAME],
                                os_version=device_config_info[ATTR_OS_VERSION],
                                app_version=device_config_info[ATTR_APP_VERSION],
                                device_labels=list(dev.labels) if dev.labels else [],
                                identifiers=dev.identifiers,
                            )
                        )

                    elif identifier:
                        # HomeKit has triples for identifiers, other domains may behave similarly
                        _LOGGER.debug("SUPERNOTIFY Ignoring device %s id: %s", dev.name, identifier)
                    else:
                        _LOGGER.debug("SUPERNOTIFY Unexpected %s device %s without id", dev.model, dev.name)

        _LOGGER.debug("SUPERNOTIFY %s device discovery, all=%s, enabled=%s", discover_domain, all_devs, enabled_devs)
        _LOGGER.debug(
            "SUPERNOTIFY %s device discovery, skipped=%s, found=%s", discover_domain, skipped_devs, found_devs
        )

        return devices

    @staticmethod
    def _all_devices(dev_reg: DeviceRegistry) -> Iterable[DeviceEntry]:
        all_ha_devices: Iterable[DeviceEntry]
        if isinstance(dev_reg.devices, Mapping):
            # 2026.8 HA and prior
            all_ha_devices = dev_reg.devices.values()
        else:
            all_ha_devices = dev_reg.devices
        return all_ha_devices

    def is_linked_copy(self, device: AnyDeviceEntry) -> bool:
        """True for the device shown under a recipient, which shares the identifiers of the original it's linked to"""
        return self._hass_api.is_own_config_entry(device.config_entry_id) and not any(
            i[0] == DOMAIN for i in device.identifiers
        )

    def original(self, device_id: str) -> str:
        """The device that can be notified, where this is the one shown for it under a recipient"""
        dev_reg = self._hass_api.device_registry()
        device = self._hass_api.find_device(device_id)
        if dev_reg is None or device is None or not self.is_linked_copy(device):
            return device_id
        for other in self._all_devices(dev_reg):
            if not self.is_linked_copy(other) and (
                other.identifiers & device.identifiers or other.connections & device.connections
            ):
                return other.id
        return device_id

    def domain_for_device(self, device_id: str, domains: list[str]) -> str | None:
        """The first of these domains that the device is registered by, if any"""
        device_registry: DeviceRegistry | None = self._hass_api.device_registry()
        if device_registry:
            device: DeviceEntry | None = self._hass_api.find_device(device_id)
            if device:
                matching_domains = [d for d, _id in device.identifiers if d in domains]
                if matching_domains:
                    # TODO: limited to first domain found, unlikely to be more
                    return matching_domains[0]
            _LOGGER.warning(
                "SUPERNOTIFY A target that looks like a device_id can't be matched to supported integration: %s",
                device_id,
            )
        return None

    def device_unavailable(self, device_id: str) -> bool:
        """True if the device has entities with a state and every one is `unavailable`, which is how an
        integration shows a device it can't reach at the moment, such as an Echo that is switched off"""
        entity_registry: EntityRegistry | None = self._hass_api.entity_registry()
        if entity_registry is None:
            return False
        states = [
            self._hass_api.get_state(e.entity_id) for e in entity_registry.entities.get_entries_for_device_id(device_id)
        ]
        known: list[str] = [s.state for s in states if s is not None]
        return bool(known) and all(state == STATE_UNAVAILABLE for state in known)

    def is_own_device(self, device_id: str) -> bool:
        """True if `device_id` is this integration's own 'SuperNotify' device (see `ha_device_info`), or a transport's"""
        device = self._hass_api.find_device(device_id)
        return device is not None and any(
            i[0] == DOMAIN and _MISSING_DEVICE_MARK not in i[1] for i in device.identifiers
        )


def discover_delivery_targets(
    hass_api: HomeAssistantAPI, delivery_name: str, options: dict[str, Any], target: Target | None
) -> Target | None:
    """A delivery's target, extended with the devices its device discovery options find"""
    if options.get(OPTION_DEVICE_DISCOVERY):
        for domain in options.get(OPTION_DEVICE_DOMAIN, []):
            discovered: int = 0
            added: int = 0
            for d in hass_api.devices.discover_devices(
                domain,
                device_model_select=SelectionRule(options.get(OPTION_DEVICE_MODEL_SELECT)),
                device_manufacturer_select=SelectionRule(options.get(OPTION_DEVICE_MANUFACTURER_SELECT)),
                device_os_select=SelectionRule(options.get(OPTION_DEVICE_OS_SELECT)),
                device_area_select=SelectionRule(options.get(OPTION_DEVICE_AREA_SELECT)),
                device_label_select=SelectionRule(options.get(OPTION_DEVICE_LABEL_SELECT)),
            ):
                discovered += 1
                if target is None:
                    target = Target()
                if domain == MOBILE_APP_DOMAIN:
                    mobile_app: TrackedDeviceDetails | None = hass_api.devices.mobile_app_by_device_id(d.device_id)
                    if mobile_app and mobile_app.action:
                        mobile_app_id = mobile_app.mobile_app_id
                        if mobile_app_id and mobile_app_id not in target.mobile_app_ids:
                            _LOGGER.debug(
                                f"SUPERNOTIFY Found mobile {d.model} device {d.device_name} for {domain}, id {d.device_id}"
                            )
                            target.extend(ATTR_MOBILE_APP_ID, mobile_app_id)
                            added += 1
                    else:
                        _LOGGER.debug(
                            f"SUPERNOTIFY Skipped mobile without notify entity {d.device_name}, id {d.device_id}"
                        )
                elif d.device_id not in target.device_ids:
                    _LOGGER.debug(
                        "SUPERNOTIFY Found %s device %s for %s, id %s", d.model, d.device_name, domain, d.device_id
                    )
                    target.extend(ATTR_DEVICE_ID, d.device_id)
                    added += 1

            _LOGGER.info(
                f"SUPERNOTIFY {delivery_name} Device discovery for {domain} found {discovered} devices, added {added}"
            )
    return target
