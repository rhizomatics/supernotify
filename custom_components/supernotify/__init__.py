"""The Supernotify integration"""

from __future__ import annotations

import copy
import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any

from homeassistant.const import CONF_NAME, SERVICE_RELOAD, Platform
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.reload import async_integration_yaml_config
from homeassistant.helpers.service import async_register_admin_service
from homeassistant.loader import Integration, async_get_integration
from homeassistant.util import slugify

from .compat import vol

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant, ServiceCall
    from homeassistant.helpers import device_registry as dr
    from homeassistant.helpers.typing import ConfigType

    from .notify import SuperNotificationService, SupernotifyEngine

    # entry.runtime_data is typed against the engine, not the legacy SuperNotificationService shim
    # (still used below to register/unregister notify.supernotify itself) - see SuperNotificationService's
    # docstring in notify.py for why that split exists.
    type SupernotifyConfigEntry = ConfigEntry[SupernotifyEngine]

DOMAIN = "supernotify"
INBOX_URL = "/supernotify/inbox.js"

TEMPLATE_DIR: str = "supernotify/templates"
MEDIA_DIR: str = "media/supernotify"
ARCHIVE_DIR: str = "supernotify/archive"

_LOGGER = logging.getLogger(__name__)

NOTIFY_SERVICE_NAME = "supernotify"

# Key under hass.data[DOMAIN] holding the validated top-level `supernotify:` YAML section
# (delivery/transports/scenarios/recipients/cameras/action_groups/snooze - the 8 keys not
# yet configurable via ConfigFlow). Populated by async_setup, read by _entry_full_config.
KEY_YAML_CONFIG = "yaml_config"

# NOTIFY carries the main notify.supernotify action and per-recipient notify entities.
# BINARY_SENSOR/SENSOR/SWITCH carry the scenario/recipient state, notification/failure counters
# and scenario control as real entities (binary_sensor.py/sensor.py/switch.py) - see issue #175
# "Part B". BUTTON carries the reset overrides button (button.py). Their async_setup_entry read
# entry.runtime_data, so they must be forwarded to only after it's set.
PLATFORMS: list[Platform] = [
    Platform.NOTIFY,
    Platform.BINARY_SENSOR,
    Platform.SENSOR,
    Platform.SWITCH,
    Platform.SELECT,
    Platform.BUTTON,
]

# Deferred import: schema.py imports ARCHIVE_DIR/MEDIA_DIR/TEMPLATE_DIR back from this module, so it can
# only be imported here once those (and DOMAIN) are already defined above.
from .schema import SUPERNOTIFY_YAML_SCHEMA  # noqa: E402, RUF100, I001

CONFIG_SCHEMA: vol.Schema = vol.Schema(
    {vol.Optional(DOMAIN, default=dict): SUPERNOTIFY_YAML_SCHEMA},
    extra=vol.ALLOW_EXTRA,
)


async def async_reload_yaml_config_and_entries(hass: HomeAssistant) -> None:
    """Re-read the top-level `supernotify:` YAML section from disk and reload every entry.

    Shared by the supernotify.reload service below and repairs.py's migration flow (which needs
    the freshly-migrated `supernotify.yaml` picked up immediately, without a restart).
    """
    new_config = await async_integration_yaml_config(hass, DOMAIN)
    hass.data.setdefault(DOMAIN, {})[KEY_YAML_CONFIG] = (new_config or {}).get(DOMAIN, {})
    for entry in hass.config_entries.async_entries(DOMAIN):
        await hass.config_entries.async_reload(entry.entry_id)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Stash the top-level `supernotify:` YAML section and wire up supernotify.reload.

    This is the only place that YAML section is ever read for a running instance - editing it
    and calling supernotify.reload (or the repairs.py migration flow) re-reads it and reloads
    the config entry, which is the sole, unconditional owner of notify.supernotify.
    """
    hass.data.setdefault(DOMAIN, {})[KEY_YAML_CONFIG] = config.get(DOMAIN, {})

    from .repairs import async_check_python_version

    async_check_python_version(hass)

    async def _async_reload(_call: ServiceCall) -> None:
        await async_reload_yaml_config_and_entries(hass)

    async_register_admin_service(hass, DOMAIN, SERVICE_RELOAD, _async_reload)

    from .actions import async_setup_actions

    async_setup_actions(hass)

    # websocket commands for a frontend delivery editor, see delivery_editor.py
    from .delivery_editor import async_register_commands

    async_register_commands(hass)

    if "frontend" in hass.config.components:
        from homeassistant.components.http import StaticPathConfig

        await hass.http.async_register_static_paths([
            StaticPathConfig(INBOX_URL, str(Path(__file__).with_name("inbox.js")), False)
        ])
        hass.data[DOMAIN]["inbox_panel"] = True

    if not hass.config_entries.async_entries(DOMAIN):
        from homeassistant.config_entries import SOURCE_IMPORT

        hass.async_create_task(hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_IMPORT}, data={}))

    return True


def _entry_full_config(hass: HomeAssistant, entry: SupernotifyConfigEntry) -> ConfigType:
    """Fold a config entry's data/options and the stashed top-level YAML section into a full
    FULL_CONFIG_SCHEMA config dict.

    entry.data holds the flat "user" step fields; entry.options holds the nested
    archive/dupe_check/housekeeping sections from the options flow - both validated here via
    CONFIG_ENTRY_SCHEMA. hass.data[DOMAIN] holds the delivery/transports/scenarios/recipients/
    cameras/action_groups/snooze YAML section (see async_setup) - already validated once
    by CONFIG_SCHEMA when that YAML was first loaded, so it's merged in as-is rather than
    re-validated (a second pass would reject values schema validation already coerced, e.g.
    cv.template's Template objects - see CONFIG_ENTRY_SCHEMA's docstring in schema.py).

    Settings the entry owns, like `archive`, are ignored in that YAML section, with a repair
    issue naming them, rather than overriding the entry unvalidated. Recipients and transports
    come from the entry's subentries, the YAML ones having been imported into those already.
    """
    from .const import CONF_RECIPIENTS, CONF_TRANSPORTS, SUBENTRY_TYPE_RECIPIENT, SUBENTRY_TYPE_TRANSPORT
    from .repairs import async_check_yaml_entry_owned_keys
    from .schema import CONFIG_ENTRY_SCHEMA, ENTRY_OWNED_KEYS

    yaml_config = hass.data.get(DOMAIN, {}).get(KEY_YAML_CONFIG, {})
    async_check_yaml_entry_owned_keys(hass, [key for key in yaml_config if key in ENTRY_OWNED_KEYS])
    yaml_only = {
        key: value
        for key, value in yaml_config.items()
        if key not in ENTRY_OWNED_KEYS and key not in (CONF_RECIPIENTS, CONF_TRANSPORTS)
    }
    # copies, as the engine adds defaults to what it's given, which would otherwise change the
    # subentries' own data
    recipients = [
        copy.deepcopy(dict(s.data)) for s in entry.subentries.values() if s.subentry_type == SUBENTRY_TYPE_RECIPIENT
    ]
    transports = {
        s.unique_id: copy.deepcopy(dict(s.data))
        for s in entry.subentries.values()
        if s.subentry_type == SUBENTRY_TYPE_TRANSPORT
    }
    return {
        **CONFIG_ENTRY_SCHEMA({
            **entry.data,
            **entry.options,
            CONF_RECIPIENTS: recipients,
            CONF_TRANSPORTS: transports,
        }),
        **yaml_only,
    }


def async_add_recipient_subentries(
    hass: HomeAssistant, entry: SupernotifyConfigEntry, recipients: list[dict[str, Any]]
) -> None:
    """Add a recipient subentry for each of these validated recipients that has none yet,
    keyed by recipient_key(), and titled by its alias, else its person's name"""
    from types import MappingProxyType

    from homeassistant.config_entries import ConfigSubentry
    from homeassistant.const import CONF_ALIAS

    from .const import CONF_PERSON, SUBENTRY_TYPE_RECIPIENT
    from .people import recipient_key
    from .titles import subentry_title

    existing = set()
    for subentry in [s for s in entry.subentries.values() if s.subentry_type == SUBENTRY_TYPE_RECIPIENT]:
        existing.add(subentry.unique_id)
        # titled without its type's prefix in 2.18.0 betas, and before 2.18.2 with it in English
        if subentry.title != (title := subentry_title(hass, SUBENTRY_TYPE_RECIPIENT, subentry.title)):
            hass.config_entries.async_update_subentry(entry, subentry, title=title)
    for recipient in recipients:
        key = recipient_key(recipient)
        if key is None or key in existing:
            continue
        person = hass.states.get(recipient[CONF_PERSON]) if recipient.get(CONF_PERSON) else None
        _LOGGER.info("SUPERNOTIFY Adding recipient %s", key)
        hass.config_entries.async_add_subentry(
            entry,
            ConfigSubentry(
                data=MappingProxyType(dict(recipient)),
                subentry_type=SUBENTRY_TYPE_RECIPIENT,
                title=subentry_title(
                    hass, SUBENTRY_TYPE_RECIPIENT, str(recipient.get(CONF_ALIAS) or (person.name if person else key))
                ),
                unique_id=key,
            ),
        )
        existing.add(key)


def async_add_transport_subentries(
    hass: HomeAssistant, entry: SupernotifyConfigEntry, transports: dict[str, dict[str, Any]]
) -> None:
    """Add a transport subentry for each of these transports, by name, that has none yet, its
    configuration as it would be written in YAML, and titled with its name, as shown"""
    from types import MappingProxyType

    from homeassistant.config_entries import ConfigSubentry

    from .const import SUBENTRY_TYPE_TRANSPORT, transport_display_name
    from .titles import subentry_title

    existing = set()
    for subentry in [s for s in entry.subentries.values() if s.subentry_type == SUBENTRY_TYPE_TRANSPORT]:
        existing.add(subentry.unique_id)
        # titled by an alias before 2.18.0 was released, which is now the transport device's name,
        # without its type's prefix in its betas, and before 2.18.2 with it in English
        if subentry.unique_id and subentry.title != (
            title := subentry_title(hass, SUBENTRY_TYPE_TRANSPORT, transport_display_name(subentry.unique_id))
        ):
            hass.config_entries.async_update_subentry(entry, subentry, title=title)
    for name, transport in transports.items():
        if name in existing:
            continue
        _LOGGER.info("SUPERNOTIFY Adding transport %s", name)
        hass.config_entries.async_add_subentry(
            entry,
            ConfigSubentry(
                data=MappingProxyType(dict(transport)),
                subentry_type=SUBENTRY_TYPE_TRANSPORT,
                title=subentry_title(hass, SUBENTRY_TYPE_TRANSPORT, transport_display_name(name)),
                unique_id=name,
            ),
        )
        existing.add(name)


def _async_import_yaml_transports(hass: HomeAssistant, entry: SupernotifyConfigEntry) -> None:
    """Import the top-level YAML's transports into subentries, with a repair asking for the YAML
    ones to be removed. That YAML has been validated already, so is turned back into what it was
    validated from, for storing and validating again when loaded"""
    from .const import CONF_TRANSPORTS
    from .repairs import async_check_yaml_transports
    from .schema import as_raw_config

    transports: dict[str, dict[str, Any]] = (
        hass.data.get(DOMAIN, {}).get(KEY_YAML_CONFIG, {}).get(CONF_TRANSPORTS) or {}
    )
    async_add_transport_subentries(hass, entry, as_raw_config(transports))
    async_check_yaml_transports(hass, bool(transports))


def _async_check_transport_deprecated_config(hass: HomeAssistant, entry: SupernotifyConfigEntry) -> None:
    from .const import SUBENTRY_TYPE_TRANSPORT
    from .repairs import async_check_transport_deprecated_config

    async_check_transport_deprecated_config(
        hass,
        {str(s.unique_id): s.data for s in entry.subentries.values() if s.subentry_type == SUBENTRY_TYPE_TRANSPORT},
    )


def _async_merge_user_recipients(hass: HomeAssistant, entry: SupernotifyConfigEntry) -> None:
    """A recipient discovered as a user, before the user was given a Person, becomes that Person's
    recipient, keeping what was set on it - or is merged into the Person's recipient, if that has
    been added since, so no one is listed twice"""
    from .const import CONF_PERSON, CONF_USER_ID, SUBENTRY_TYPE_RECIPIENT

    person_for_user = {
        state.attributes[CONF_USER_ID]: state.entity_id
        for state in hass.states.async_all("person")
        if isinstance(state.attributes.get(CONF_USER_ID), str)
    }
    recipients = {s.unique_id: s for s in entry.subentries.values() if s.subentry_type == SUBENTRY_TYPE_RECIPIENT}
    for subentry in list(recipients.values()):
        user_id = subentry.data.get(CONF_USER_ID)
        if CONF_PERSON in subentry.data or (person := person_for_user.get(user_id)) is None:
            continue
        if existing := recipients.get(person):
            _LOGGER.info("SUPERNOTIFY Merging recipient for user %s into %s", user_id, person)
            hass.config_entries.async_update_subentry(entry, existing, data={**subentry.data, **existing.data})
            hass.config_entries.async_remove_subentry(entry, subentry.subentry_id)
        else:
            _LOGGER.info("SUPERNOTIFY Recipient for user %s is now %s", user_id, person)
            hass.config_entries.async_update_subentry(
                entry, subentry, data={**subentry.data, CONF_PERSON: person}, unique_id=person
            )


def _async_import_yaml_recipients(hass: HomeAssistant, entry: SupernotifyConfigEntry) -> None:
    """Import the top-level YAML's recipients into subentries, with a repair asking for the YAML
    ones to be removed"""
    from .const import CONF_RECIPIENTS
    from .repairs import async_check_yaml_recipients

    recipients: list[dict[str, Any]] = hass.data.get(DOMAIN, {}).get(KEY_YAML_CONFIG, {}).get(CONF_RECIPIENTS) or []
    async_add_recipient_subentries(hass, entry, recipients)
    async_check_yaml_recipients(hass, bool(recipients))


def _async_identify_recipient_devices(hass: HomeAssistant, entry: SupernotifyConfigEntry) -> None:
    """Keep the Home Assistant device of each recipient's mobile devices, whether from YAML or from before
    2.22.0, when they were known by a `mobile_app_id` that changes with the name of the phone

    Done at each start, so one that can't be found yet, or is paired again, is picked up later"""
    from homeassistant.const import CONF_DEVICE_ID, CONF_ENABLED

    from .const import (
        CONF_MOBILE_DEVICES,
        CONF_PERSON,
        CONF_SECONDARY_RECIPIENTS,
        CONF_USER_ID,
        SUBENTRY_TYPE_RECIPIENT,
    )
    from .hass_api import HomeAssistantAPI

    hass_api = HomeAssistantAPI(hass)
    hass_api.devices.build_mobile_app_cache()
    subentries = {s.subentry_id: s for s in entry.subentries.values() if s.subentry_type == SUBENTRY_TYPE_RECIPIENT}
    identified = {
        subentry_id: [hass_api.devices.identified(d) for d in subentry.data.get(CONF_MOBILE_DEVICES, [])]
        for subentry_id, subentry in subentries.items()
    }

    def is_users(subentry_id: str, device_id: str) -> bool:
        """Whether the phone is logged in to Home Assistant as this recipient"""
        mobile_app = hass_api.devices.mobile_app_by_device_id(device_id)
        data = subentries[subentry_id].data
        person = hass.states.get(data.get(CONF_PERSON, ""))
        user_id = data.get(CONF_USER_ID) or (person.attributes.get(CONF_USER_ID) if person else None)
        return mobile_app is not None and user_id is not None and mobile_app.user_id == user_id

    # a device has one recipient, so where YAML listed it for several, the others it was switched on for are its
    # secondary recipients
    listed: dict[str, dict[str, dict[str, Any]]] = {}
    for subentry_id, devices in identified.items():
        for device in devices:
            if device_id := device.get(CONF_DEVICE_ID):
                listed.setdefault(device_id, {})[subentry_id] = device
    for device_id, by_subentry in listed.items():
        if len(by_subentry) < 2:
            continue
        ranked = sorted(
            by_subentry, key=lambda s: (by_subentry[s].get(CONF_ENABLED, True), is_users(s, device_id)), reverse=True
        )
        owner, others = ranked[0], ranked[1:]
        secondary = [subentries[s].unique_id for s in others if by_subentry[s].get(CONF_ENABLED, True)]
        if secondary:
            by_subentry[owner][CONF_SECONDARY_RECIPIENTS] = secondary
        for other in others:
            identified[other] = [d for d in identified[other] if d.get(CONF_DEVICE_ID) != device_id]

    for subentry_id, subentry in subentries.items():
        if identified[subentry_id] != list(subentry.data.get(CONF_MOBILE_DEVICES, [])):
            _LOGGER.info("SUPERNOTIFY Updating devices of %s", subentry.title)
            hass.config_entries.async_update_subentry(
                entry, subentry, data={**subentry.data, CONF_MOBILE_DEVICES: identified[subentry_id]}
            )


# Delivery names auto-configured under the old "DEFAULT_x" naming (see
# DeliveryRegistry.resolve_name()), long since replaced by plain transport names - their
# binary_sensor entities are orphaned now that nothing in current use is named with that prefix.
LEGACY_DEFAULT_DELIVERY_NAMES = ("notify_entity", "email", "mobile_push", "smtp")


def _async_remove_legacy_default_entities(hass: HomeAssistant) -> None:
    """One-time cleanup of binary_sensor entities left behind by the old 'DEFAULT_x'
    auto-configured delivery naming - a harmless no-op once they're gone.

    Removing the registry entry alone doesn't clear its last-known state - these were never
    backed by a real Entity/EntityPlatform (earlier versions wrote them directly to the registry
    and state machine), so nothing else ever calls hass.states.async_remove() for them either. Left alone, the state lingers in the state
    machine (and so still shows in the UI/history) until a full restart, even though the
    registry entry is genuinely gone.
    """
    entity_registry = er.async_get(hass)
    for name in LEGACY_DEFAULT_DELIVERY_NAMES:
        entity_id = entity_registry.async_get_entity_id(Platform.BINARY_SENSOR, DOMAIN, f"delivery_DEFAULT_{name}")
        if entity_id:
            _LOGGER.info("SUPERNOTIFY Removing orphaned legacy entity %s", entity_id)
            entity_registry.async_remove(entity_id)
            hass.states.async_remove(entity_id)


async def async_setup_entry(hass: HomeAssistant, entry: SupernotifyConfigEntry) -> bool:
    from .actions import async_describe_configured_names
    from .const import CONF_LLM_TOOLS, CONF_SENTENCE_COMMANDS
    from .echomuse import attach as attach_echomuse
    from .engine import build_supernotify_engine
    from .notification import set_version
    from .notify import SuperNotificationService
    from .titles import async_load_titles

    _async_remove_legacy_default_entities(hass)

    integration: Integration = await async_get_integration(hass, DOMAIN)
    set_version(str(integration.version) if integration.version else "unknown")

    await async_load_titles(hass)
    _async_merge_user_recipients(hass, entry)
    _async_import_yaml_recipients(hass, entry)
    _async_identify_recipient_devices(hass, entry)
    _async_import_yaml_transports(hass, entry)
    _async_check_transport_deprecated_config(hass, entry)
    applied_config = _entry_config(entry)
    full_config = _entry_full_config(hass, entry)
    engine: SupernotifyEngine = build_supernotify_engine(hass, full_config)
    try:
        await engine.initialize()
    except Exception as err:
        _LOGGER.exception("SUPERNOTIFY Failed to initialize, will retry")
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN, translation_key="setup_failed", translation_placeholders={"error": str(err)}
        ) from err

    engine.full_config = full_config
    entry.runtime_data = engine
    # every recipient discovered gets a subentry, so all are listed and can be changed, and
    # switched off with `enabled` - before the update listener, as the engine has them already
    async_add_recipient_subentries(hass, entry, list(engine.context.people_registry.discovered.values()))
    # likewise every transport in use, whether configured or set up automatically
    async_add_transport_subentries(hass, entry, {name: {} for name in engine.context.delivery_registry.transports})
    # with the subentries just added, but nothing else that changed since the configuration was read
    engine.applied_config = {**_entry_config(entry), **applied_config}
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))

    # Add NotifyEntities via notify.py, plus the scenario/recipient entities and notification/
    # failure counter sensors (binary_sensor.py/sensor.py/switch.py) - see PLATFORMS above.
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    # The supernotify.* actions only act once setup is complete and the entry is loaded, so after
    # the counter sensors have restored their last values, and nothing is counted before then and lost
    await async_describe_configured_names(hass, engine)
    attach_echomuse(hass, entry)

    if entry.options.get(CONF_LLM_TOOLS, {}).get(CONF_SENTENCE_COMMANDS):
        from .sentences import async_register_sentences

        if remove_sentences := await async_register_sentences(hass, engine):
            entry.async_on_unload(remove_sentences)

    if hass.data.get(DOMAIN, {}).get("inbox_panel"):
        from homeassistant.components import frontend, panel_custom

        await panel_custom.async_register_panel(
            hass,
            "supernotify-inbox",
            "supernotify-inbox",
            sidebar_title="Supernotify",
            sidebar_icon="mdi:inbox-multiple",
            module_url=INBOX_URL,
        )
        entry.async_on_unload(lambda: frontend.async_remove_panel(hass, "supernotify-inbox"))

    ## Legacy Notification Service set-up

    # Matches the slugify(conf_name or SERVICE_NOTIFY) logic the legacy notify platform loader
    # used to apply to a YAML `name:` field, so an existing custom notify.<name> action (e.g.
    # `name: SuperNotifier` -> notify.supernotifier) keeps working once this entry becomes the
    # sole owner of registering it - see repairs.py, which carries a migrated entry's name over.
    service_name = slugify(entry.data.get(CONF_NAME) or NOTIFY_SERVICE_NAME)

    if hass.services.has_service("notify", service_name):
        _LOGGER.warning(
            "SUPERNOTIFY notify.%s is already registered - not registering it again from this config entry",
            service_name,
        )
        return True

    notify_service: SuperNotificationService = SuperNotificationService(engine)
    await notify_service.async_setup(hass, service_name, service_name)
    await notify_service.async_register_services()
    # without this, notify.<service_name> outlives the entry - reload (e.g. an options update,
    # or repairs.py's legacy-name migration) leaves it bound to a shut-down engine and
    # permanently blocks re-registration, since a later setup sees has_service() above already
    # true and skips wiring the new engine's notify service up at all
    entry.async_on_unload(notify_service.async_unregister_services)

    return True


def _entry_config(entry: SupernotifyConfigEntry) -> dict[str, Any]:
    """Everything configured in the entry, with that of each subentry by its id"""
    return {
        "data": dict(entry.data),
        "options": dict(entry.options),
        **{s.subentry_id: (s.title, dict(s.data)) for s in entry.subentries.values()},
    }


async def _async_update_listener(hass: HomeAssistant, entry: SupernotifyConfigEntry) -> None:
    """Reload the entry so archive/dupe_check/housekeeping options apply immediately - but not for what's
    in use already, as when a recipient's device is switched on or off"""
    if _entry_config(entry) == entry.runtime_data.applied_config:
        return
    await hass.config_entries.async_reload(entry.entry_id)


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: SupernotifyConfigEntry, device_entry: dr.AnyDeviceEntry
) -> bool:
    """Delete on a recipient's device, which removes it from them"""
    from .recipient_devices import async_remove_device

    return async_remove_device(hass, entry, device_entry)


async def async_unload_entry(hass: HomeAssistant, entry: SupernotifyConfigEntry) -> bool:
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    engine: SupernotifyEngine | None = getattr(entry, "runtime_data", None)
    if engine is not None:
        engine.shutdown()
    return unload_ok
