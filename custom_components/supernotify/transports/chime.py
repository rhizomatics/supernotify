from __future__ import annotations

import logging
from abc import abstractmethod
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, ClassVar, cast

from homeassistant.components.notify.const import ATTR_MESSAGE, ATTR_TITLE
from homeassistant.const import (  # ATTR_VARIABLES from script.const has import issues
    ATTR_DEVICE_ID,
    ATTR_ENTITY_ID,
    CONF_ALIAS,
    CONF_DOMAIN,
    CONF_TARGET,
)
from homeassistant.exceptions import NoEntitySpecifiedError
from homeassistant.helpers import config_validation as cv

from custom_components.supernotify.compat import humanize, vol
from custom_components.supernotify.const import (
    ATTR_MEDIA,
    ATTR_PRIORITY,
    CONF_DATA,
    CONF_DURATION,
    CONF_INCLUSION,
    CONF_TARGET_USAGE,
    CONF_TUNE,
    CONF_VOLUME,
    INCLUSION_EXPLICIT,
    OPTIONS_CHIME_DOMAINS,
    RE_DEVICE_ID,
    TARGET_USE_FIXED,
    TARGET_USE_ON_NO_DELIVERY_TARGETS,
    TRANSPORT_CHIME,
)
from custom_components.supernotify.model import (
    DebugTrace,
    SelectionRule,
    SuppressionReason,
    TargetRequired,
    TransportConfig,
    TransportFeature,
)
from custom_components.supernotify.options import (
    OPTION_DEVICE_DISCOVERY,
    OPTION_DEVICE_DOMAIN,
    OPTION_DEVICE_MODEL_SELECT,
    OPTION_TARGET_SELECT,
    SELECT_EXCLUDE,
    DeliveryOption,
)
from custom_components.supernotify.schema import DATA_SCHEMA, TARGET_SCHEMA
from custom_components.supernotify.target import Target, TargetEntityCategory
from custom_components.supernotify.transport import Transport

if TYPE_CHECKING:
    from homeassistant.helpers.typing import ConfigType

    from custom_components.supernotify.envelope import Envelope
    from custom_components.supernotify.hass_api import HomeAssistantAPI

# kept in sync with RE_VALID_CHIME below and this transport's target_categories property
CHIME_ENTITY_DOMAINS = ["switch", "script", "group", "rest_command", "siren", "media_player"]
RE_VALID_CHIME = r"(switch|script|group|rest_command|siren|media_player)\.[A-Za-z0-9_]+"

# extra standard delivery grouping every siren - see build_standard_deliveries() below
STANDARD_DELIVERY_SIREN_ALL = f"{TRANSPORT_CHIME}_siren_all"

_LOGGER = logging.getLogger(__name__)

# device-registry scan (see Devices.discover_devices), independent of whether
# AlexaDevicesTransport itself is currently viable/loaded - HA doesn't reliably prune
# device registry entries when a config entry is unloaded, so chime can keep finding and
# targeting alexa_devices devices after that transport has gone away
DEVICE_DOMAINS = ["alexa_devices"]

OPTION_CHIME_ALIASES = "chime_aliases"
CHIME_ALIASES_SCHEMA = vol.Schema({
    vol.Required(OPTION_CHIME_ALIASES, default=dict): vol.Schema({
        cv.string: vol.Schema({
            cv.string: vol.Any(
                vol.Any(None, cv.string),
                vol.Schema({
                    vol.Optional(CONF_ALIAS): cv.string,
                    vol.Optional(CONF_DOMAIN): vol.In(OPTIONS_CHIME_DOMAINS),
                    vol.Optional(CONF_TUNE): cv.string,
                    vol.Optional(CONF_DATA): DATA_SCHEMA,
                    vol.Optional(CONF_VOLUME): float,
                    vol.Optional(CONF_TARGET): TARGET_SCHEMA,
                    vol.Optional(CONF_DURATION): cv.positive_int,
                }),
            )
        })
    })
})


@dataclass
class ActionCall:
    domain: str
    service: str
    action_data: dict[str, Any] | None = field(default_factory=dict)
    target_data: dict[str, Any] | None = field(default_factory=dict)


class ChimeTargetConfig:
    def __init__(
        self,
        entity_id: str | None = None,
        device_id: str | None = None,
        tune: str | None = None,
        duration: int | None = None,
        volume: float | None = None,
        data: dict[str, Any] | None = None,
        domain: str | None = None,
        **kwargs: Any,
    ) -> None:
        self.entity_id: str | None = entity_id
        self.device_id: str | None = device_id
        self.domain: str | None = None
        self.entity_name: str | None = None
        if self.entity_id and "." in self.entity_id:
            self.domain, self.entity_name = self.entity_id.split(".", 1)
        elif self.device_id:
            self.domain = domain
        else:
            _LOGGER.warning(
                "SUPERNOTIFY Invalid chime target, entity_id: %s, device_id %s, tune:%s", entity_id, device_id, tune
            )
            raise NoEntitySpecifiedError("ChimeTargetConfig target must be entity_id or device_id")
        if kwargs:
            _LOGGER.warning("SUPERNOTIFY ChimeTargetConfig ignoring unexpected args: %s", kwargs)
        self.volume: float | None = volume
        self.tune: str | None = tune
        self.duration: int | None = duration
        self.data: dict[str, Any] | None = data or {}

    def as_dict(self, **kwargs: Any) -> dict[str, Any]:
        return {
            "entity_id": self.entity_id,
            "device_id": self.device_id,
            "domain": self.domain,
            "tune": self.tune,
            "duration": self.duration,
            "volume": self.volume,
            "data": self.data,
        }

    def __repr__(self) -> str:
        """Return a developer-oriented string representation of this ChimeTargetConfig"""
        if self.device_id is not None:
            return f"ChimeTargetConfig(device_id={self.device_id})"
        return f"ChimeTargetConfig(entity_id={self.entity_id})"


class MiniChimeTransport:
    domain: str

    @abstractmethod
    def build(
        self,
        target_config: ChimeTargetConfig,
        action_data: dict[str, Any] | None = None,
        entity_name: str | None = None,
        envelope: Envelope | None = None,
        **_kwargs: Any,
    ) -> ActionCall | None:
        raise NotImplementedError()


class RestCommandChimeTransport(MiniChimeTransport):
    domain = "rest_command"

    def build(
        self,
        target_config: ChimeTargetConfig,
        action_data: dict[str, Any] | None = None,
        entity_name: str | None = None,
        envelope: Envelope | None = None,
        **_kwargs: Any,
    ) -> ActionCall | None:
        if entity_name is None:
            _LOGGER.warning("SUPERNOTIFY rest_command chime target requires entity")
            return None
        output_data = dict(target_config.data) if target_config.data else {}
        return ActionCall(self.domain, entity_name, action_data=output_data)


class SwitchChimeTransport(MiniChimeTransport):
    domain = "switch"

    def build(
        self,
        target_config: ChimeTargetConfig,
        action_data: dict[str, Any] | None = None,
        entity_name: str | None = None,
        envelope: Envelope | None = None,
        **_kwargs: Any,
    ) -> ActionCall | None:
        return ActionCall(self.domain, "turn_on", target_data={ATTR_ENTITY_ID: target_config.entity_id})


class SirenChimeTransport(MiniChimeTransport):
    domain = "siren"

    def build(
        self,
        target_config: ChimeTargetConfig,
        action_data: dict[str, Any] | None = None,
        entity_name: str | None = None,
        envelope: Envelope | None = None,
        **_kwargs: Any,
    ) -> ActionCall | None:
        output_data: dict[str, Any] = {}
        if target_config.tune:
            output_data["tone"] = target_config.tune
        if target_config.duration is not None:
            output_data["duration"] = target_config.duration
        if target_config.volume is not None:
            output_data["volume_level"] = target_config.volume
        return ActionCall(
            self.domain, "turn_on", action_data=output_data, target_data={ATTR_ENTITY_ID: target_config.entity_id}
        )


class ScriptChimeTransport(MiniChimeTransport):
    domain = "script"

    def build(
        self,
        target_config: ChimeTargetConfig,
        action_data: dict[str, Any] | None = None,
        entity_name: str | None = None,
        envelope: Envelope | None = None,
        **_kwargs: Any,
    ) -> ActionCall | None:
        if entity_name is None:
            _LOGGER.warning("SUPERNOTIFY Script chime target requires entity")
            return None
        if envelope is None:
            _LOGGER.warning("SUPERNOTIFY Script chime target requires envelope")
            return None
        variables: dict[str, Any] = dict(target_config.data or {})
        variables[ATTR_MESSAGE] = envelope.message
        variables[ATTR_TITLE] = envelope.title
        variables[ATTR_PRIORITY] = envelope.priority
        variables["chime_tune"] = target_config.tune
        variables["chime_volume"] = target_config.volume
        variables["chime_duration"] = target_config.duration
        output_data: dict[str, Any] = {"variables": variables}
        # use `turn_on` rather than direct call to run script in background
        return ActionCall(
            self.domain, "turn_on", action_data=output_data, target_data={ATTR_ENTITY_ID: target_config.entity_id}
        )


class AlexaDevicesChimeTransport(MiniChimeTransport):
    domain = "alexa_devices"

    def build(
        self,
        target_config: ChimeTargetConfig,
        action_data: dict[str, Any] | None = None,
        entity_name: str | None = None,
        envelope: Envelope | None = None,
        **_kwargs: Any,
    ) -> ActionCall | None:
        output_data: dict[str, Any] = {
            "device_id": target_config.device_id,
            "sound": target_config.tune,
        }
        return ActionCall(self.domain, "send_sound", action_data=output_data)


class MediaPlayerChimeTransport(MiniChimeTransport):
    domain = "media_player"

    def build(
        self,
        target_config: ChimeTargetConfig,
        action_data: dict[str, Any] | None = None,
        entity_name: str | None = None,
        envelope: Envelope | None = None,
        **_kwargs: Any,
    ) -> ActionCall | None:
        input_data = dict(target_config.data or {})
        if action_data:
            input_data.update(action_data)
        output_data: dict[str, Any] = {
            "media": {
                "media_content_type": input_data.get(ATTR_MEDIA, {"media_content_type": "sound"}).get(
                    "media_content_type", "sound"
                ),
                "media_content_id": target_config.tune,
            }
        }
        if input_data.get("enqueue") is not None:
            output_data["enqueue"] = input_data.get("enqueue")
        if input_data.get("announce") is not None:
            output_data["announce"] = input_data.get("announce")

        return ActionCall(
            self.domain, "play_media", action_data=output_data, target_data={ATTR_ENTITY_ID: target_config.entity_id}
        )


class ChimeTransport(Transport):
    name = TRANSPORT_CHIME
    declared_options: ClassVar[list[DeliveryOption]] = [
        DeliveryOption(OPTION_CHIME_ALIASES, "Custom chime device aliases and their per-domain tuning"),
    ]

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.mini_transports: dict[str, MiniChimeTransport] = {
            t.domain: t
            for t in [
                RestCommandChimeTransport(),
                SwitchChimeTransport(),
                SirenChimeTransport(),
                ScriptChimeTransport(),
                AlexaDevicesChimeTransport(),
                MediaPlayerChimeTransport(),
            ]
        }

    def setup_delivery_options(self, options: dict[str, Any], delivery_name: str) -> dict[str, Any]:
        if OPTION_CHIME_ALIASES in options:
            chime_aliases: ConfigType = build_aliases(options[OPTION_CHIME_ALIASES])
            if chime_aliases:
                _LOGGER.info("SUPERNOTIFY Set up %s chime aliases for %s", len(chime_aliases), delivery_name)
            else:
                _LOGGER.warning("SUPERNOTIFY Chime aliases for %s configured but not recognized", delivery_name)
        else:
            chime_aliases = {}
            _LOGGER.debug("SUPERNOTIFY No chime aliases configured for %s", delivery_name)
        return {"chime_aliases": chime_aliases}

    @property
    def supported_features(self) -> TransportFeature:
        return TransportFeature.SOUND

    def extra_attributes(self) -> dict[str, Any]:
        return {"mini_transports": [t.domain for t in self.mini_transports.values()]}

    @property
    def default_config(self) -> TransportConfig:
        config = super().default_config
        # usually has its own fixed default target configured (chime_aliases), so doesn't
        # need one resolved from the call - one of the few transports where this needs to
        # stay an explicit override rather than the inferred default
        config.delivery_defaults.target_required = TargetRequired.OPTIONAL
        # a person or email on the call (as a Frigate blueprint sends) has nothing to chime,
        # so fall back to the delivery's own target and discovered devices, which the
        # chime_aliases then apply to, rather than ending up with nothing
        config.delivery_defaults.target_usage = TARGET_USE_ON_NO_DELIVERY_TARGETS
        config.delivery_defaults.options = {
            OPTION_TARGET_SELECT: [RE_VALID_CHIME, RE_DEVICE_ID],
            OPTION_DEVICE_DISCOVERY: True,
            OPTION_DEVICE_DOMAIN: DEVICE_DOMAINS,
            OPTION_DEVICE_MODEL_SELECT: {SELECT_EXCLUDE: ["Speaker Group"]},
        }
        return config

    @property
    def other_target_categories(self) -> list[str | TargetEntityCategory]:
        # borrows several other domains' shapes directly rather than a category of its own -
        # see the roadmap note on making chime aliases into targets in their own right
        return [TargetEntityCategory(domain=CHIME_ENTITY_DOMAINS), ATTR_DEVICE_ID]

    def validate_action(self, action: str | None) -> bool:
        return action is None

    def is_viable(self, hass_api: HomeAssistantAPI) -> bool:
        # an explicit delivery can supply its own chime_aliases regardless of whether the
        # transport-level default is configured - is_viable() can't see delivery-level
        # config, so it can't rule that out; DeliveryRegistry prunes this transport
        # entirely once it's confirmed no delivery (explicit or auto) actually uses it
        return True

    def build_standard_deliveries(self, hass_api: HomeAssistantAPI) -> dict[str, ConfigType]:
        """Its own default (only if chime_aliases is configured - with none, there's
        nothing to map a tune/priority to a target), plus "..._siren_all" - all siren.*
        entities, regardless of chime_aliases: unlike the other chime domains,
        SirenChimeTransport.build() doesn't need a tune/alias mapping to call
        siren.turn_on, so this extra doesn't share the alias requirement."""
        deliveries: dict[str, ConfigType] = {}
        if OPTION_CHIME_ALIASES in self.delivery_defaults.options:
            deliveries[self.name] = {}
        siren_entity_ids = hass_api.entity_ids_for_domain("siren")
        if siren_entity_ids:
            deliveries[STANDARD_DELIVERY_SIREN_ALL] = {
                CONF_TARGET: {ATTR_ENTITY_ID: siren_entity_ids},
                CONF_INCLUSION: [INCLUSION_EXPLICIT],
                CONF_TARGET_USAGE: TARGET_USE_FIXED,
            }

        return deliveries

    async def deliver(self, envelope: Envelope, debug_trace: DebugTrace | None = None) -> bool:
        data: dict[str, Any] = {}
        data.update(envelope.delivery.data)
        data.update(envelope.data or {})
        target: Target = envelope.target

        # chime_repeat = data.pop("chime_repeat", 1)
        chime_tune: str | None = data.pop("chime_tune", None)
        chime_volume: float | None = data.pop("chime_volume", None)
        chime_duration: int | None = data.pop("chime_duration", None)

        _LOGGER.debug(
            "SUPERNOTIFY notify_chime: %s -> %s (delivery: %s, env_data:%s, dlv_data:%s)",
            chime_tune,
            target.entity_ids,
            envelope.delivery_name,
            envelope.data,
            envelope.delivery.data,
        )
        # expand groups
        expanded_targets = {
            e: ChimeTargetConfig(tune=chime_tune, volume=chime_volume, duration=chime_duration, entity_id=e)
            for e in self.hass_api.expand_group(target.entity_ids)
        }
        model_filter = SelectionRule(envelope.delivery.options.get(OPTION_DEVICE_MODEL_SELECT))

        expanded_targets.update({
            d: ChimeTargetConfig(tune=chime_tune, volume=chime_volume, duration=chime_duration, device_id=d)
            for d in target.device_ids
            if not (dev_entry := self.hass_api.find_device(d))
            or model_filter.match(dev_entry.model if isinstance(dev_entry.model, str) else None)
        })
        # resolve and include chime aliases
        expanded_targets.update(
            self.resolve_tune(
                chime_tune,
                envelope.delivery.transport_data.get("chime_aliases", {}),
                target,
                delivery_device_ids=envelope.delivery.target.device_ids if envelope.delivery.target else None,
            )
        )  # overwrite and extend

        chimes = 0
        if not expanded_targets:
            _LOGGER.info("SUPERNOTIFY Skipping chime, no targets")
            envelope.skip_reason = SuppressionReason.NO_TARGET
            return False
        if debug_trace:
            debug_trace.record_delivery_artefact(envelope.delivery.name, "expanded_targets", expanded_targets)

        for chime_entity_config in expanded_targets.values():
            _LOGGER.debug("SUPERNOTIFY Chime %s: %s", chime_entity_config.entity_id, chime_entity_config.tune)
            try:
                action_call: ActionCall | None = self.analyze_target(chime_entity_config, data, envelope)
                if action_call is not None:
                    if await self.call_action(
                        envelope,
                        qualified_action=f"{action_call.domain}.{action_call.service}",
                        action_data=action_call.action_data,
                        target_data=action_call.target_data,
                    ):
                        chimes += 1
                else:
                    _LOGGER.debug("SUPERNOTIFY Chime skipping incomplete service for %s", chime_entity_config.entity_id)
            except Exception as e:
                _LOGGER.error(
                    "SUPERNOTIFY Failed to chime %s: %s",
                    chime_entity_config.entity_id,
                    e,
                )
                if debug_trace:
                    debug_trace.record_delivery_exception(envelope.delivery.name, "chime_target", e)
        return chimes > 0

    def analyze_target(
        self, target_config: ChimeTargetConfig, data: dict[str, Any], envelope: Envelope
    ) -> ActionCall | None:

        if not target_config.entity_id and not target_config.device_id:
            _LOGGER.warning("SUPERNOTIFY Empty chime target")
            return None

        domain: str | None = None
        name: str | None = None

        # Alexa Devices use device_id not entity_id for sounds
        # TODO: use method or delivery config vs fixed local constant for domains
        if target_config.device_id is not None and DEVICE_DOMAINS:
            if target_config.domain is not None and target_config.domain in DEVICE_DOMAINS:
                _LOGGER.debug(f"SUPERNOTIFY Chime selected target {target_config.domain} for {target_config.device_id}")
                domain = target_config.domain
            else:
                domain = self.hass_api.devices.domain_for_device(target_config.device_id, DEVICE_DOMAINS)
                _LOGGER.debug(f"SUPERNOTIFY Chime selected device {domain} for {target_config.device_id}")
            if domain is not None and self.hass_api.devices.device_unavailable(target_config.device_id):
                # e.g. an Echo switched off at the plug, where the action would be accepted but play nothing
                _LOGGER.info("SUPERNOTIFY Chime skipping unavailable %s device %s", domain, target_config.device_id)
                return None

        elif target_config.entity_id and "." in target_config.entity_id:
            domain, name = target_config.entity_id.split(".", 1)
        if not domain:
            _LOGGER.warning("SUPERNOTIFY Unknown domain: %s", target_config)
            return None
        mini_transport: MiniChimeTransport | None = self.mini_transports.get(domain)
        if mini_transport is None:
            _LOGGER.warning(
                "SUPERNOTIFY No matching chime domain/tune: %s, target: %s, tune: %s",
                domain,
                target_config.entity_id,
                target_config.tune,
            )
            return None

        action_call: ActionCall | None = mini_transport.build(
            envelope=envelope, entity_name=name, action_data=data, target_config=target_config
        )
        _LOGGER.debug("SUPERNOTIFY analyze_chime->%s", action_call)

        return action_call

    def resolve_tune(
        self,
        tune_or_alias: str | None,
        chime_config: dict[str, Any],
        target: Target | None = None,
        delivery_device_ids: list[str] | None = None,
    ) -> dict[str, ChimeTargetConfig]:
        target_configs: dict[str, ChimeTargetConfig] = {}
        if tune_or_alias is not None:
            for alias_config in chime_config.get(tune_or_alias, {}).values():
                alias_target: Target | None = alias_config.get(CONF_TARGET, None)
                alias_kwargs: dict[str, Any] = {k: v for k, v in alias_config.items() if k != CONF_TARGET}
                # pass through variables or data if present
                if alias_target is not None:
                    target_configs.update({
                        t: ChimeTargetConfig(entity_id=t, **alias_kwargs)
                        for t in self.hass_api.expand_group(alias_target.entity_ids)
                    })
                    target_configs.update({
                        t: ChimeTargetConfig(device_id=t, **alias_kwargs) for t in alias_target.device_ids
                    })
                elif alias_config[CONF_DOMAIN] in DEVICE_DOMAINS:
                    # the alias is a target in its own right, so with no devices on the notification
                    # it sounds on the delivery's own (discovered) devices rather than nothing
                    devices: list[str] = (target.device_ids if target else []) or (delivery_device_ids or [])
                    bulk_apply = {
                        dev: ChimeTargetConfig(device_id=dev, **alias_kwargs)
                        for dev in devices
                        if dev not in target_configs  # don't overwrite existing specific targets
                    }
                    # TODO: Constrain to device domain
                    target_configs.update(bulk_apply)
                elif target is not None:
                    # bulk apply to all known target entities of this domain
                    bulk_apply = {
                        ent: ChimeTargetConfig(entity_id=ent, **alias_kwargs)
                        for ent in target.entity_ids
                        if ent.startswith(f"{alias_config[CONF_DOMAIN]}.")
                        and ent not in target_configs  # don't overwrite existing specific targets
                    }
                    target_configs.update(bulk_apply)
        _LOGGER.debug("SUPERNOTIFY transport_chime: Resolved tune %s to %s", tune_or_alias, target_configs)
        return target_configs


def build_aliases(src_config: ConfigType) -> ConfigType:
    dest_config: dict[str, Any] = {}
    try:
        validated: ConfigType = CHIME_ALIASES_SCHEMA({OPTION_CHIME_ALIASES: src_config})
        for alias, alias_config in validated[OPTION_CHIME_ALIASES].items():
            alias_config = alias_config or {}
            for domain_or_label, domain_config in alias_config.items():
                domain_config = domain_config or {}
                if isinstance(domain_config, str):
                    domain_config = {CONF_TUNE: domain_config}
                domain_config = cast("dict[str, Any]", domain_config)
                domain_config.setdefault(CONF_TUNE, alias)
                if domain_or_label in OPTIONS_CHIME_DOMAINS:
                    domain_config.setdefault(CONF_DOMAIN, domain_or_label)
                if CONF_DOMAIN not in domain_config and CONF_TARGET not in domain_config:
                    _LOGGER.warning(
                        "SUPERNOTIFY Chime alias %s ignoring %s, needs a domain or target", alias, domain_or_label
                    )
                    continue

                try:
                    if CONF_TARGET in domain_config:
                        domain_config[CONF_TARGET] = Target(domain_config[CONF_TARGET])
                        if not domain_config[CONF_TARGET].has_targets():
                            _LOGGER.warning("SUPERNOTIFY Chime alias %s has empty target", alias)
                        elif domain_config[CONF_TARGET].has_unknown_targets():
                            _LOGGER.warning("SUPERNOTIFY Chime alias %s has unknown targets", alias)
                    dest_config.setdefault(alias, {})
                    dest_config[alias][domain_or_label] = domain_config
                except Exception:
                    _LOGGER.exception("SUPERNOTIFY Chime alias %s has invalid target", alias)

    except vol.Invalid as ve:
        _LOGGER.error("SUPERNOTIFY Chime alias configuration error: %s", ve)
        _LOGGER.error("SUPERNOTIFY %s", humanize.humanize_error(src_config, ve))
    except Exception:
        _LOGGER.exception("SUPERNOTIFY Chime alias unexpected error")
    return dest_config
