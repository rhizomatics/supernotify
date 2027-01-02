from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from homeassistant.helpers.typing import ConfigType

from custom_components.supernotify import DOMAIN
from custom_components.supernotify.const import (
    ATTR_NOTIFICATION_ID,
    TRANSPORT_PERSISTENT,
)
from custom_components.supernotify.model import DebugTrace, TransportConfig, TransportFeature
from custom_components.supernotify.transport import Transport

if TYPE_CHECKING:
    from custom_components.supernotify.delivery import Delivery
    from custom_components.supernotify.envelope import Envelope
    from custom_components.supernotify.hass_api import HomeAssistantAPI

_LOGGER = logging.getLogger(__name__)


class PersistentTransport(Transport):
    name = TRANSPORT_PERSISTENT

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)

    @property
    def supported_features(self) -> TransportFeature:
        return TransportFeature.MESSAGE | TransportFeature.TITLE

    def replaces_tracked(self, delivery: Delivery) -> bool:
        return True

    @property
    def default_config(self) -> TransportConfig:
        config = super().default_config
        config.delivery_defaults.action = "persistent_notification.create"
        return config

    def is_viable(self, hass_api: HomeAssistantAPI) -> bool:
        # persistent_notification is always available in HA core, no integration to discover -
        # but a UI popup on every single notification would be intrusive, so require opt-in
        return True

    def build_standard_deliveries(self, hass_api: HomeAssistantAPI) -> dict[str, ConfigType]:
        return {self.name: {}}

    async def deliver(self, envelope: Envelope, debug_trace: DebugTrace | None = None) -> bool:
        data = envelope.data or {}

        notification_id = data.get(ATTR_NOTIFICATION_ID) or envelope.delivery.data.get(ATTR_NOTIFICATION_ID)
        if notification_id is None and envelope.tracker:
            # apart from any ID of the user's own, or of another integration
            notification_id = f"{DOMAIN}_{envelope.tracker}"
        action_data = envelope.core_action_data()
        if notification_id is not None:
            action_data["notification_id"] = notification_id

        return await self.call_action(envelope, action_data=action_data)
