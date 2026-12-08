from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from anyio import Path
from homeassistant.helpers.typing import ConfigType

if TYPE_CHECKING:
    from .archive import NotificationArchive
    from .common import DupeChecker
    from .media_grab import MediaStorage
    from .scenario import ScenarioRegistry
    from .snoozer import Snoozer

from .common import ensure_list
from .const import (
    CONF_CAMERA,
)
from .tracking import ReceiptTracker

if TYPE_CHECKING:
    from .delivery import DeliveryRegistry
    from .hass_api import HomeAssistantAPI
    from .people import PeopleRegistry
    from .transport import Transport


_LOGGER = logging.getLogger(__name__)


class Context:
    def __init__(
        self,
        hass_api: HomeAssistantAPI,
        people_registry: PeopleRegistry,
        scenario_registry: ScenarioRegistry,
        delivery_registry: DeliveryRegistry,
        dupe_checker: DupeChecker,
        archive: NotificationArchive,
        media_storage: MediaStorage,
        snoozer: Snoozer,
        recipients: list[dict[str, Any]] | None = None,
        mobile_actions: ConfigType | None = None,
        template_path: str | None = None,
        cameras: list[ConfigType] | None = None,
        caller_templates: bool = True,
        **kwargs: Any,
    ) -> None:
        self.delivery_registry: DeliveryRegistry = delivery_registry
        self.snoozer: Snoozer = snoozer
        self.dupe_checker = dupe_checker
        self.people_registry: PeopleRegistry = people_registry
        self.scenario_registry: ScenarioRegistry = scenario_registry
        self.archive: NotificationArchive = archive
        self.hass_api: HomeAssistantAPI = hass_api
        self.media_storage: MediaStorage = media_storage
        # deliveries waiting to hear they arrived, see tracking.py
        self.receipts: ReceiptTracker = ReceiptTracker(hass_api)

        self._recipients: list[dict[str, Any]] = ensure_list(recipients)
        self.mobile_actions: ConfigType = mobile_actions or {}
        # whether templates in the message and data of a notify call are rendered, as well as those in the configuration
        self.caller_templates: bool = caller_templates
        self.custom_template_path: Path | None = Path(template_path) if template_path else None

        self.cameras: dict[str, Any] = {c[CONF_CAMERA]: c for c in cameras} if cameras else {}
        if kwargs:
            _LOGGER.warning("SUPERNOTIFY Context threw away kwargs: %s", kwargs)

    async def initialize(self) -> None:
        if self.custom_template_path and not await self.custom_template_path.exists():
            _LOGGER.warning("SUPERNOTIFY Custom template path not found at %s", self.custom_template_path)
            self.custom_template_path = None

    def configure_for_tests(self, transport_instances: list[Transport] | None = None) -> None:
        self.delivery_registry._transport_instances = transport_instances
