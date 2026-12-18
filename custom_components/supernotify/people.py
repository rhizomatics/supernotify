from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

import homeassistant.util.dt as dt_util
from homeassistant.components.notify import (
    NotifyEntity,
    NotifyEntityFeature,
)
from homeassistant.components.person.const import DOMAIN as PERSON_DOMAIN
from homeassistant.const import (
    ATTR_DEVICE_ID,
    ATTR_ENTITY_ID,
    ATTR_FRIENDLY_NAME,
    CONF_ALIAS,
    CONF_DEVICE_ID,
    CONF_EMAIL,
    CONF_ENABLED,
    CONF_TARGET,
    STATE_HOME,
    STATE_NOT_HOME,
    STATE_OFF,
)
from homeassistant.core import callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.redact import partial_redact
from homeassistant.util import slugify

from .common import ensure_list
from .const import (
    ATTR_ALIAS,
    ATTR_EMAIL,
    ATTR_ENABLED,
    ATTR_MOBILE_APP_ID,
    ATTR_PERSON_ID,
    ATTR_PHONE,
    ATTR_USER_ID,
    CONF_DATA,
    CONF_DELIVERY,
    CONF_IN_USE_ENTITY,
    CONF_MOBILE_APP_ID,
    CONF_MOBILE_DEVICES,
    CONF_MOBILE_DISCOVERY,
    CONF_PERSON,
    CONF_PHONE_NUMBER,
    CONF_SECONDARY_RECIPIENTS,
    CONF_SEND_WHEN_IDLE,
    CONF_USER_ID,
    CONF_VOICE_MATCH_SPEAKER,
    OCCUPANCY_ALL,
    OCCUPANCY_ALL_IN,
    OCCUPANCY_ALL_OUT,
    OCCUPANCY_ANY_IN,
    OCCUPANCY_ANY_OUT,
    OCCUPANCY_NONE,
    OCCUPANCY_ONLY_IN,
    OCCUPANCY_ONLY_OUT,
    SUBENTRY_TYPE_RECIPIENT,
)
from .device import device_key
from .model import DeliveryCustomization, NotifyEntityPlatform, Target

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Mapping

    from homeassistant.config_entries import ConfigSubentry
    from homeassistant.core import Context, State

    from .binary_sensor import SupernotifyRecipientBinarySensor
    from .device import TrackedDeviceDetails
    from .hass_api import HomeAssistantAPI


_LOGGER = logging.getLogger(__name__)


def _idle_sensor(device: dict[str, Any], hass_api: HomeAssistantAPI) -> str | None:
    """The sensor saying nobody is using this device, unless it's to be notified all the same"""
    in_use_entity = device.get(CONF_IN_USE_ENTITY)
    if device.get(CONF_SEND_WHEN_IDLE) or not isinstance(in_use_entity, str):
        return None
    state = hass_api.get_state(in_use_entity)
    return in_use_entity if state is not None and state.state == STATE_OFF else None


class RecipientNotifyEntity(NotifyEntity):
    """Expose a single recipient as its own `notify.recipient_<name>` entity.

    Sent as an ordinary `target` on the main supernotify action, just like any other entity -
    Notification recognizes it as one of supernotify's own published recipient notify entities
    and resolves it to this recipient, still going through the full default-recipient delivery pipeline
    (occupancy, scenarios, personal delivery overrides, dedupe, snooze) rather than a literal,
    unscoped target override. Per HA's notify entity service schema, only message/title are
    ever passed in here - no data/target.
    """

    _attr_has_entity_name = True
    _attr_translation_key = "recipient"

    def __init__(
        self,
        unique_id: str,
        recipient: Recipient,
        engine: NotifyEntityPlatform,
    ) -> None:
        """Initialize the recipient notify entity."""
        self._attr_unique_id = unique_id
        self._attr_name = recipient.alias or recipient.name
        self._attr_supported_features = NotifyEntityFeature.TITLE
        self._recipient = recipient
        self._engine = engine
        self.entity_id = f"notify.recipient_{recipient.name}"
        # Fallback attribute for HA < 2026.3 (python_full_version < '3.14.2' in pyproject.toml
        # pins homeassistant==2026.2.3) - NotifyEntity there has no _async_record_notification()
        # and no other supported way to set its native `state` from outside a direct
        # notify.recipient_<name> service call (the logic lives in the @final, HA-framework-only
        # _async_send_message()). Left unused - and extra_state_attributes returns None - once
        # running against a HA version that has _async_record_notification(); see
        # record_notification() below for the runtime hasattr() check that picks a path. Support
        # for the pre-2026.3 lane is time-limited: see the "python_313_deprecated" repair issue,
        # dropped when HA 2026.10 ships - this whole fallback (and the property below) can go
        # once that lane is gone.
        self._last_notified: str | None = None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Only populated on the pre-2026.3 fallback path - see record_notification()."""
        if hasattr(self, "_async_record_notification"):
            return None
        return {"last_notified": self._last_notified}

    def record_notification(self, context: Context | None = None) -> None:
        """Record that this recipient was notified via supernotify.notify's main pipeline
        (any target - person_id, email, mobile device...), not just via a direct call to
        this notify.recipient_<name> entity. Called from Notification.record_result().

        Delegates to NotifyEntity._async_record_notification() when available - the same
        HA-native method html5/mobile_app call on a direct notify.recipient_<name> service
        call - so `state` reflects the most recent delivery via either path. On HA versions
        before 2026.3 that method doesn't exist (see the docstring on self._last_notified in
        __init__), so this falls back to the pre-refactor design: a separate extra_state_attributes
        attribute, restored manually in async_added_to_hass() below. Either way, a message routed
        through supernotify.notify's main pipeline (the common case) never invokes this entity's
        own async_send_message() - see convert_notify_entities() in notification.py, which
        short-circuits that target straight to a person_id to avoid calling back into this same
        entity in a loop - so without this explicit call, delivery via that pipeline would never
        be reflected here at all.

        `context` is the calling HA service context, if any, so the state change is attributed to
        the action call (or automation, or user) that caused it, in the logbook and history, just
        as it would be for a direct notify.recipient_<name> service call."""
        if context is not None:
            self.async_set_context(context)
        if hasattr(self, "_async_record_notification"):
            self._async_record_notification()
        else:
            self._last_notified = dt_util.utcnow().isoformat()
            self.async_write_ha_state()

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._recipient.notify_entity_id = self.entity_id
        self._recipient.notify_entity = self
        # Restoring `state` after a restart is handled for us by
        # NotifyEntity.async_internal_added_to_hass() when _async_record_notification() is
        # available. On the pre-2026.3 fallback path there's no such restore, so do it manually
        # here, same as before the refactor.
        if not hasattr(self, "_async_record_notification"):
            last_state = await self.async_get_last_state()
            if last_state is not None:
                self._last_notified = last_state.attributes.get("last_notified")

    async def async_will_remove_from_hass(self) -> None:
        self._recipient.notify_entity_id = None
        self._recipient.notify_entity = None
        await super().async_will_remove_from_hass()

    async def async_send_message(self, message: str, title: str | None = None) -> None:
        """Send a message to this recipient."""
        await self._engine.async_send_message(
            message, title=title, target=self.entity_id, context=self._context, via_notify=self.entity_id
        )


def recipient_key(config: dict[str, Any]) -> str | None:
    """What identifies a recipient's configuration - its person, else its user, else for
    someone who isn't a Home Assistant user, the synthetic `user.` id its alias gives it"""
    if person := config.get(CONF_PERSON):
        return str(person)
    if user_id := config.get(CONF_USER_ID):
        return str(user_id)
    if alias := config.get(CONF_ALIAS):
        return f"user.{slugify(alias)}"
    return None


class Recipient:
    """Recipient to distinguish from the native HA Person.

    The "future native entity use" this class was once staged for (BinarySensorDeviceClass,
    EntityCategory, etc.) has arrived as SupernotifyRecipientBinarySensor in binary_sensor.py -
    a wrapper Entity holding a reference to a Recipient, the same composition already used for
    RecipientNotifyEntity above, rather than this plain domain object inheriting from Entity.
    """

    def __init__(self, config: dict[str, Any] | None, default_mobile_discovery: bool = True) -> None:
        config = config or {}
        self.alias: str | None = config.get(CONF_ALIAS)
        self.email: str | None = config.get(CONF_EMAIL)
        self.phone_number: str | None = config.get(CONF_PHONE_NUMBER)
        self.user_id: str | None = config.get(CONF_USER_ID)
        self.voice_match_speaker: str = config.get(CONF_VOICE_MATCH_SPEAKER, "").strip()
        # A recipient normally is a native HA Person, but CONF_PERSON is optional - a household
        # that only sets up Users (no Person records) still has a working, addressable recipient
        # via CONF_USER_ID alone. entity_id is then a synthetic, never-registered id (`user.<name>`
        # rather than `person.<name>` - both kinds of config are still "recipients", so that word
        # alone wouldn't distinguish them), used purely as this recipient's internal key (person_id
        # target category, notify/binary_sensor/switch entity naming, snooze/delivery-override
        # lookups) - see also the "impossible for a real HA entity to exist" cases these lookups
        # already handle gracefully, e.g. PeopleRegistry person_attributes()/
        # _fetch_person_entity_state() returning None for an unknown entity_id.
        self.entity_id: str = config.get(CONF_PERSON) or ""
        # what identifies its configuration, and so its subentry, see recipient_key()
        self.key: str | None = recipient_key(config)
        # Without a Person there's no presence, so the recipient is left out of occupancy
        self.has_person: bool = bool(self.entity_id)
        if self.entity_id:
            self.name: str = self.entity_id.replace("person.", "")
        else:
            self.name = slugify(self.alias or self.user_id or "")
            self.entity_id = f"user.{self.name}"
        self.notify_entity_id: str | None = None
        # Set/cleared by RecipientNotifyEntity.async_added_to_hass()/async_will_remove_from_hass()
        # - the live entity object itself, so record_notification() can be called directly from
        # Notification.record_result() without a registry lookup by entity_id.
        self.notify_entity: RecipientNotifyEntity | None = None

        self._target: Target = Target(config.get(CONF_TARGET, {}), target_data=config.get(CONF_DATA))
        self.delivery_overrides: dict[str, DeliveryCustomization] = {
            k: DeliveryCustomization(config=v, target_specific=True) for k, v in config.get(CONF_DELIVERY, {}).items()
        }
        self.enabled: bool = config.get(CONF_ENABLED, True)
        # as configured, which enabled can be overridden from at runtime by the recipient switch
        self.config_enabled: bool = self.enabled
        self.mobile_discovery: bool = config.get(CONF_MOBILE_DISCOVERY, default_mobile_discovery)
        # as configured, to start again from each time the discovered devices are refreshed
        self._configured_mobile_devices: list[dict[str, Any]] = list(config.get(CONF_MOBILE_DEVICES, []))
        # by mobile_app_id, with those configured only known for sure once resolved
        self.mobile_devices: dict[str, dict[str, str | list[str] | None]] = {
            c[CONF_MOBILE_APP_ID]: c for c in self._configured_mobile_devices if c.get(CONF_MOBILE_APP_ID)
        }
        self._configured_mobile_app_ids: set[str] = set(self.mobile_devices)
        self.disabled_mobile_app_ids: list[str] = [
            k for k, v in self.mobile_devices.items() if not v.get(CONF_ENABLED, True)
        ]
        self._mobile_app_issues: set[str] = set()
        # the recipient's own devices, by device_key(), mobile apps or not, without any shared with them as
        # a secondary recipient, which are only in mobile_devices
        self.devices: dict[str, dict[str, Any]] = {}
        # those of them that were discovered, so would be again if removed
        self.discovered_device_ids: set[str] = set()
        # and those discovered that can't be notified, for now at least, so aren't in devices
        self.unreachable_device_ids: set[str] = set()
        self._configured_by_key: dict[str, dict[str, Any]] = {}
        # target devices that aren't mobile apps, and weren't in the recipient's own target already
        self._target_device_ids: list[str] = []
        # and those notified only by a delivery chosen for them, by its name, while they're switched on
        self._delivery_device_ids: dict[str, list[str]] = {}
        # and the configuration of those, the recipient's own and shared, by device id
        self._delivery_devices: dict[str, dict[str, Any]] = {}
        _LOGGER.debug("SUPERNOTIFY Recipient config %s -> %s", config, self.as_dict(redact=True))

    def initialize(self, people_registry: PeopleRegistry) -> None:

        self._target.extend(ATTR_PERSON_ID, [self.entity_id])
        if self.email:
            self._target.extend(ATTR_EMAIL, self.email)
        if self.phone_number:
            self._target.extend(ATTR_PHONE, self.phone_number)
        self.resolve_mobile_devices(people_registry)
        if not self.user_id or not self.alias:
            attrs: dict[str, Any] | None = people_registry.person_attributes(self.entity_id)
            if attrs:
                if attrs.get(ATTR_USER_ID) and isinstance(attrs.get(ATTR_USER_ID), str):
                    self.user_id = attrs.get(ATTR_USER_ID)
                if attrs.get(ATTR_ALIAS) and isinstance(attrs.get(ATTR_ALIAS), str):
                    self.alias = attrs.get(ATTR_ALIAS)
                if not self.alias and attrs.get(ATTR_FRIENDLY_NAME) and isinstance(attrs.get(ATTR_FRIENDLY_NAME), str):
                    self.alias = attrs.get(ATTR_FRIENDLY_NAME)
                _LOGGER.debug("SUPERNOTIFY Person attrs found for %s: %s,%s", self.entity_id, self.alias, self.user_id)
            else:
                _LOGGER.debug("SUPERNOTIFY No person attrs found for %s", self.entity_id)
        _LOGGER.debug("SUPERNOTIFY Recipient %s target: %s", self.entity_id, self._target.as_dict(redact=True))

    def on_notification(self, context: Context | None = None) -> None:
        # Record that a notification has occurred for this person
        if self.notify_entity is not None:
            self.notify_entity.record_notification(context)

    def resolve_mobile_devices(self, people_registry: PeopleRegistry) -> None:
        """The configured mobile devices plus those discovered now - again whenever one is re-paired or renamed"""
        previous: list[str] = list(self.mobile_devices)
        self.mobile_devices = {}
        self.devices = {}
        self.discovered_device_ids = set()
        self.unreachable_device_ids = set()
        self._configured_by_key = {}
        for configured in self._configured_mobile_devices:
            device: dict[str, Any] = people_registry.hass_api.devices.identified(configured)
            if not device.get(CONF_IN_USE_ENTITY) and (
                known := people_registry.hass_api.devices.known_in_use_entity(device_key(device))
            ):
                # also for a phone that isn't discovered for this recipient, such as one logged in as someone else
                device[CONF_IN_USE_ENTITY] = known
            self.devices[device_key(device)] = device
            self._configured_by_key[device_key(device)] = configured
            if mobile_app_id := device.get(CONF_MOBILE_APP_ID):
                self.mobile_devices[mobile_app_id] = device
            elif not device.get(CONF_DEVICE_ID):
                _LOGGER.warning("SUPERNOTIFY No mobile app found for %s mobile device %s", self.entity_id, configured)
        self._configured_mobile_app_ids = set(self.mobile_devices)
        # someone who isn't a Home Assistant user has no mobile app devices to discover
        if self.mobile_discovery and (self.user_id or self.has_person):
            # a known user_id (explicitly configured, or already backfilled below from a prior
            # initialize()) resolves devices directly, without needing a Person entity at all
            discovered_devices: list[TrackedDeviceDetails] = (
                people_registry.mobile_devices_for_user(self.user_id)
                if self.user_id
                else people_registry.mobile_devices_for_person(self.entity_id)
            )
            if discovered_devices:
                new_ids = []
                for d in discovered_devices:
                    if people_registry.configured_for_another(self, d.device_id):
                        _LOGGER.debug("SUPERNOTIFY %s mobile device %s is someone else's", self.entity_id, d.device_id)
                        continue
                    if d.mobile_app_id in self.mobile_devices:
                        # merge with manual registrations, with priority to manually overridden values
                        merged = d.as_dict()
                        merged.update(self.mobile_devices[d.mobile_app_id])
                        self.mobile_devices[d.mobile_app_id] = self.devices[d.device_id] = merged
                        self.discovered_device_ids.add(d.device_id)
                        new_ids.append(d.mobile_app_id)
                        _LOGGER.debug(
                            "SUPERNOTIFY Updating %s mobile device %s from registry", self.entity_id, d.mobile_app_id
                        )
                    elif d.mobile_app_id is not None and d.action:
                        # a mobile app with no notify action can't be notified, and may never be,
                        # like an Apple Watch, which registers with Home Assistant without a push token
                        self.mobile_devices[d.mobile_app_id] = self.devices[d.device_id] = d.as_dict()
                        self.discovered_device_ids.add(d.device_id)
                        new_ids.append(d.mobile_app_id)
                    else:
                        self.unreachable_device_ids.add(d.device_id)
                _LOGGER.info(
                    "SUPERNOTIFY Auto configured %s for mobile devices %s",
                    self.entity_id,
                    ",".join(new_ids),
                )
            else:
                _LOGGER.info("SUPERNOTIFY Unable to find mobile devices for %s", self.entity_id)
        self._target.remove(ATTR_MOBILE_APP_ID, previous)
        if self.mobile_devices:
            self._target.extend(ATTR_MOBILE_APP_ID, list(self.enabled_mobile_devices.keys()))
        self._target.remove(ATTR_DEVICE_ID, self._target_device_ids)
        self._target_device_ids = []
        self._delivery_device_ids = {}
        self._delivery_devices = {}
        for device in self.devices.values():
            self._target_other_device(device)
        self.check_mobile_actions(people_registry.hass_api)

    def _target_other_device(self, device: dict[str, Any]) -> None:
        """Target a device that isn't a mobile app by its device id, for the delivery chosen for it, or else
        for any whose transport takes one"""
        device_id = device.get(CONF_DEVICE_ID)
        if not device_id or device.get(CONF_MOBILE_APP_ID) or not device.get(CONF_ENABLED, True):
            return
        if delivery_name := device.get(CONF_DELIVERY):
            self._delivery_device_ids.setdefault(delivery_name, []).append(device_id)
            self._delivery_devices[device_id] = device
        elif device_id not in self._target.device_ids:
            self._target.extend(ATTR_DEVICE_ID, device_id)
            self._target_device_ids.append(device_id)

    def share_device(self, device: dict[str, Any]) -> None:
        """Be reached on someone else's device too, as its secondary recipient, for as long as it's switched on"""
        mobile_app_id = device.get(CONF_MOBILE_APP_ID)
        if not mobile_app_id:
            self._target_other_device(device)
        elif mobile_app_id not in self.mobile_devices:
            self.mobile_devices[mobile_app_id] = device
            if device.get(CONF_ENABLED, True):
                self._target.extend(ATTR_MOBILE_APP_ID, mobile_app_id)

    def configure_device(self, key: str, **settings: Any) -> list[dict[str, Any]]:
        """Change settings of one of the recipient's devices, giving the configuration of all of them to be stored.
        A setting of None is removed. A device only discovered until now is configured from then on"""
        configured = self._configured_by_key.get(key)
        if configured is None:
            device = self.devices[key]
            configured = {k: device[k] for k in (CONF_DEVICE_ID, CONF_MOBILE_APP_ID) if device.get(k)}
            self._configured_mobile_devices.append(configured)
            self._configured_by_key[key] = configured
        for setting, value in settings.items():
            if value is None:
                configured.pop(setting, None)
            else:
                configured[setting] = value
        return [dict(d) for d in self._configured_mobile_devices]

    def release_device(self, key: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """Remove the configuration of one of the recipient's devices, giving it, and what's left of the others'"""
        released = self._configured_by_key.pop(key, {})
        self._configured_mobile_devices = [d for d in self._configured_mobile_devices if d is not released]
        return released, [dict(d) for d in self._configured_mobile_devices]

    def configures(self, device_id: str, people_registry: PeopleRegistry) -> bool:
        """Whether this device has been configured for the recipient, rather than only discovered"""
        devices = people_registry.hass_api.devices
        return any(devices.identified(c).get(CONF_DEVICE_ID) == device_id for c in self._configured_mobile_devices)

    def check_mobile_actions(self, hass_api: HomeAssistantAPI) -> None:
        """Raise a repair for a configured, enabled mobile device with no notify action, and clear it once that's resolved

        Only for the ones listed under `mobile_devices` - a discovered one has nothing for the user to repair
        """
        missing: set[str] = set()
        for mobile_app_id in self.enabled_mobile_devices:
            if mobile_app_id not in self._configured_mobile_app_ids:
                continue
            action: str = mobile_app_id.removeprefix("notify.")
            if not hass_api.mobile_app_action_exists(action):
                issue_id: str = f"recipient_{self.name}_mobile_app_{action}_not_found"
                missing.add(issue_id)
                if issue_id not in self._mobile_app_issues:
                    _LOGGER.warning(
                        "SUPERNOTIFY No notify action found for %s mobile device %s", self.entity_id, action
                    )
                hass_api.raise_issue(
                    issue_id,
                    issue_key="recipient_mobile_app_not_found",
                    issue_map={"recipient": self.entity_id, "mobile_app": action},
                    learn_more_url="https://supernotify.rhizomatics.org.uk/configuration/people/",
                )
        for issue_id in self._mobile_app_issues - missing:
            hass_api.delete_issue(issue_id)
        self._mobile_app_issues = missing

    @property
    def enabled_mobile_devices(self) -> dict[str, dict[str, str | list[str] | None]]:
        return {k: v for k, v in self.mobile_devices.items() if v.get(CONF_ENABLED, True)}

    def idle_mobile_app_ids(self, mobile_app_ids: list[str], hass_api: HomeAssistantAPI) -> dict[str, str]:
        """Which of these mobile devices nobody is using, each with the sensor that says so

        Only a device whose in-use sensor is plainly `off` counts: no sensor, or one that's
        `unknown` or `unavailable`, and the device is notified as before. A device set to
        `send_when_idle` is never idle. If every one of them is idle, none is left out, so the
        notification still reaches the person somewhere.
        """
        idle: dict[str, str] = {}
        for mobile_app_id in mobile_app_ids:
            device = self.mobile_devices.get(mobile_app_id.removeprefix("notify."))
            if device and (in_use_entity := _idle_sensor(device, hass_api)):
                idle[mobile_app_id] = in_use_entity
        if idle and len(idle) == len(mobile_app_ids):
            _LOGGER.debug("SUPERNOTIFY All of %s mobile devices idle, so notifying them all", self.entity_id)
            return {}
        return idle

    def idle_device_ids(self, device_ids: list[str], hass_api: HomeAssistantAPI) -> dict[str, str]:
        """Which of these devices, each notified by the delivery chosen for it, nobody is using, with the sensor that says so"""
        return {
            device_id: in_use_entity
            for device_id in device_ids
            if (device := self._delivery_devices.get(device_id)) and (in_use_entity := _idle_sensor(device, hass_api))
        }

    def enabling_delivery_names(self) -> list[str]:
        """Explicitly overriding enabled state"""
        return [
            delname
            for delname, delconf in self.delivery_overrides.items()
            if delconf.enabled is not None and delconf.enabled is True
        ]

    def disabling_delivery_names(self) -> list[str]:
        """Explicitly overriding enabled state"""
        return [
            delname
            for delname, delconf in self.delivery_overrides.items()
            if delconf.enabled is not None and delconf.enabled is False
        ]

    def device_delivery_names(self) -> list[str]:
        """The deliveries chosen for the recipient's devices, unless switched off for the recipient"""
        disabled = self.disabling_delivery_names()
        return [d for d in self._delivery_device_ids if d not in disabled]

    def target(self, delivery_name: str, devices_only: bool = False) -> Target:
        """How to reach the recipient by this delivery, or only the devices it was chosen for"""
        recipient_target: Target = Target() if devices_only else self._target
        if device_ids := self._delivery_device_ids.get(delivery_name):
            recipient_target += Target({ATTR_DEVICE_ID: device_ids})
        personal_delivery: DeliveryCustomization | None = self.delivery_overrides.get(delivery_name)
        if personal_delivery and personal_delivery.enabled is not False:
            if personal_delivery.target and personal_delivery.target.has_targets():
                recipient_target += personal_delivery.target
            if personal_delivery.data:
                recipient_target += Target([], target_data=personal_delivery.data, target_specific_data=True)
        return recipient_target

    def _all_devices(self) -> list[dict[str, Any]]:
        """The mobile devices, including any shared with the recipient, and their other devices"""
        return [
            *self.mobile_devices.values(),
            *(d for d in self.devices.values() if not d.get(CONF_MOBILE_APP_ID) and d.get(CONF_DEVICE_ID)),
        ]

    def as_dict(self, occupancy_only: bool = False, redact: bool = False, **_kwargs: Any) -> dict[str, Any]:
        result = {CONF_PERSON: self.entity_id, CONF_ENABLED: self.enabled}
        if not occupancy_only:
            result.update({
                CONF_ALIAS: self.alias,
                CONF_EMAIL: self.email,
                CONF_PHONE_NUMBER: self.phone_number,
                ATTR_USER_ID: self.user_id,
                CONF_MOBILE_DISCOVERY: self.mobile_discovery,
                CONF_MOBILE_DEVICES: self._all_devices(),
                CONF_TARGET: self._target.as_dict() if self._target else None,
                CONF_DELIVERY: {d: c.as_dict() for d, c in self.delivery_overrides.items()}
                if self.delivery_overrides
                else None,
            })
        if redact:
            for k in (CONF_EMAIL, CONF_PHONE_NUMBER):
                if k in result:
                    result[k] = partial_redact(result[k], unmasked_prefix=2, unmasked_suffix=1)
        return result

    def attributes(self) -> dict[str, Any]:
        """For exposure as entity state"""
        attrs: dict[str, Any] = {
            ATTR_ENTITY_ID: self.entity_id,
            ATTR_ENABLED: self.enabled,
            CONF_EMAIL: self.email,
            CONF_PHONE_NUMBER: self.phone_number,
            ATTR_USER_ID: self.user_id,
            CONF_MOBILE_DEVICES: self._all_devices(),
            CONF_MOBILE_DISCOVERY: self.mobile_discovery,
            CONF_TARGET: self._target,
            CONF_DELIVERY: self.delivery_overrides,
        }
        if self.alias:
            attrs[ATTR_FRIENDLY_NAME] = self.alias
        return attrs


class PeopleRegistry:
    def __init__(
        self,
        recipients: list[dict[str, Any]],
        hass_api: HomeAssistantAPI,
        discover: bool = False,
        mobile_discovery: bool = True,
    ) -> None:
        self.hass_api = hass_api
        self.people: dict[str, Recipient] = {}
        self._recipients: list[dict[str, Any]] = ensure_list(recipients)
        self.mobile_discovery = mobile_discovery
        self.discover = discover
        # the configuration of each recipient discovered, by recipient_key(), before any configured
        # recipient is merged over it
        self.discovered: dict[str, dict[str, Any]] = {}
        # Populated by binary_sensor.py's async_setup_entry once the platform is loaded - see
        # register_entity/unregister_entity. Empty (and harmless to look up against) before
        # then, and in tests that build PeopleRegistry directly without a config entry.
        self._entities: dict[str, SupernotifyRecipientBinarySensor] = {}
        # added to by switch.py and select.py once loaded, to keep the devices shown under each recipient up to date
        self.on_devices_changed: list[Callable[[], None]] = []

    async def initialize(self) -> None:
        recipients: dict[str, dict[str, Any]] = {}
        if self.discover:
            entity_ids = self.find_people()
            person_user_ids: set[str] = set()
            if entity_ids:
                recipients = {entity_id: {CONF_PERSON: entity_id} for entity_id in entity_ids}
                for entity_id in entity_ids:
                    attrs = self.person_attributes(entity_id)
                    if attrs and isinstance(attrs.get(ATTR_USER_ID), str):
                        person_user_ids.add(attrs[ATTR_USER_ID])
                _LOGGER.info("SUPERNOTIFY Auto-discovered people: %s", entity_ids)

            # Users are the essential HA concept - mobile_app itself only requires one, a Person
            # is a separate, optional layer (see CONF_USER_ID in const.py) - so a real user with
            # no matching Person here is still discoverable, just without Person's presence
            # tracking/UI. A user already represented by a Person above is not duplicated.
            real_user_ids = await self.hass_api.async_real_user_ids()
            user_only_ids = {uid: name for uid, name in real_user_ids.items() if uid not in person_user_ids}
            if user_only_ids:
                recipients.update({uid: {CONF_USER_ID: uid, CONF_ALIAS: name} for uid, name in user_only_ids.items()})
                _LOGGER.info("SUPERNOTIFY Auto-discovered user-only accounts: %s", list(user_only_ids.values()))
            self.discovered = {k: dict(v) for k, v in recipients.items()}

        for r in self._recipients:
            # merge/dedupe key only - the recipient's real identity (entity_id) is derived by
            # Recipient itself, below, from whichever of these was given
            key = recipient_key(r)
            if not key:
                _LOGGER.warning("SUPERNOTIFY Skipping invalid recipient with no 'person', 'user_id' or 'alias':%s", r)
                continue
            if key in recipients:
                _LOGGER.debug("SUPERNOTIFY Overriding %s entity defaults from recipient config", key)
                recipients[key].update(r)
            else:
                recipients[key] = r

        for r in recipients.values():
            recipient: Recipient = Recipient(r, default_mobile_discovery=self.mobile_discovery)
            self.people[recipient.entity_id] = recipient
        # once all are known, since a device configured for one isn't discovered for another
        for recipient in self.people.values():
            recipient.initialize(self)
        self._share_devices()

    def configured_for_another(self, recipient: Recipient, device_id: str) -> bool:
        """Whether a device discovered for this recipient has been given to another, such as a tablet that uses
        a parent's Home Assistant login"""
        return any(other is not recipient and other.configures(device_id, self) for other in self.people.values())

    def recipient_for_key(self, key: str) -> Recipient | None:
        """The recipient with this recipient_key(), or who had it as a user before being given a Person"""
        return next((r for r in self.people.values() if key in (r.key, r.user_id)), None)

    def owner_of_device(self, device_id: str) -> Recipient | None:
        """The recipient whose device this is"""
        return next((r for r in self.people.values() if device_id in r.devices), None)

    def devices_notified_by(self, delivery_name: str) -> set[str]:
        """The devices this delivery was chosen for"""
        return {
            device[CONF_DEVICE_ID]
            for recipient in self.people.values()
            for device in recipient.devices.values()
            if device.get(CONF_DELIVERY) == delivery_name and device.get(CONF_DEVICE_ID)
        }

    def check_device_deliveries(self, delivery_names: Collection[str]) -> None:
        """Raise a repair for each recipient with a device whose delivery has gone, and clear it once resolved"""
        for recipient in self.people.values():
            issue_id = f"recipient_{recipient.name}_device_delivery_not_found"
            missing = sorted({
                d[CONF_DELIVERY]
                for d in recipient.devices.values()
                if d.get(CONF_DELIVERY) and d[CONF_DELIVERY] not in delivery_names
            })
            if not missing:
                self.hass_api.delete_issue(issue_id)
                continue
            _LOGGER.warning("SUPERNOTIFY No delivery %s, chosen for a device of %s", missing, recipient.entity_id)
            self.hass_api.raise_issue(
                issue_id,
                issue_key="recipient_device_delivery_not_found",
                issue_map={"recipient": recipient.alias or recipient.name, "delivery": ", ".join(missing)},
                learn_more_url="https://supernotify.rhizomatics.org.uk/configuration/people/",
            )

    def _share_devices(self) -> None:
        """Give each device's secondary recipients the use of it"""
        for owner in self.people.values():
            for device in owner.devices.values():
                for key in device.get(CONF_SECONDARY_RECIPIENTS) or []:
                    secondary = self.recipient_for_key(key)
                    if secondary is None:
                        _LOGGER.debug("SUPERNOTIFY No recipient %s to share a device of %s", key, owner.entity_id)
                    elif secondary is not owner:
                        secondary.share_device(device)

    def refresh_mobile_devices(self) -> None:
        """Rediscover every recipient's mobile devices, after one was added, removed, re-paired or renamed"""
        self.hass_api.devices.build_mobile_app_cache()
        self.resolve_mobile_devices()
        self.async_update_device_entities()

    @callback
    def async_update_device_entities(self) -> None:
        """Bring the entities shown for each recipient's devices up to date"""
        for on_devices_changed in self.on_devices_changed:
            on_devices_changed()

    def resolve_mobile_devices(self) -> None:
        """Work out every recipient's devices again, after any of their settings changed"""
        for recipient in self.people.values():
            recipient.resolve_mobile_devices(self)
        self._share_devices()
        for recipient in self.people.values():
            self.async_refresh_entity(recipient.name)

    def register_entity(self, name: str, entity: SupernotifyRecipientBinarySensor) -> None:
        """Called by SupernotifyRecipientBinarySensor.async_added_to_hass()."""
        self._entities[name] = entity

    def unregister_entity(self, name: str) -> None:
        """Called by SupernotifyRecipientBinarySensor.async_will_remove_from_hass()."""
        self._entities.pop(name, None)

    def recipient_entities(self) -> list[SupernotifyRecipientBinarySensor]:
        """Every registered recipient binary_sensor - used by supernotify.refresh_entities."""
        return list(self._entities.values())

    @callback
    def async_refresh_entity(self, name: str) -> None:
        """Re-publish one recipient's binary_sensor now"""
        entity = self._entities.get(name)
        if entity is not None:
            entity.async_write_ha_state()

    def expose_notify_entities(
        self,
        entry_id: str,
        async_add_entities: AddConfigEntryEntitiesCallback,
        service: NotifyEntityPlatform,
        subentry_ids: dict[str, str],
    ) -> None:
        """A notify entity for each recipient, in its subentry where it has one, with no device, so
        a recipient is only listed once in the integration, as its subentry"""
        for recipient in self.people.values():
            entity = RecipientNotifyEntity(f"{entry_id}_recipient_{recipient.name}", recipient, service)
            async_add_entities([entity], config_subentry_id=subentry_ids.get(recipient.key or ""))

    def subentry_ids(self, subentries: Mapping[str, ConfigSubentry]) -> dict[str, str]:
        """The id of each recipient subentry, by recipient_key() of its configuration"""
        return {
            key: subentry.subentry_id
            for subentry in subentries.values()
            if subentry.subentry_type == SUBENTRY_TYPE_RECIPIENT and (key := recipient_key(dict(subentry.data)))
        }

    def person_attributes(self, entity_id: str) -> dict[str, Any] | None:
        state: State | None = self.hass_api.get_state(entity_id)
        if state is not None and state.attributes:
            return state.attributes
        return None

    def name_for_user_id(self, user_id: str) -> str | None:
        for recipient in self.people.values():
            if recipient.user_id == user_id:
                return recipient.alias or recipient.name
        return None

    def people_named(self, name: str) -> list[Recipient]:
        """The recipients called this, by alias or name, ignoring case and underscores - or failing
        that, those with it as their first name, so 'jey' finds 'Jey Burrows'"""
        wanted: str = name.replace("_", " ").casefold().strip()
        full_names: dict[str, set[str]] = {
            recipient.entity_id: {
                n.replace("_", " ").casefold().strip() for n in (recipient.alias, recipient.name) if n
            }
            for recipient in self.people.values()
        }
        if exact := [r for r in self.people.values() if wanted in full_names[r.entity_id]]:
            return exact
        return [r for r in self.people.values() if wanted in {n.split(" ")[0] for n in full_names[r.entity_id]}]

    def person_id_for_name(self, name: str) -> str | None:
        """The one recipient called this, by full name, alias or unique first name"""
        named: list[Recipient] = self.people_named(name)
        return named[0].entity_id if len(named) == 1 else None

    def person_id_for_speaker(self, speaker: str) -> str | None:
        """Only an explicit, unique enrolled label can select a personal inbox."""
        matches = [r for r in self.people.values() if speaker and r.voice_match_speaker == speaker]
        if len(matches) != 1:
            return None
        recipient = matches[0]
        if not recipient.enabled or not recipient.has_person or not self.hass_api.get_state(recipient.entity_id):
            return None
        return recipient.entity_id

    def person_id_for_user_id(self, user_id: str | None) -> str | None:
        matches = [r for r in self.people.values() if user_id and r.user_id == user_id]
        return matches[0].entity_id if len(matches) == 1 and matches[0].enabled else None

    def find_people(self) -> list[str]:
        return self.hass_api.entity_ids_for_domain(PERSON_DOMAIN)

    def notify_entities(self) -> dict[str, Recipient]:
        return {p.notify_entity_id: p for p in self.people.values() if p.notify_entity_id}

    def enabled_recipients(self) -> list[Recipient]:
        return [p for p in self.people.values() if p.enabled]

    def occupancy_permits_delivery(self, delivery_occupancy: str, occupancy: dict[str, list[Recipient]]) -> bool:
        """Whether a delivery should be attempted at all under the given occupancy, as opposed
        to filter_recipients_by_occupancy() below, which narrows *which* recipients within an
        already-selected delivery get targeted. `only_in`/`only_out` collapse to `any_in`/
        `any_out` here: they narrow which recipients to target, but don't change whether the
        delivery itself is relevant, which is all a gate can meaningfully decide."""
        if delivery_occupancy == OCCUPANCY_NONE:
            return False
        if delivery_occupancy == OCCUPANCY_ALL:
            return True
        away = len(occupancy[STATE_NOT_HOME])
        at_home = len(occupancy[STATE_HOME])
        if delivery_occupancy == OCCUPANCY_ALL_IN:
            return away == 0
        if delivery_occupancy == OCCUPANCY_ALL_OUT:
            return at_home == 0
        if delivery_occupancy in (OCCUPANCY_ANY_IN, OCCUPANCY_ONLY_IN):
            return at_home > 0
        if delivery_occupancy in (OCCUPANCY_ANY_OUT, OCCUPANCY_ONLY_OUT):
            return away > 0
        _LOGGER.warning("SUPERNOTIFY Unknown occupancy tested: %s", delivery_occupancy)
        return True

    def filter_recipients_by_occupancy(self, delivery_occupancy: str) -> list[Recipient]:
        if delivery_occupancy == OCCUPANCY_NONE:
            return []

        people = [p for p in self.people.values() if p.enabled]
        if delivery_occupancy == OCCUPANCY_ALL:
            return people

        occupancy = self.determine_occupancy()

        away = occupancy[STATE_NOT_HOME]
        at_home = occupancy[STATE_HOME]
        if delivery_occupancy == OCCUPANCY_ALL_IN:
            return people if len(away) == 0 else []
        if delivery_occupancy == OCCUPANCY_ALL_OUT:
            return people if len(at_home) == 0 else []
        if delivery_occupancy == OCCUPANCY_ANY_IN:
            return people if len(at_home) > 0 else []
        if delivery_occupancy == OCCUPANCY_ANY_OUT:
            return people if len(away) > 0 else []
        if delivery_occupancy == OCCUPANCY_ONLY_IN:
            return at_home
        if delivery_occupancy == OCCUPANCY_ONLY_OUT:
            return away

        _LOGGER.warning("SUPERNOTIFY Unknown occupancy tested: %s", delivery_occupancy)
        return []

    def _fetch_person_entity_state(self, person_id: str) -> str | None:
        try:
            tracker: State | None = self.hass_api.get_state(person_id)
            if tracker and isinstance(tracker.state, str):
                return tracker.state
            _LOGGER.debug("SUPERNOTIFY Unexpected state %s for %s", tracker, person_id)
        except Exception as e:
            _LOGGER.warning("SUPERNOTIFY Unable to determine occupied status for %s: %s", person_id, e)
        return None

    def determine_occupancy(self) -> dict[str, list[Recipient]]:
        results: dict[str, list[Recipient]] = {STATE_HOME: [], STATE_NOT_HOME: []}
        for person_id, person_config in self.people.items():
            if person_config.enabled and person_config.has_person:
                state: str | None = self._fetch_person_entity_state(person_id)
                if state in (None, STATE_HOME):
                    # default to at home if unknown tracker
                    results[STATE_HOME].append(person_config)
                else:
                    results[STATE_NOT_HOME].append(person_config)
        return results

    def mobile_devices_for_person(self, person_entity_id: str) -> list[TrackedDeviceDetails]:
        """Auto detect mobile_app targets for a person.

        Targets not currently validated as async registration may not be complete at this stage

        Args:
        ----
            person_entity_id (str): _description_

        Returns:
        -------
            list: mobile target actions for this person

        """
        person_state = self.hass_api.get_state(person_entity_id)
        if not person_state:
            _LOGGER.warning("SUPERNOTIFY Unable to resolve %s", person_entity_id)
        else:
            user_id = person_state.attributes.get(ATTR_USER_ID)
            if user_id:
                return self.mobile_devices_for_user(user_id)
            _LOGGER.debug("SUPERNOTIFY Unable to link %s to a user_id", person_entity_id)
        return []

    def mobile_devices_for_user(self, user_id: str) -> list[TrackedDeviceDetails]:
        """Auto detect mobile_app targets for a HA user, with no Person entity required."""
        return self.hass_api.devices.mobile_app_by_user_id(user_id) or []
