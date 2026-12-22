"""Repairs for supernotify's legacy `notify: - platform: supernotify` YAML block.

The config entry is the sole, unconditional owner of registering notify.supernotify (see
async_setup_entry in __init__.py) - delivery/transports/scenarios/cameras/
action_groups/snooze now live under a top-level `supernotify:` YAML key instead (see
CONFIG_SCHEMA/async_setup in __init__.py), and recipients in the entry's recipient subentries. A leftover legacy block is inert (notify.py's
async_get_service shim registers nothing from it) but still raises this fixable repair, which
automates moving that config into `supernotify.yaml` plus a `supernotify: !include
supernotify.yaml` line in configuration.yaml.

These repairs access HomeAssistant APIs directly without going via HomeAssistantAPI
module, since they are triggered by ConfigFlow prior to there being a Supernotify service.
Other repairs that happen post YAML load are called via HomeAssistantAPI from their own class
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

from homeassistant.components.repairs import RepairsFlow
from homeassistant.config import async_check_ha_config_file
from homeassistant.const import CONF_ALIAS, CONF_NAME
from homeassistant.helpers import issue_registry as ir
from homeassistant.util.yaml import Secrets, load_yaml_dict, save_yaml

from . import (
    DOMAIN,
    async_add_recipient_subentries,
    async_add_transport_subentries,
    async_reload_yaml_config_and_entries,
)
from .common import ensure_list
from .compat import vol
from .config_flow import extract_legacy_data, extract_legacy_options
from .const import (
    CONF_ACTION_GROUPS,
    CONF_CAMERAS,
    CONF_DELIVERY,
    CONF_DELIVERY_DEFAULTS,
    CONF_DEVICE_DISCOVERY,
    CONF_DEVICE_DOMAIN,
    CONF_DEVICE_MODEL_EXCLUDE,
    CONF_DEVICE_MODEL_INCLUDE,
    CONF_PERSON,
    CONF_RECIPIENTS,
    CONF_SCENARIOS,
    CONF_SELECTION,
    CONF_SNOOZE,
    CONF_TRANSPORTS,
    CONF_USER_ID,
    SUBENTRY_TYPE_RECIPIENT,
)
from .people import recipient_key
from .schema import RECIPIENT_SCHEMA, SUPERNOTIFY_YAML_SCHEMA, TRANSPORT_SCHEMA
from .titles import subentry_title

if TYPE_CHECKING:
    # only for type checking, since RepairsFlowResult isn't exported on every supported HA version
    from homeassistant.components.repairs import RepairsFlowResult
    from homeassistant.core import HomeAssistant

    from . import SupernotifyConfigEntry

_LOGGER = logging.getLogger(__name__)

ISSUE_ID = "legacy_yaml_config"
# Raised whenever the automated migration can't proceed for any reason (invalid config
# before we'd even touch it, a write failure, or a post-write validation failure that got
# rolled back) - a separate, persistent (non-fixable) issue so the need for a manual migration
# survives closing the confirm-step dialog, distinct from ISSUE_ID (which stays fixable/
# retryable - e.g. after the user manually clears whatever blocked the automated attempt).
MANUAL_MIGRATION_ISSUE_ID = "legacy_yaml_manual_migration_required"
PYTHON_313_DEPRECATED_ISSUE_ID = "python_313_deprecated"
RECIPIENT_BINARY_SENSOR_DEPRECATED_ISSUE_ID = "recipient_binary_sensor_deprecated"
DELIVERY_TRANSPORT_BINARY_SENSOR_DEPRECATED_ISSUE_ID = "delivery_transport_binary_sensor_deprecated"
YAML_ENTRY_OWNED_KEYS_ISSUE_ID = "yaml_entry_owned_keys"
YAML_RECIPIENTS_ISSUE_ID = "yaml_recipients_imported"
YAML_TRANSPORTS_ISSUE_ID = "yaml_transports_imported"
TRANSPORT_DEPRECATED_CONFIG_ISSUE_KEY = "transport_deprecated_config"
SUPERNOTIFY_YAML_FILENAME = "supernotify.yaml"
CONFIGURATION_YAML_FILENAME = "configuration.yaml"

_MANUAL_MIGRATION_REASONS: dict[str, str] = {
    "baseline_invalid": ("configuration.yaml already has an unrelated problem, so it's not safe to edit automatically"),
    "supernotify_yaml_exists": "a supernotify.yaml file already exists",
    "configuration_yaml_unreadable": "configuration.yaml could not be read",
    "supernotify_key_exists": "configuration.yaml already has a top-level supernotify: key",
    "migrated_config_invalid": "the legacy configuration itself doesn't pass validation",
    "write_failed": "writing the new configuration files failed",
    "validation_failed": "the updated configuration.yaml failed validation and was rolled back",
}

# The keys migrated out of the legacy notify: platform block into supernotify.yaml, matching
# schema.py's SUPERNOTIFY_YAML_SCHEMA. Recipients and transports go straight into subentries instead.
_YAML_ONLY_KEYS = (
    CONF_DELIVERY,
    CONF_SCENARIOS,
    CONF_CAMERAS,
    CONF_ACTION_GROUPS,
    CONF_SNOOZE,
)


def async_sync_entry_from_legacy_config(hass: HomeAssistant, legacy_config: dict[str, Any]) -> None:
    """As long as the legacy `notify: - platform: supernotify` block exists, it stays
    authoritative for the owning entry's name/template_path/media_path/etc - synced onto the
    entry on every load - while its archive/dupe_check/housekeeping settings are migrated once,
    for whichever the entry doesn't have yet, the options flow owning them from then on (not gated
    behind the interactive migration flow), matching what the legacy platform loader itself
    always did for `name:` (slugify(name or "notify") determined the service - see
    homeassistant.components.notify.legacy.async_setup_legacy).

    Without this, an entry auto-bootstrapped blank by async_setup (see __init__.py) - which
    happens before anyone gets around to opening and confirming the migration repair, and is the
    only entry that will ever exist for a "simple" install with nothing that needs that repair -
    would keep running on defaults forever: wrong service name, ignored template_path/media_path,
    archive disabled, no dupe_check/housekeeping, silently breaking automations and archiving on
    every restart.

    Deliberately a single async_update_entry call rather than one per field group: that call
    notifies the entry's update listener (which reloads it) via a task, and Python's eager task
    execution can start running that task immediately and synchronously - reaching as far as
    unloading the entry (which removes its update listener) before a second, separate
    async_update_entry call made moments later in the same batch gets a chance to run. That
    second call then finds no listener left to notify and silently no-ops, so only the FIRST of
    several back-to-back calls ever actually reloads - permanently losing whatever the others
    carried, even though entry.data/entry.options themselves end up fully correct (e.g. the
    Reconfigure screen reads right) while the *running* service silently keeps stale defaults.
    """
    entries = hass.config_entries.async_entries(DOMAIN)
    if not entries:
        return
    entry = entries[0]

    data = dict(entry.data)
    legacy_name = legacy_config.get(CONF_NAME)
    if legacy_name:
        data[CONF_NAME] = legacy_name
    data.update(extract_legacy_data(legacy_config))

    # migrated once - an entry's own archive/dupe_check/housekeeping options, as set in the options
    # flow, win over the legacy block's from then on
    options = {**extract_legacy_options(legacy_config), **entry.options}

    if data != entry.data or options != entry.options:
        hass.config_entries.async_update_entry(entry, data=data, options=options)


def async_create_legacy_yaml_issue(hass: HomeAssistant, legacy_config: dict[str, Any]) -> None:
    """Raise (or refresh) the fixable repair for a leftover legacy notify: platform block."""
    ir.async_create_issue(
        hass,
        DOMAIN,
        ISSUE_ID,
        is_fixable=True,
        severity=ir.IssueSeverity.WARNING,
        translation_key=ISSUE_ID,
        # issue data must be flat str/int/float/None - the raw legacy config (still just plain
        # YAML-parsed data, since notify.py's shim never runs it through any schema) is nested,
        # so it's carried through as a JSON string and decoded back in async_create_fix_flow.
        data={"legacy_config": json.dumps(legacy_config, default=str)},
    )


def async_check_yaml_entry_owned_keys(hass: HomeAssistant, keys: list[str]) -> None:
    """Raise (or clear) a single warning naming the settings in the top-level `supernotify:` YAML
    that are set in the integration's options instead, and so ignored there."""
    if not keys:
        ir.async_delete_issue(hass, DOMAIN, YAML_ENTRY_OWNED_KEYS_ISSUE_ID)
        return
    ir.async_create_issue(
        hass,
        DOMAIN,
        YAML_ENTRY_OWNED_KEYS_ISSUE_ID,
        is_fixable=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key=YAML_ENTRY_OWNED_KEYS_ISSUE_ID,
        translation_placeholders={"keys": ", ".join(sorted(keys))},
        learn_more_url="https://supernotify.rhizomatics.org.uk/latest/configuration/yaml/",
    )


def async_check_yaml_transports(hass: HomeAssistant, present: bool) -> None:
    """Raise (or clear) a warning that transports in the top-level `supernotify:` YAML were
    imported into the integration, and are ignored there from now on."""
    if not present:
        ir.async_delete_issue(hass, DOMAIN, YAML_TRANSPORTS_ISSUE_ID)
        return
    ir.async_create_issue(
        hass,
        DOMAIN,
        YAML_TRANSPORTS_ISSUE_ID,
        is_fixable=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key=YAML_TRANSPORTS_ISSUE_ID,
        learn_more_url="https://supernotify.rhizomatics.org.uk/latest/transports/",
    )


def deprecated_transport_keys(transport: Mapping[str, Any]) -> list[str]:
    """The deprecated settings in a transport's configuration, as written - see model.TransportConfig,
    which still applies them, and the transport form, which moves them to their replacements"""
    keys = [
        key
        for key in (CONF_DEVICE_DOMAIN, CONF_DEVICE_DISCOVERY, CONF_DEVICE_MODEL_INCLUDE, CONF_DEVICE_MODEL_EXCLUDE)
        if key in transport
    ]
    if CONF_SELECTION in (transport.get(CONF_DELIVERY_DEFAULTS) or {}):
        keys.append(f"{CONF_DELIVERY_DEFAULTS}.{CONF_SELECTION}")
    return keys


def async_check_transport_deprecated_config(hass: HomeAssistant, transports: Mapping[str, Mapping[str, Any]]) -> None:
    """Raise a warning for each transport configured with deprecated settings, and clear it for
    those without, or no longer there"""
    prefix, suffix = "transport_", "_deprecated_config"
    for name, transport in transports.items():
        issue_id = f"{prefix}{name}{suffix}"
        if keys := deprecated_transport_keys(transport):
            ir.async_create_issue(
                hass,
                DOMAIN,
                issue_id,
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key=TRANSPORT_DEPRECATED_CONFIG_ISSUE_KEY,
                translation_placeholders={"transport": name, "keys": ", ".join(keys)},
                learn_more_url=f"https://supernotify.rhizomatics.org.uk/latest/transports/{name}/",
            )
        else:
            ir.async_delete_issue(hass, DOMAIN, issue_id)
    for domain, issue_id in list(ir.async_get(hass).issues):
        if (
            domain == DOMAIN
            and issue_id.startswith(prefix)
            and issue_id.endswith(suffix)
            and issue_id[len(prefix) : -len(suffix)] not in transports
        ):
            ir.async_delete_issue(hass, DOMAIN, issue_id)


def async_check_yaml_recipients(hass: HomeAssistant, present: bool) -> None:
    """Raise (or clear) a warning that recipients in the top-level `supernotify:` YAML were
    imported into the integration, and are ignored there from now on."""
    if not present:
        ir.async_delete_issue(hass, DOMAIN, YAML_RECIPIENTS_ISSUE_ID)
        return
    ir.async_create_issue(
        hass,
        DOMAIN,
        YAML_RECIPIENTS_ISSUE_ID,
        is_fixable=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key=YAML_RECIPIENTS_ISSUE_ID,
        learn_more_url="https://supernotify.rhizomatics.org.uk/latest/configuration/people/",
    )


def async_check_python_version(hass: HomeAssistant) -> None:
    """Raise (or clear) a non-fixable warning that Python 3.13 is no longer supported.

    Support for Python 3.13 (and Home Assistant versions before 2026.3.0) was dropped when
    Home Assistant 2026.10 was released - see README.md's "Known Limitations" section. Called from
    async_setup on every start, so upgrading the underlying Python interpreter clears the issue
    automatically without needing a fix flow.
    """
    if sys.version_info >= (3, 14):  # ruff: ignore[outdated-version-block]
        ir.async_delete_issue(hass, DOMAIN, PYTHON_313_DEPRECATED_ISSUE_ID)
    else:
        python_version = "{}.{}.{}".format(*sys.version_info[:3])
        ir.async_create_issue(
            hass,
            DOMAIN,
            PYTHON_313_DEPRECATED_ISSUE_ID,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=PYTHON_313_DEPRECATED_ISSUE_ID,
            translation_placeholders={"python_version": python_version},
            learn_more_url="https://supernotify.rhizomatics.org.uk",
        )


def async_create_recipient_binary_sensor_deprecated_issue(hass: HomeAssistant) -> None:
    """Raise a single, persistent, non-fixable warning that recipient binary_sensors are going.

    Enabling and disabling a recipient moved to a switch entity, leaving the binary_sensor only
    mirroring it, and there just for backward compatibility. Never deleted by us, so once the
    user has dismissed it, Home Assistant keeps it dismissed rather than raising it again.
    """
    ir.async_create_issue(
        hass,
        DOMAIN,
        RECIPIENT_BINARY_SENSOR_DEPRECATED_ISSUE_ID,
        is_fixable=False,
        is_persistent=True,
        severity=ir.IssueSeverity.WARNING,
        translation_key=RECIPIENT_BINARY_SENSOR_DEPRECATED_ISSUE_ID,
        learn_more_url="https://supernotify.rhizomatics.org.uk",
    )


def async_create_delivery_transport_binary_sensor_deprecated_issue(hass: HomeAssistant) -> None:
    """Raise a single, persistent, non-fixable warning that delivery and transport
    binary_sensors are going.

    Enabling and disabling a delivery or transport moved to a switch entity, leaving the
    binary_sensor only mirroring it, and there just for backward compatibility. Never deleted by
    us, so once the user has dismissed it, Home Assistant keeps it dismissed rather than raising
    it again.
    """
    ir.async_create_issue(
        hass,
        DOMAIN,
        DELIVERY_TRANSPORT_BINARY_SENSOR_DEPRECATED_ISSUE_ID,
        is_fixable=False,
        is_persistent=True,
        severity=ir.IssueSeverity.WARNING,
        translation_key=DELIVERY_TRANSPORT_BINARY_SENSOR_DEPRECATED_ISSUE_ID,
        learn_more_url="https://supernotify.rhizomatics.org.uk",
    )


def _extract_yaml_only_config(legacy_config: dict[str, Any]) -> dict[str, Any]:
    return {key: legacy_config[key] for key in _YAML_ONLY_KEYS if legacy_config.get(key)}


def _async_get_migration_lock(hass: HomeAssistant) -> asyncio.Lock:
    """A lock guarding the file-write-and-reload critical section below, distinct from a
    ConfigEntry's own setup_lock (which HA already uses internally to serialize a single
    entry's own setup/reload/unload) - this instead prevents two concurrent attempts at this
    flow (e.g. a double submit, or two admin sessions) from interleaving their file writes."""
    lock: asyncio.Lock = hass.data.setdefault(DOMAIN, {}).setdefault("migration_lock", asyncio.Lock())
    return lock


def _load_configuration_yaml_dict(hass: HomeAssistant) -> dict[str, Any]:
    """Parse configuration.yaml, resolving !secret references.

    Without a Secrets object, load_yaml_dict raises HomeAssistantError("Secrets not supported
    in this YAML file") on ANY file containing a `!secret` tag anywhere - extremely common in
    real configs - which a caller catching that as "parse failed" would otherwise silently
    misread as e.g. "not migrated yet" on every single load.
    """
    return load_yaml_dict(
        hass.config.path(CONFIGURATION_YAML_FILENAME),
        Secrets(Path(hass.config.config_dir)),
    )


def _is_already_migrated(hass: HomeAssistant) -> bool:
    """A prior run of this same flow already wrote both files - only remains true until the
    user removes the now-dead legacy notify: block (which stops notify.py from re-raising the
    issue at all)."""
    if not os.path.exists(hass.config.path(SUPERNOTIFY_YAML_FILENAME)):
        return False
    try:
        parsed = _load_configuration_yaml_dict(hass)
    except Exception:
        return False
    return DOMAIN in parsed


class SupernotifyLegacyYamlRepairFlow(RepairsFlow):
    """Migrate delivery/transports/scenarios/recipients/cameras/action_groups/snooze out
    of the legacy `notify: - platform: supernotify` YAML block into a new top-level
    `supernotify:` key (typically `supernotify: !include supernotify.yaml`).
    """

    def __init__(self, legacy_config: dict[str, Any]) -> None:
        self._legacy_config = legacy_config
        self._original_configuration_yaml: str | None = None

    async def async_step_init(self, user_input: dict[str, str] | None = None) -> RepairsFlowResult:
        if await self.hass.async_add_executor_job(_is_already_migrated, self.hass):
            return await self.async_step_already_migrated()
        return await self.async_step_confirm()

    async def async_step_already_migrated(self, user_input: dict[str, str] | None = None) -> RepairsFlowResult:
        # No explicit issue deletion needed - the repairs flow manager deletes it automatically
        # once any step returns async_create_entry.
        if user_input is not None:
            return self.async_create_entry(data={})
        return self.async_show_form(step_id="already_migrated")

    async def async_step_confirm(self, user_input: dict[str, str] | None = None) -> RepairsFlowResult:
        if user_input is None:
            return self.async_show_form(step_id="confirm")

        # Serialize the whole check-write-reload sequence against a second concurrent attempt
        # at this same flow (double submit, two admin sessions) - file writes below aren't
        # otherwise atomic, and HA's own per-entry setup_lock only protects a single entry's
        # setup/reload, not this flow's file I/O.
        async with _async_get_migration_lock(self.hass):
            # Validate before touching anything - if configuration.yaml is already broken,
            # stop rather than risk compounding an existing problem.
            baseline_error = await async_check_ha_config_file(self.hass)
            if baseline_error is not None:
                _LOGGER.warning("SUPERNOTIFY Migration aborted, configuration.yaml already invalid: %s", baseline_error)
                self._async_raise_manual_migration_issue("baseline_invalid")
                return self.async_show_form(step_id="confirm", errors={"base": "baseline_invalid"})

            # Validated here, on the event loop, rather than inside _write_files (which runs in
            # the executor): cv.template - used by cv.CONDITIONS_SCHEMA to coerce a bare Jinja
            # string condition (e.g. a scenario's `conditions: ["{{ ... }}"]` shorthand) - needs
            # the event-loop-bound hass context to do that; off the event loop it can't find it
            # and rejects an otherwise perfectly valid bare-string condition.
            migrated = _extract_yaml_only_config(self._legacy_config)
            try:
                SUPERNOTIFY_YAML_SCHEMA(migrated)
                recipients = [RECIPIENT_SCHEMA(r) for r in ensure_list(self._legacy_config.get(CONF_RECIPIENTS))]
                # kept as they were written, since the validated ones can hold templates
                transports: dict[str, dict[str, Any]] = dict(self._legacy_config.get(CONF_TRANSPORTS) or {})
                for transport in transports.values():
                    TRANSPORT_SCHEMA(transport)
            except vol.Invalid as err:
                _LOGGER.warning("SUPERNOTIFY Legacy config failed validation, not migrating: %s", err)
                self._async_raise_manual_migration_issue("migrated_config_invalid")
                return self.async_show_form(step_id="confirm", errors={"base": "migrated_config_invalid"})

            write_error = await self.hass.async_add_executor_job(self._write_files, migrated)
            if write_error is not None:
                self._async_raise_manual_migration_issue(write_error)
                return self.async_show_form(step_id="confirm", errors={"base": write_error})

            # Validate again post-write - the baseline is known-good, so any failure here was
            # caused by our own edit and gets rolled back.
            after_error = await async_check_ha_config_file(self.hass)
            if after_error is not None:
                await self.hass.async_add_executor_job(self._rollback)
                _LOGGER.warning("SUPERNOTIFY Migration rolled back, configuration.yaml became invalid: %s", after_error)
                self._async_raise_manual_migration_issue("validation_failed")
                return self.async_show_form(step_id="confirm", errors={"base": "validation_failed"})

            ir.async_delete_issue(self.hass, DOMAIN, MANUAL_MIGRATION_ISSUE_ID)
            await self._async_finish_migration(recipients, transports)
            return self.async_create_entry(data={})

    def _async_raise_manual_migration_issue(self, reason_key: str) -> None:
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            MANUAL_MIGRATION_ISSUE_ID,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=MANUAL_MIGRATION_ISSUE_ID,
            translation_placeholders={"reason": _MANUAL_MIGRATION_REASONS.get(reason_key, reason_key)},
        )

    def _write_files(self, migrated: dict[str, Any]) -> str | None:
        """Write supernotify.yaml and append the include line to configuration.yaml.

        `migrated` is already validated (see async_step_confirm - validation needs the event
        loop, this method doesn't have it). Blocking file I/O - runs in the executor. Returns
        an error-translation-key string on failure (nothing written), None on success
        (self._original_configuration_yaml is set, letting _rollback restore it if the
        post-write config-check fails).
        """
        supernotify_yaml_path = self.hass.config.path(SUPERNOTIFY_YAML_FILENAME)
        if os.path.exists(supernotify_yaml_path):
            return "supernotify_yaml_exists"

        configuration_yaml_path = self.hass.config.path(CONFIGURATION_YAML_FILENAME)
        try:
            with open(configuration_yaml_path, encoding="utf-8") as config_file:
                original_text = config_file.read()
        except OSError as err:
            _LOGGER.warning("SUPERNOTIFY Could not read %s: %s", configuration_yaml_path, err)
            return "configuration_yaml_unreadable"

        try:
            parsed = _load_configuration_yaml_dict(self.hass)
        except Exception:
            parsed = {}
        if DOMAIN in parsed:
            return "supernotify_key_exists"

        try:
            save_yaml(supernotify_yaml_path, migrated)
        except OSError as err:
            _LOGGER.warning("SUPERNOTIFY Could not write %s: %s", supernotify_yaml_path, err)
            return "write_failed"

        new_text = original_text if original_text.endswith("\n") else original_text + "\n"
        new_text += f"\n{DOMAIN}: !include {SUPERNOTIFY_YAML_FILENAME}\n"
        try:
            with open(configuration_yaml_path, "w", encoding="utf-8") as config_file:
                config_file.write(new_text)
        except OSError as err:
            _LOGGER.warning("SUPERNOTIFY Could not write %s: %s", configuration_yaml_path, err)
            os.remove(supernotify_yaml_path)
            return "write_failed"

        self._original_configuration_yaml = original_text
        return None

    def _rollback(self) -> None:
        supernotify_yaml_path = self.hass.config.path(SUPERNOTIFY_YAML_FILENAME)
        if os.path.exists(supernotify_yaml_path):
            os.remove(supernotify_yaml_path)
        if self._original_configuration_yaml is not None:
            configuration_yaml_path = self.hass.config.path(CONFIGURATION_YAML_FILENAME)
            with open(configuration_yaml_path, "w", encoding="utf-8") as config_file:
                config_file.write(self._original_configuration_yaml)

    async def _async_finish_migration(
        self, recipients: list[dict[str, Any]], transports: dict[str, dict[str, Any]]
    ) -> None:
        """Reload the migrated YAML immediately (no restart needed), and make sure an entry
        exists to own it - preserving a custom `name:` (-> notify.<name>) from the legacy
        config, since that's what determines the actual registered action name, along with any
        template_path/media_path/etc and archive/dupe_check/housekeeping settings the legacy
        config carried. The legacy recipients and transports become the entry's subentries."""
        if not self.hass.config_entries.async_entries(DOMAIN):
            from homeassistant.config_entries import SOURCE_IMPORT

            await self.hass.config_entries.flow.async_init(
                DOMAIN, context={"source": SOURCE_IMPORT}, data=self._legacy_config
            )
        else:
            async_sync_entry_from_legacy_config(self.hass, self._legacy_config)
        entry = self.hass.config_entries.async_entries(DOMAIN)[0]
        _async_merge_legacy_recipients(self.hass, entry, recipients)
        async_add_recipient_subentries(self.hass, entry, recipients)
        async_add_transport_subentries(self.hass, entry, transports)

        await async_reload_yaml_config_and_entries(self.hass)


def _async_merge_legacy_recipients(
    hass: HomeAssistant, entry: SupernotifyConfigEntry, recipients: list[dict[str, Any]]
) -> None:
    """Keep what the legacy config set for people already listed, as everyone discovered is once the entry is
    set up, though anything set for them in the UI since wins"""
    existing = {s.unique_id: s for s in entry.subentries.values() if s.subentry_type == SUBENTRY_TYPE_RECIPIENT}
    for recipient in recipients:
        if (subentry := existing.get(recipient_key(recipient))) is None:
            continue
        # one only discovered has nothing but who they are, where the form always sets more
        only_discovered = not set(subentry.data) - {CONF_PERSON, CONF_USER_ID, CONF_ALIAS}
        data = {**subentry.data, **recipient} if only_discovered else {**recipient, **subentry.data}
        title = subentry_title(hass, SUBENTRY_TYPE_RECIPIENT, str(data.get(CONF_ALIAS) or subentry.title))
        hass.config_entries.async_update_subentry(entry, subentry, data=data, title=title)


async def async_create_fix_flow(hass: HomeAssistant, issue_id: str, data: dict[str, Any] | None) -> RepairsFlow:
    """Create the repair flow for the legacy_yaml_config issue."""
    _ = hass, issue_id
    legacy_config_json = (data or {}).get("legacy_config")
    legacy_config = json.loads(legacy_config_json) if isinstance(legacy_config_json, str) else {}
    return SupernotifyLegacyYamlRepairFlow(legacy_config)
