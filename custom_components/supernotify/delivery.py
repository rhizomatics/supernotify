from __future__ import annotations

import logging
from enum import StrEnum, auto
from typing import TYPE_CHECKING, Any

from homeassistant.const import (
    ATTR_DEVICE_ID,
    ATTR_FRIENDLY_NAME,
    ATTR_NAME,
    CONF_ACTION,
    CONF_ALIAS,
    CONF_CONDITIONS,
    CONF_DEBUG,
    CONF_ENABLED,
    CONF_NAME,
    CONF_OPTIONS,
    CONF_TARGET,
)
from homeassistant.core import callback

from custom_components.supernotify.target import Target, TargetEntityCategory

from .common import ensure_list
from .const import (
    ATTR_ENABLED,
    ATTR_LAST_OUTCOME,
    ATTR_LAST_SENT_AT,
    ATTR_LAST_SKIP_REASON,
    ATTR_MOBILE_APP_ID,
    ATTR_TRANSPORT_ENABLED,
    CONF_DATA,
    CONF_DEFAULT_INCLUSION,
    CONF_DELIVERY_DEFAULTS,
    CONF_FALLBACK,
    CONF_INCLUSION,
    CONF_LOAD,
    CONF_MESSAGE,
    CONF_NOTIFY_ENTITY,
    CONF_OCCUPANCY,
    CONF_TARGET_REQUIRED,
    CONF_TARGET_USAGE,
    CONF_TEMPLATE,
    CONF_TITLE,
    CONF_TRACKING,
    CONF_TRANSPORT,
    CONF_VOICE_OCCUPANCY,
    INCLUSION_DEFAULT,
    INCLUSION_EXPLICIT,
    INCLUSION_FALLBACK,
    INCLUSION_FALLBACK_ON_ERROR,
    RESERVED_DELIVERY_NAMES,
)
from .model import ConditionVariables, DeliveryConfig, SelectionRule, TransportFeature
from .options import (
    OPTION_DATA_KEYS_EXCLUDE_RE,
    OPTION_DATA_KEYS_INCLUDE_RE,
    OPTION_DATA_KEYS_SELECT,
    OPTION_DEVICE_AREA_SELECT,
    OPTION_DEVICE_DISCOVERY,
    OPTION_DEVICE_DOMAIN,
    OPTION_DEVICE_LABEL_SELECT,
    OPTION_DEVICE_MANUFACTURER_SELECT,
    OPTION_DEVICE_MODEL_SELECT,
    OPTION_DEVICE_OS_SELECT,
    OPTION_TARGET_CATEGORIES,
    OPTION_TARGET_INCLUDE_RE,
    OPTION_TARGET_SELECT,
    SELECT_EXCLUDE,
    SELECT_INCLUDE,
)
from .static_config import TRANSPORT_NAMES

if TYPE_CHECKING:
    import datetime as dt

    from homeassistant.helpers.typing import ConfigType

    from custom_components.supernotify.hass_api import TrackedDeviceDetails
    from custom_components.supernotify.transport import Transport

    from .binary_sensor import SupernotifyLegacyBinarySensor
    from .context import Context
    from .schema import ConditionsFunc

_LOGGER = logging.getLogger(__name__)


class DeliveryProvenance(StrEnum):
    DEFAULT_STANDARD = auto()
    EXTRA_STANDARD = auto()
    CONFIG = auto()


class Delivery(DeliveryConfig):
    def __init__(
        self,
        name: str,
        conf: ConfigType,
        transport: Transport,
        provenance: DeliveryProvenance = DeliveryProvenance.CONFIG,
    ) -> None:
        conf = conf or {}
        self.name: str = name
        self.provenance: DeliveryProvenance = provenance
        self.transport: Transport = transport
        self._raw_conf: ConfigType = conf
        # whether this delivery's own config explicitly declared `inclusion:` (or its
        # deprecated `selection:` alias, already normalised to `inclusion` by schema.py's
        # cv.deprecated() before this runs) - as opposed to merely inheriting the transport's
        # own bare default. A deliberate `inclusion: default` on a delivery someone configured
        # themselves is trusted at face value for implicit selection (see
        # DeliveryRegistry.implicit_deliveries), unlike a standard delivery's inherited default.
        self.explicit_inclusion: bool = CONF_INCLUSION in conf
        transport_defaults: DeliveryConfig = self.transport.delivery_defaults
        super().__init__(conf, delivery_defaults=transport_defaults)
        # deprecated option aliases must be rewritten before anything below reads self.options
        self.migrate_config()
        if isinstance(self.target, Target):
            # a value set directly on this delivery's own `target:` is exclusively scoped to
            # it - unlike a blended notification-level target list - so it's safe to claim an
            # unqualified value (no shape a validator recognises) for this transport. (The
            # isinstance check, not just a None check, is deliberate: a test double `Mock()`
            # transport can leave `self.target` as an auto-mocked attribute rather than None.)
            self.target = self.reclassify_unqualified_target(self.target)
        # as configured, which enabled can be overridden from at runtime by the delivery switch
        self.config_enabled: bool = conf.get(CONF_ENABLED, self.transport.config_enabled)
        self.enabled: bool = self.config_enabled
        # deliveries to try, in order, if this one fails - see Notification._fall_back()
        self.fallback: list[str] = list(conf.get(CONF_FALLBACK) or [])
        # following up once sent, e.g. confirm_receipt - see Notification.confirm_receipt_for()
        self.tracking: dict[str, Any] = conf.get(CONF_TRACKING) or {}
        self.notify_entity: str | None = conf.get(CONF_NOTIFY_ENTITY)
        # set once its notify entity is made, see exposed_notify_entities() in notify.py
        self.notify_entity_id: str | None = None
        # set by the registry when another delivery lists this one in its `fallback:`
        self.is_fallback: bool = False
        self.conditions: ConditionsFunc | None = None
        self.transport_data: dict[str, Any] = {}
        # how the latest live notification went for this delivery - see record_outcome()
        self.last_sent_at: dt.datetime | None = None
        self.last_outcome: str | None = None
        self.last_skip_reason: str | None = None
        if self.options.get(OPTION_TARGET_SELECT):
            self.target_selector: SelectionRule | None = SelectionRule(self.options.get(OPTION_TARGET_SELECT))
        else:
            self.target_selector = None

    async def initialize(self, context: Context) -> bool:
        self.check_lost_implicit_inclusion(context)
        errors = await self.validate_config(context)
        self.discover_devices(context)
        self.transport_data = self.transport.setup_delivery_options(self.options, self.name)
        return errors == 0

    def migrate_config(self) -> None:
        """Rewrite deprecated option aliases in place. Called from `__init__`, before

        anything else reads `self.options` - unlike the checks in `validate_config()` and
        `check_lost_implicit_inclusion()`, this never needs `Context`, so there's no reason
        to defer it to `initialize()` and risk a constructed-but-not-initialized `Delivery`
        (as in many unit tests) seeing the pre-migration option name.
        """
        # v1.9.0
        if (
            OPTION_DATA_KEYS_INCLUDE_RE in self.options or OPTION_DATA_KEYS_EXCLUDE_RE in self.options
        ) and not self.options.get(OPTION_DATA_KEYS_SELECT):
            _LOGGER.warning(
                "SUPERNOTIFY Deprecated use of data_keys_include_re/data_keys_exclude_re options - use data_keys_select"
            )
            self.options[OPTION_DATA_KEYS_SELECT] = {
                SELECT_INCLUDE: self.options.get(OPTION_DATA_KEYS_INCLUDE_RE),
                SELECT_EXCLUDE: self.options.get(OPTION_DATA_KEYS_EXCLUDE_RE),
            }
        # v1.9.0
        if OPTION_TARGET_INCLUDE_RE in self.options and not self.options.get(OPTION_TARGET_SELECT):
            _LOGGER.warning("SUPERNOTIFY Deprecated use of target_include_re option - use target_select")
            self.options[OPTION_TARGET_SELECT] = {SELECT_INCLUDE: self.options.get(OPTION_TARGET_INCLUDE_RE)}

    def check_lost_implicit_inclusion(self, context: Context) -> None:
        """v2.11.0: flag a behaviour change that can't be silently auto-upgraded, unlike

        `migrate_config()`'s option aliases - we can't know what inclusion the user actually
        wants, so this only raises a repair issue for them to act on. Needs `Context`
        (`delivery_registry.default_inclusion`, `hass_api.raise_issue`), so - like
        `validate_config()` - it's deferred to `initialize()` rather than run from `__init__`,
        to avoid raising issues for a `Delivery` that's constructed but never initialized (as
        in many unit tests).
        """
        if (
            self.provenance == DeliveryProvenance.CONFIG
            and CONF_INCLUSION not in self._raw_conf
            and INCLUSION_DEFAULT not in self.inclusion
            and context.delivery_registry.default_inclusion is None
        ):
            _LOGGER.info(
                "SUPERNOTIFY Delivery %s has no explicit inclusion, but transport %s no longer defaults to "
                "'default' - it will not fire implicitly",
                self.name,
                self.transport.name,
            )
            context.hass_api.raise_issue(
                f"delivery_{self.name}_lost_implicit_inclusion",
                issue_key="delivery_lost_implicit_inclusion",
                issue_map={"delivery": self.name, "transport": self.transport.name},
                learn_more_url="https://supernotify.rhizomatics.org.uk/configuration/deliveries/",
            )

    async def validate_config(self, context: Context) -> int:
        """Genuine per-delivery validation - as opposed to the version-history migration

        concerns in `migrate_config()` and `check_lost_implicit_inclusion()`. Each failure is
        raised as a repair issue and counted, so `DeliveryRegistry` can drop this delivery
        rather than run it in a state nobody asked for.
        """
        errors = 0
        if self.name in TRANSPORT_NAMES and self.transport.name != self.name:
            _LOGGER.warning(
                "SUPERNOTIFY Delivery %s is a reserved name for the standard delivery of %s transport",
                self.name,
                self.name,
            )
            context.hass_api.raise_issue(
                f"delivery_{self.name}_reserved_name",
                issue_key="delivery_reserved_name",
                issue_map={"delivery": self.name},
                learn_more_url="https://supernotify.rhizomatics.org.uk/configuration/deliveries/",
            )
        if self.name in RESERVED_DELIVERY_NAMES:
            _LOGGER.warning("SUPERNOTIFY Delivery uses reserved word %s", self.name)
            context.hass_api.raise_issue(
                f"delivery_{self.name}_reserved_name",
                issue_key="delivery_reserved_name",
                issue_map={"delivery": self.name},
                learn_more_url="https://supernotify.rhizomatics.org.uk/configuration/deliveries/",
            )
            errors += 1
        if not self.transport.validate_action(self.action):
            _LOGGER.warning("SUPERNOTIFY Invalid action definition for delivery %s (%s)", self.name, self.action)
            context.hass_api.raise_issue(
                f"delivery_{self.name}_invalid_action",
                issue_key="delivery_invalid_action",
                issue_map={"delivery": self.name, "action": self.action or ""},
                learn_more_url="https://supernotify.rhizomatics.org.uk/configuration/deliveries/",
            )
            errors += 1

        if self.conditions_config:
            try:
                self.unload_conditions()
                self.conditions = await context.hass_api.build_conditions(
                    self.conditions_config, validate=True, strict=True, name=self.name
                )
                passed = True
                exception = ""
            except Exception as e:
                passed = False
                exception = str(e)
            if not passed:
                _LOGGER.warning("SUPERNOTIFY Invalid delivery conditions for %s: %s", self.name, self.conditions_config)
                context.hass_api.raise_issue(
                    f"delivery_{self.name}_invalid_condition",
                    issue_key="delivery_invalid_condition",
                    issue_map={"delivery": self.name, "condition": str(self.conditions_config), "exception": exception},
                    learn_more_url="https://supernotify.rhizomatics.org.uk/configuration/deliveries/",
                )
                errors += 1
        return errors

    def discover_devices(self, context: Context) -> None:
        if self.options.get(OPTION_DEVICE_DISCOVERY, False):
            for domain in self.options.get(OPTION_DEVICE_DOMAIN, []):
                discovered: int = 0
                added: int = 0
                for d in context.hass_api.discover_devices(
                    domain,
                    device_model_select=SelectionRule(self.options.get(OPTION_DEVICE_MODEL_SELECT)),
                    device_manufacturer_select=SelectionRule(self.options.get(OPTION_DEVICE_MANUFACTURER_SELECT)),
                    device_os_select=SelectionRule(self.options.get(OPTION_DEVICE_OS_SELECT)),
                    device_area_select=SelectionRule(self.options.get(OPTION_DEVICE_AREA_SELECT)),
                    device_label_select=SelectionRule(self.options.get(OPTION_DEVICE_LABEL_SELECT)),
                ):
                    discovered += 1
                    if self.target is None:
                        self.target = Target()
                    if domain == "mobile_app":
                        mobile_app: TrackedDeviceDetails | None = context.hass_api.mobile_app_by_device_id(d.device_id)
                        if mobile_app and mobile_app.action:
                            mobile_app_id = mobile_app.mobile_app_id if mobile_app else None
                            if mobile_app_id and mobile_app_id not in self.target.mobile_app_ids:
                                _LOGGER.debug(
                                    f"SUPERNOTIFY Found mobile {d.model} device {d.device_name} for {domain}, id {d.device_id}"
                                )
                                self.target.extend(ATTR_MOBILE_APP_ID, mobile_app_id)
                                added += 1
                        else:
                            _LOGGER.debug(
                                f"SUPERNOTIFY Skipped mobile without notify entity {d.device_name}, id {d.device_id}"
                            )
                    else:
                        if d.device_id not in self.target.device_ids:
                            _LOGGER.debug(
                                "SUPERNOTIFY Found %s device %s for %s, id %s",
                                d.model,
                                d.device_name,
                                domain,
                                d.device_id,
                            )
                            self.target.extend(ATTR_DEVICE_ID, d.device_id)
                            added += 1

                _LOGGER.info(
                    f"SUPERNOTIFY {self.name} Device discovery for {domain} found {discovered} devices, added {added}"
                )

    @property
    def target_categories(self) -> list[str | TargetEntityCategory]:
        """The target categories this delivery accepts - the query point for "what does this

        delivery support", so callers never need to look at `Transport` and `OPTION_TARGET_
        CATEGORIES` separately. For every transport other than `generic`, this is direct
        delegation to `self.transport.target_categories` (a delivery rarely needs to widen
        what its transport understands). `generic` is the bring-your-own-categories
        transport - it declares nothing itself, so a delivery's own `OPTION_TARGET_CATEGORIES`
        (e.g. a made-up "slack_channel" category) is what actually defines its categories.

        The configured list is listed first, so it takes precedence as the reclassification
        fallback in `reclassify_unqualified_target()` when both are present.
        """
        configured = ensure_list(self.options.get(OPTION_TARGET_CATEGORIES))
        return [*configured, *self.transport.target_categories]

    def reclassify_unqualified_target(self, target: Target) -> Target:
        """Reclassify this delivery's uncategorised target values into its primary target

        category, since a value with no distinguishing shape (e.g. an MQTT topic, a Discord
        channel ID, or a made-up category for `generic`, like a Slack channel) would
        otherwise never survive `select_targets()` on its own. Left alone if this delivery's
        `target_categories` explicitly lists the uncategorised bucket itself - that's a
        deliberate choice to accept unqualified values exactly as they are - or if it has no
        plain-string category to fall back to at all.

        Only safe to call on a `Target` that is exclusively scoped to this one delivery - its
        own configured `target:`, or a per-delivery override - never on a blended,
        notification-level target list. There, an unqualified value must stay unclaimed
        rather than being guessed at: it could belong to a different delivery entirely, and
        claiming it here would leak it away from wherever it actually belongs.
        """
        unqualified = target.targets.get(Target.UNKNOWN_CUSTOM_CATEGORY)
        if not unqualified:
            return target
        declared = self.target_categories
        if Target.UNKNOWN_CUSTOM_CATEGORY in declared:
            return target
        primary = next((c for c in declared if isinstance(c, str)), None)
        if primary is None:
            # this target is exclusively scoped to this delivery (the safety precondition
            # above), so if there's genuinely nowhere for it to go, it's not a value meant
            # for a different delivery - it's just unmappable, and would otherwise be
            # dropped with no visible explanation
            _LOGGER.warning(
                "SUPERNOTIFY Delivery %s (%s) has no target category to accept unqualified target(s) %s - "
                "dropping. Known categories for this delivery: %s",
                self.name,
                self.transport.name,
                unqualified,
                [c if isinstance(c, str) else "entity_id" for c in declared] or "none",
            )
            return target
        result = target.safe_copy()
        result.targets.pop(Target.UNKNOWN_CUSTOM_CATEGORY, None)
        result.extend(primary, unqualified)
        return result

    def select_targets(self, target: Target) -> Target:
        return target.select(
            self.target_categories, (self.name, self.transport.name), self.transport.hass_api, self.target_selector
        )

    def unload_conditions(self) -> None:
        if self.conditions is not None:
            self.conditions.async_unload()
            self.conditions = None

    def evaluate_conditions(self, condition_variables: ConditionVariables) -> bool | None:
        if not self.enabled:
            return False
        if self.conditions is None:
            return True
        # TODO: reconsider hass_api injection
        return self.transport.hass_api.evaluate_conditions(self.conditions, condition_variables)

    def option(self, option_name: str, default: str | bool) -> str | bool:
        """Get an option value from delivery config or transport default options"""
        opt: str | bool | None = None
        if option_name in self.options:
            opt = self.options[option_name]
        if opt is None:
            _LOGGER.debug(
                "SUPERNOTIFY No default in delivery %s for option %s, setting to default %s",
                self.name,
                option_name,
                default,
            )
            opt = self.options[option_name] = default
        return opt

    def option_bool(self, option_name: str, default: bool = False) -> bool:
        return bool(self.option(option_name, default=default))

    def option_str(self, option_name: str) -> str:
        return str(self.option(option_name, default=""))

    def as_dict(self, **_kwargs: Any) -> dict[str, Any]:
        base = super().as_dict()
        base.update({
            CONF_NAME: self.name,
            CONF_ALIAS: self.alias,
            CONF_TRANSPORT: self.transport.name,
            CONF_TEMPLATE: self.template,
            CONF_MESSAGE: self.message,
            CONF_TITLE: self.title,
            CONF_ENABLED: self.enabled,
            CONF_OCCUPANCY: self.occupancy,
            CONF_CONDITIONS: self.conditions,
        })
        return base

    def record_outcome(self, outcome: str, at: dt.datetime, sent: bool = False, skip_reason: str | None = None) -> None:
        """Keep how the latest live notification went for this delivery: `outcome` is success,
        error or skipped, `sent` whether anything actually went out (so `last_sent_at` moves on),
        and `skip_reason` why it was skipped or suppressed. Shown on the delivery switch."""
        self.last_outcome = outcome
        self.last_skip_reason = skip_reason
        if sent:
            self.last_sent_at = at

    def attributes(self) -> dict[str, Any]:
        """For exposure as entity state"""
        attrs: dict[str, Any] = {
            ATTR_NAME: self.name,
            ATTR_ENABLED: self.enabled,
            CONF_TRANSPORT: self.transport.name,
            # a delivery is only used while its transport is enabled too
            ATTR_TRANSPORT_ENABLED: self.transport.enabled,
            CONF_ACTION: self.action,
            CONF_OPTIONS: self.options,
            CONF_INCLUSION: self.inclusion,
            CONF_TARGET: self.target,
            CONF_TARGET_REQUIRED: self.target_required,
            CONF_TARGET_USAGE: self.target_usage,
            CONF_DATA: self.data,
            CONF_DEBUG: self.debug,
        }
        if self.fallback:
            # so a dashboard can show which deliveries stand in when this one fails
            attrs[CONF_FALLBACK] = self.fallback
        if self.alias:
            attrs[ATTR_FRIENDLY_NAME] = self.alias
        if self.last_sent_at is not None:
            attrs[ATTR_LAST_SENT_AT] = self.last_sent_at
        if self.last_outcome is not None:
            attrs[ATTR_LAST_OUTCOME] = self.last_outcome
        if self.last_skip_reason is not None:
            attrs[ATTR_LAST_SKIP_REASON] = self.last_skip_reason
        return attrs


class DeliveryRegistry:
    def __init__(
        self,
        deliveries: ConfigType | None = None,
        transport_configs: ConfigType | None = None,
        transport_types: list[type[Transport]] | dict[type[Transport], dict[str, Any]] | None = None,
        # for unit tests only
        transport_instances: list[Transport] | None = None,
        delivery_control: ConfigType | None = None,
    ) -> None:
        # raw configured deliveries
        self._config_deliveries: ConfigType = deliveries if isinstance(deliveries, dict) else {}
        # validated deliveries
        self._deliveries: dict[str, Delivery] = {}
        self.transports: dict[str, Transport] = {}
        self._transport_configs: ConfigType = transport_configs or {}
        # The deprecated delivery and transport binary_sensors, by unique_id - populated by
        # binary_sensor.py as each is added, only for an existing install that still has them
        self._entities: dict[str, SupernotifyLegacyBinarySensor] = {}

        self._transport_types: dict[type[Transport], dict[str, Any]]
        if isinstance(transport_types, list):
            self._transport_types = {t: {} for t in transport_types}
        else:
            self._transport_types = transport_types or {}
        # test harness support
        self._transport_instances: list[Transport] | None = transport_instances
        # the Delivery Control options, each None when not set, leaving transports' own defaults
        delivery_control = delivery_control or {}
        self.default_inclusion: str | None = delivery_control.get(CONF_DEFAULT_INCLUSION)
        self.voice_occupancy: str | None = delivery_control.get(CONF_VOICE_OCCUPANCY)

    async def initialize(self, context: Context) -> None:
        await self.initialize_transports(context)

    def unload_unused_transports(self) -> None:
        """Drop any transport that ended up with no delivery at all - explicit or auto-generated.

        Deliberately deferred until both initialize_transport_deliveries() (explicit) and
        build_standard_deliveries() (implicit) have run, rather than decided per-transport up
        front: whether a transport is worth having can only be known once the full, resolved
        set of deliveries exists - for a transport like `generic` (bring-your-own-action,
        entirely delivery-driven), there's no transport-level state to check in advance at all.
        """
        used_transport_names = {d.transport.name for d in self._deliveries.values()}
        for name in list(self.transports):
            if name not in used_transport_names:
                # routine for a transport never mentioned in config, only worth an info if it was
                level = logging.INFO if name in self._transport_configs else logging.DEBUG
                _LOGGER.log(level, "SUPERNOTIFY %s transport has no deliveries, unloading", name)
                del self.transports[name]

    def register_entity(self, unique_id: str, entity: SupernotifyLegacyBinarySensor) -> None:
        """Called by a delivery or transport binary_sensor's async_added_to_hass()."""
        self._entities[unique_id] = entity

    def unregister_entity(self, unique_id: str) -> None:
        """Called by a delivery or transport binary_sensor's async_will_remove_from_hass()."""
        self._entities.pop(unique_id, None)

    def legacy_entities(self) -> list[SupernotifyLegacyBinarySensor]:
        """Every registered delivery and transport binary_sensor - used by supernotify.refresh_entities."""
        return list(self._entities.values())

    @callback
    def async_refresh_entity(self, unique_id: str) -> None:
        """Re-publish one delivery or transport binary_sensor now, by its unique_id"""
        entity = self._entities.get(unique_id)
        if entity is not None:
            entity.async_write_ha_state()

    @property
    def deliveries(self) -> dict[str, Delivery]:
        return dict(self._deliveries.items())

    def resolve_name(self, name: str) -> str:
        """Backward compatibility for the original 'DEFAULT_x' auto-configured naming,
        long since replaced by plain transport names: a reference to the old 'DEFAULT_x'
        form resolves to the current 'x' delivery, if that's what actually exists now."""
        if name not in self._deliveries and name.startswith("DEFAULT_"):
            plain_name = name.removeprefix("DEFAULT_")
            if plain_name in self._deliveries:
                return plain_name
        return name

    @property
    def enabled_deliveries(self) -> dict[str, Delivery]:
        return {d: dconf for d, dconf in self._deliveries.items() if dconf.enabled}

    @property
    def disabled_deliveries(self) -> dict[str, Delivery]:
        return {d: dconf for d, dconf in self._deliveries.items() if not dconf.enabled}

    # Computed on each call, not cached at startup, so that a delivery enabled at runtime (by its
    # switch) is included just like one enabled in config. delivery.inclusion can also be
    # INCLUSION_BY_SCENARIO or INCLUSION_EXPLICIT to have it only used where asked for.

    @property
    def fallback_by_default_deliveries(self) -> list[Delivery]:
        return [d for d in self._deliveries.values() if d.enabled and INCLUSION_FALLBACK in d.inclusion]

    @property
    def fallback_on_error_deliveries(self) -> list[Delivery]:
        return [d for d in self._deliveries.values() if d.enabled and INCLUSION_FALLBACK_ON_ERROR in d.inclusion]

    @property
    def choosable_deliveries(self) -> dict[str, Delivery]:
        """Deliveries a notification can ask for - not ones only a scenario turns on, or only a fallback.
        What the action editor's Delivery list and the LLM tools offer."""
        return {
            name: d
            for name, d in self._deliveries.items()
            if {INCLUSION_DEFAULT, INCLUSION_EXPLICIT}.intersection(d.inclusion)
        }

    @property
    def implicit_deliveries(self) -> list[Delivery]:
        """Deliveries actually capable of implicit inclusion - for an auto-generated standard
        delivery, `default` inclusion alone isn't enough any more, its transport also has to
        declare a `unique_target_categories` or `fallback_target_categories` for
        `Notification.select_deliveries()` to ever actually match against; without one, a
        nominally `default` standard delivery (most transports that don't say otherwise)
        structurally can never be auto-selected, the same as an explicit-only one. A delivery
        whose own config explicitly declared `inclusion: default` (`Delivery.explicit_
        inclusion`) is exempt from that check - that's already a deliberate, explicit choice,
        not something merely inherited from the transport's now-universal bare `default`
        (`TransportConfig()`'s own constructor, `model.py` - `Transport.inclusion_mode` used to
        override this down to `explicit` for most transports; now that it's gone, every
        transport that doesn't declare categories or set its own `delivery_defaults.inclusion`
        nominally inherits `default` too, without it being a deliberate choice by anyone), so
        it's trusted at face value exactly as before this mechanism existed (e.g. a fixed-action
        `generic` delivery with no target concept at all, meant to fire on every notification).
        A delivery that leaves `inclusion:` unset entirely still goes through the category
        check, even though it inherits the same nominal `default` value - inheriting isn't
        choosing. This is the single source of truth for "implicit-capable" - both the actual
        selection logic and this reporting property (the action editor's implied default list,
        `enquire_implicit_deliveries`, diagnostics) read it."""
        return [
            d
            for d in self._deliveries.values()
            if d.enabled
            and INCLUSION_DEFAULT in d.inclusion
            and (d.explicit_inclusion or d.transport.unique_target_categories or d.transport.fallback_target_categories)
        ]

    def apply_delivery_control(self, transport: Transport, transport_config: ConfigType) -> None:
        """Give a transport's deliveries the Delivery Control defaults, where the transport's own
        YAML `delivery_defaults` doesn't set them. A delivery's own YAML still wins over both."""
        own: ConfigType = transport_config.get(CONF_DELIVERY_DEFAULTS) or {}
        defaults: DeliveryConfig = transport.delivery_defaults
        if self.default_inclusion and CONF_INCLUSION not in own:
            defaults.inclusion = [self.default_inclusion]
        if (
            self.voice_occupancy
            and CONF_OCCUPANCY not in own
            and transport.supported_features & TransportFeature.SPOKEN
        ):
            defaults.occupancy = self.voice_occupancy

    async def initialize_transports(self, context: Context) -> None:
        if self._transport_instances:
            """Used by configure_for_tests() and TestingContext to set transports to mocks or manually created fixtures"""
            for transport in self._transport_instances:
                self.transports[transport.name] = transport
                await transport.initialize()
                await self.initialize_transport_deliveries(context, transport)

        if self._transport_types:
            # production usage
            for transport_class, kwargs in self._transport_types.items():
                transport_config: ConfigType = self._transport_configs.get(transport_class.name, {})
                if not transport_config.get(CONF_LOAD, True):
                    # not just disabled: excluded entirely, so no deliveries or entities either
                    _LOGGER.debug("SUPERNOTIFY %s transport configured not to load", transport_class.name)
                    continue
                transport = transport_class(context, transport_config, **kwargs)
                self.apply_delivery_control(transport, transport_config)
                if not transport.is_viable(context.hass_api):
                    # quietly skip transports for integrations that aren't installed at all
                    level = (
                        logging.DEBUG
                        if transport.integration_domain
                        and not context.hass_api.integration_loaded(transport.integration_domain)
                        else logging.INFO
                    )
                    _LOGGER.log(
                        level, "SUPERNOTIFY %s transport has no viable configuration, not loaded", transport_class.name
                    )
                    continue
                self.transports[transport_class.name] = transport
                await transport.initialize()
                await self.initialize_transport_deliveries(context, transport)
                self.transports[transport_class.name] = transport

        unconfigured_deliveries = [dc for d, dc in self._config_deliveries.items() if d not in self._deliveries]
        for bad_del in unconfigured_deliveries:
            # presumably there was no transport for these
            context.hass_api.raise_issue(
                f"delivery_{bad_del.get(CONF_NAME)}_for_transport_{bad_del.get(CONF_TRANSPORT)}_failed_to_configure",
                issue_key="delivery_unknown_transport",
                issue_map={
                    "delivery": bad_del.get(CONF_NAME),
                    "transport": bad_del.get(CONF_TRANSPORT),
                    "transports": ", ".join(sorted(self.transports)),
                },
                learn_more_url="https://supernotify.rhizomatics.org.uk/configuration/deliveries/",
            )

        self.unload_unused_transports()
        for delivery in self._deliveries.values():
            for name in delivery.fallback:
                if name not in self._deliveries or name == delivery.name:
                    _LOGGER.warning(
                        "SUPERNOTIFY Delivery %s has fallback %s, which is not another delivery", delivery.name, name
                    )
                else:
                    self._deliveries[name].is_fallback = True
        _LOGGER.info("SUPERNOTIFY Configured deliveries %s", "; ".join(self._deliveries.keys()))

    async def initialize_transport_deliveries(self, context: Context, transport: Transport) -> None:
        """Validate and initialize deliveries at startup for this transport"""
        validated_deliveries: dict[str, Delivery] = {}
        configured_deliveries: dict[str, ConfigType] = {
            d: dc for d, dc in self._config_deliveries.items() if dc.get(CONF_TRANSPORT) == transport.name
        }
        # hackily put here, since build_standard_deliveries can have side-effect of updating default deliveries
        standard_deliveries: dict[str, ConfigType] = transport.build_standard_deliveries(context.hass_api)

        for d, dc in configured_deliveries.items():
            # don't care about ENABLED here since disabled deliveries can be overridden later
            delivery = Delivery(d, dc, transport, DeliveryProvenance.CONFIG)
            if not await delivery.initialize(context):
                _LOGGER.error(f"SUPERNOTIFY Ignoring configured delivery {d} with errors")
            else:
                validated_deliveries[d] = delivery

        # merge in remaining standard deliveries but allow local override
        for d, dc in standard_deliveries.items():
            if d in configured_deliveries:
                _LOGGER.info("SUPERNOTIFY Default standard delivery %s overridden by config", d)
            else:
                provenance = (
                    DeliveryProvenance.DEFAULT_STANDARD if d == transport.name else DeliveryProvenance.EXTRA_STANDARD
                )
                delivery = Delivery(d, dc, transport, provenance=provenance)

                if not await delivery.initialize(context):
                    _LOGGER.error(f"SUPERNOTIFY Ignoring standard delivery {d} with errors")
                else:
                    validated_deliveries[d] = delivery

        self._deliveries.update(validated_deliveries)

        _LOGGER.debug(
            "SUPERNOTIFY Validated transport %s, default action %s, valid deliveries: %s",
            transport.name,
            transport.delivery_defaults.action,
            [d for d in self._deliveries.values() if d.enabled and d.transport == transport],
        )
