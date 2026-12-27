from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, ClassVar

from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.helpers.typing import ConfigType

from custom_components.supernotify.const import (
    ATTR_DATA,
    ATTR_MESSAGE,
    ATTR_MOBILE_APP_ID,
    MANUFACTURER_APPLE,
    RE_MEDIA_PLAYER_ENTITY_ID,
    TRANSPORT_TTS,
)
from custom_components.supernotify.model import (
    DebugTrace,
    MessageOnlyPolicy,
    SelectionRule,
    SuppressionReason,
    TransportConfig,
    TransportFeature,
)
from custom_components.supernotify.options import (
    OPTION_DEVICE_DISCOVERY,
    OPTION_DEVICE_DOMAIN,
    OPTION_DEVICE_MANUFACTURER_SELECT,
    OPTION_MESSAGE_USAGE,
    OPTION_SIMPLIFY_TEXT,
    OPTION_STRIP_URLS,
    OPTION_TARGET_SELECT,
    SELECT_EXCLUDE,
    DeliveryOption,
)
from custom_components.supernotify.target import Target, TargetEntityCategory
from custom_components.supernotify.transport import Transport

if TYPE_CHECKING:
    from custom_components.supernotify.device import TrackedDeviceDetails
    from custom_components.supernotify.envelope import Envelope
    from custom_components.supernotify.hass_api import HomeAssistantAPI

_LOGGER = logging.getLogger(__name__)
RE_MOBILE_APP = r"(notify\.)?mobile_app_[a-z0-9_]+"
# fields of tts.speak, whose own constants are deprecated from 2027.1 and replacements only there from 2026.11
ATTR_CACHE = "cache"
ATTR_LANGUAGE = "language"
ATTR_OPTIONS = "options"
ATTR_MEDIA_PLAYER_ENTITY_ID = "media_player_entity_id"  # mypy flags up import from tts
OPTION_TTS_ENTITY_ID = "tts_entity_id"
# used when no `tts_entity_id` is configured, if present, else the first tts entity found
DEFAULT_TTS_ENTITY_ID = "tts.home_assistant_cloud"


class TTSTransport(Transport):
    """Notify via Home Assistant's built-in tts.speak action

    options:
        message_usage: standard | use_title | combine_title | message_only

    """

    name = TRANSPORT_TTS
    integration_domain = "tts"
    declared_options: ClassVar[list[DeliveryOption]] = [
        DeliveryOption(OPTION_TTS_ENTITY_ID, "The tts entity used to generate speech"),
    ]

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)

    @property
    def supported_features(self) -> TransportFeature:
        return TransportFeature.MESSAGE | TransportFeature.SPOKEN

    def validate_action(self, action: str | None) -> bool:
        """Allow default action to be overridden, such as tts.say or tts.cloud_speak"""
        return action is not None

    def is_viable(self, hass_api: HomeAssistantAPI) -> bool:
        if not hass_api.has_service("tts", "speak"):
            _LOGGER.debug("SUPERNOTIFY No tts.speak action available, `tts` transport not configured")
            return False
        if not hass_api.entity_ids_for_domain("media_player"):
            _LOGGER.debug("SUPERNOTIFY No media players available, `tts` transport not configured")
            return False
        return True

    def build_standard_deliveries(self, hass_api: HomeAssistantAPI) -> dict[str, ConfigType]:
        return {self.name: {}}

    @property
    def default_config(self) -> TransportConfig:
        config = super().default_config
        config.delivery_defaults.action = "tts.speak"
        # v1.8.1 added a FIRST selection rank here, remove for v2.11 since it seemed obsolete
        config.delivery_defaults.options = {
            OPTION_SIMPLIFY_TEXT: True,
            OPTION_STRIP_URLS: True,
            OPTION_MESSAGE_USAGE: MessageOnlyPolicy.STANDARD,
            OPTION_TARGET_SELECT: [RE_MEDIA_PLAYER_ENTITY_ID, RE_MOBILE_APP],
            OPTION_DEVICE_DISCOVERY: False,
            OPTION_DEVICE_DOMAIN: ["mobile_app"],
            OPTION_DEVICE_MANUFACTURER_SELECT: {SELECT_EXCLUDE: [MANUFACTURER_APPLE]},
        }
        return config

    @property
    def other_target_categories(self) -> list[str | TargetEntityCategory]:
        # media_player is ambiguous the same way as kodi/media/alexa_media_player's; mobile_app_id
        # is already mobile_push's unique category, but tts using it too (to speak via the app's
        # own TTS bridge, not to push-notify) doesn't drive auto-selection from `other`
        return [TargetEntityCategory(domain="media_player"), ATTR_MOBILE_APP_ID]

    async def deliver(self, envelope: Envelope, debug_trace: DebugTrace | None = None) -> bool:
        _LOGGER.debug("SUPERNOTIFY tts: %s", envelope.message)

        delivered: bool = False

        media_player_targets = envelope.target.entity_ids or []
        if media_player_targets:
            delivered = await self.call_media_players(envelope, media_player_targets)

        mobile_targets = envelope.target.mobile_app_ids or []
        if mobile_targets and await self.call_mobile_apps(envelope, mobile_targets):
            delivered = True
        return delivered

    async def call_media_players(self, envelope: Envelope, targets: list[str]) -> bool:
        action_data: dict[str, Any] = {ATTR_MESSAGE: envelope.message or ""}
        if ATTR_LANGUAGE in envelope.data:
            action_data[ATTR_LANGUAGE] = envelope.data[ATTR_LANGUAGE]
        if ATTR_CACHE in envelope.data:
            action_data[ATTR_CACHE] = envelope.data[ATTR_CACHE]
        if ATTR_OPTIONS in envelope.data:
            action_data[ATTR_OPTIONS] = envelope.data[ATTR_OPTIONS]
        if (envelope.delivery.action or "").partition(".")[2] != "speak":
            # legacy `<platform>_say` actions, like `tts.cloud_say`, target the media players directly
            return await self.call_action(envelope, action_data=action_data, target_data={ATTR_ENTITY_ID: targets})

        tts_entity_id: str | None = self.tts_entity_id(envelope)
        if tts_entity_id is None:
            _LOGGER.warning("SUPERNOTIFY tts: no tts entity found, set the `%s` option", OPTION_TTS_ENTITY_ID)
            envelope.skipped = 1
            envelope.skip_reason = SuppressionReason.NO_TARGET
            return False
        target_data: dict[str, Any] = {ATTR_ENTITY_ID: tts_entity_id}

        if targets and len(targets) == 1:
            action_data[ATTR_MEDIA_PLAYER_ENTITY_ID] = targets[0]
        else:
            # despite the docs, the tts code accepts a list of media_player entity ids
            action_data[ATTR_MEDIA_PLAYER_ENTITY_ID] = targets

        return await self.call_action(envelope, action_data=action_data, target_data=target_data)

    def tts_entity_id(self, envelope: Envelope) -> str | None:
        """The configured tts entity, or else Nabu Casa's if there is one, or else the first found"""
        configured: str | None = envelope.delivery.options.get(OPTION_TTS_ENTITY_ID)
        if configured:
            return configured
        available: list[str] = self.hass_api.entity_ids_for_domain("tts")
        if DEFAULT_TTS_ENTITY_ID in available:
            return DEFAULT_TTS_ENTITY_ID
        return available[0] if available else None

    async def call_mobile_apps(self, envelope: Envelope, targets: list[str]) -> bool:
        # "TTS" is the Companion App's trigger for speaking `tts_text`, not text to translate
        action_data: dict[str, Any] = {ATTR_MESSAGE: "TTS", ATTR_DATA: {"tts_text": envelope.message or ""}}
        if "media_stream" in envelope.data:
            action_data[ATTR_DATA]["media_stream"] = envelope.data["media_stream"]

        manufacturer_filter = SelectionRule(envelope.delivery.options.get(OPTION_DEVICE_MANUFACTURER_SELECT))
        at_least_one: bool = False
        for target in targets:
            mobile_info: TrackedDeviceDetails | None = self.context.hass_api.devices.mobile_app_by_id(target)
            if not mobile_info:
                _LOGGER.debug("SUPERNOTIFY Skipping unknown tts mobile app target: %s", target)
            elif not manufacturer_filter.match(mobile_info.manufacturer):
                _LOGGER.debug("SUPERNOTIFY Skipping tts target excluded by manufacturer filter: %s", mobile_info)
            else:
                full_target = target if Target.is_notify_entity(target) else f"notify.{target}"
                if await self.call_action(
                    envelope, qualified_action=full_target, action_data=action_data, implied_target=True
                ):
                    at_least_one = True
        return at_least_one
