"""Test fixture support"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
import os
import pathlib
import tempfile
import uuid
from collections import UserDict
from dataclasses import dataclass
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, cast
from unittest.mock import AsyncMock, Mock

from homeassistant import config_entries, setup
from homeassistant.components.mqtt.client import MQTT
from homeassistant.components.mqtt.models import DATA_MQTT, MqttData
from homeassistant.config_entries import ConfigEntries, ConfigEntryItems
from homeassistant.const import ATTR_ENTITY_ID, CONF_NAME, STATE_HOME
from homeassistant.core import (
    EventBus,
    HomeAssistant,
    ServiceCall,
    ServiceRegistry,
    State,
    StateMachine,
    SupportsResponse,
)
from homeassistant.helpers.device_registry import DeviceEntry, DeviceRegistry
from homeassistant.helpers.entity_registry import EntityRegistry, RegistryEntry
from homeassistant.helpers.issue_registry import IssueRegistry
from homeassistant.util import slugify
from homeassistant.util.yaml.loader import JSON_TYPE, parse_yaml

from custom_components.supernotify import DOMAIN as SUPERNOTIFY_DOMAIN
from custom_components.supernotify.archive import NotificationArchive
from custom_components.supernotify.common import DupeChecker
from custom_components.supernotify.const import (
    ATTR_USER_ID,
    CONF_ACTION_GROUPS,
    CONF_ARCHIVE,
    CONF_CAMERAS,
    CONF_DELIVERY,
    CONF_DELIVERY_CONTROL,
    CONF_DUPE_CHECK,
    CONF_MEDIA_PATH,
    CONF_MEDIA_STORAGE_DAYS,
    CONF_MEDIA_URL_PREFIX,
    CONF_PERSON,
    CONF_RECIPIENTS,
    CONF_SCENARIOS,
    CONF_TEMPLATE_PATH,
    CONF_TRANSPORT,
    TRANSPORT_VALUES,
)
from custom_components.supernotify.context import Context
from custom_components.supernotify.delivery import Delivery, DeliveryRegistry
from custom_components.supernotify.device import ATTR_OS_NAME, ATTR_OS_VERSION
from custom_components.supernotify.engine import TRANSPORTS
from custom_components.supernotify.hass_api import HomeAssistantAPI
from custom_components.supernotify.media_grab import MediaStorage
from custom_components.supernotify.notification import Notification
from custom_components.supernotify.people import PeopleRegistry
from custom_components.supernotify.scenario import ScenarioRegistry
from custom_components.supernotify.schema import ENTRY_OWNED_KEYS, FULL_CONFIG_SCHEMA, EnvelopeOutcome
from custom_components.supernotify.snoozer import Snoozer
from tests.components.supernotify.ha_testing import MockConfigEntry

from .doubles_lib import DummyService

if TYPE_CHECKING:
    from anyio import Path
    from homeassistant.helpers.typing import ConfigType

    from custom_components.supernotify.envelope import Envelope
    from custom_components.supernotify.transport import Transport

_LOGGER = logging.getLogger(__name__)

ENGLISH_TRANSLATIONS = (
    pathlib.Path(__file__).parents[3] / "custom_components" / "supernotify" / "translations" / "en.json"
)


async def english_translations(category: str) -> dict[str, str]:
    """Stand-in for HomeAssistantAPI.translations() on a mocked Home Assistant, which has no translation loader"""
    strings: dict[str, str] = json.loads(ENGLISH_TRANSLATIONS.read_text()).get(category, {})
    return {f"component.supernotify.{category}.{k}": v for k, v in strings.items() if isinstance(v, str)}


@dataclass
class ContextualError(Exception):
    exception: Exception
    label: str


def assert_json_round_trip(v, label=None):
    try:
        serialized: str = json.dumps(v)  # type:ignore[annotation-unchecked]
    except Exception as e:
        raise ContextualError(e, label or "unknown") from e
    try:
        deserialized: Any = json.loads(serialized)  # type:ignore[annotation-unchecked]
    except Exception as e:
        raise ContextualError(e, label or "unknown") from e
    assert deserialized, f"{label or 'unknown'} should be roundtrippable in json"


def assert_clean_notification(
    notobj: dict[str, Any] | Notification | None,
    expected_delivered: int | None = None,
    expected_skipped: int = 0,
    expected_deliveries: dict[str, int] | None = None,
    ignore_defaults: bool = True,
) -> None:
    notobj = notobj.__dict__ if isinstance(notobj, Notification) else notobj
    ignore_skipped: int = 0
    expected_suppressed: int = 0
    assert notobj is not None
    if expected_delivered is not None:
        assert notobj["delivered"] == expected_delivered
    elif expected_deliveries:
        assert notobj["delivered"] == sum(
            len(v.get(EnvelopeOutcome.SUCCESS, ())) for v in notobj["deliveries"].values()
        )  # type: ignore
    assert notobj["failed"] == 0

    delivered_total: int = 0
    for delivery, notdelobj in notobj.get("deliveries", {}).items():
        if (
            ignore_defaults
            and delivery.startswith("DEFAULT_")
            and (expected_deliveries is None or delivery not in expected_deliveries)
        ):
            if "skipped" in notdelobj:
                ignore_skipped += 1
            elif "suppressed" in notdelobj:
                expected_suppressed += len(notdelobj["suppressed"])
        elif EnvelopeOutcome.SUCCESS in notdelobj:
            delivered_total += len(notdelobj[EnvelopeOutcome.SUCCESS])
            if expected_deliveries is not None:
                assert len(notdelobj[EnvelopeOutcome.SUCCESS]) == expected_deliveries.get(delivery, 0)
        elif expected_delivered is not None and expected_delivered > 0:
            assert list(notdelobj.keys()) in ([], ["deliveries"])
        elif expected_delivered is not None:
            assert list(notdelobj.keys()) == []

    if expected_delivered:
        assert delivered_total == expected_delivered

    assert notobj["skipped"] == expected_skipped + ignore_skipped
    assert notobj["suppressed"] == expected_suppressed


class MockGroup:
    """Minimal stand-in for a HA group state, exposing members in the entity_id attribute as a tuple, as HA does"""

    def __init__(self, entities: list[str]) -> None:
        self.state = "on"
        self.attributes = {ATTR_ENTITY_ID: tuple(entities)}


class MockableHomeAssistant(HomeAssistant):
    config: ConfigEntries = Mock(spec=ConfigEntries)  # type: ignore
    services: ServiceRegistry = AsyncMock(spec=ServiceRegistry)
    bus: EventBus = Mock(spec=EventBus)
    # async_track_time_interval schedules on hass.loop, an instance attribute
    # not visible to Mock(spec=...): expose it here so timers can be registered
    loop: asyncio.AbstractEventLoop = Mock(spec=asyncio.AbstractEventLoop)


def load_config(v: str | dict | list | None, return_type: type = dict) -> JSON_TYPE:
    if isinstance(v, str):
        return cast("JSON_TYPE", parse_yaml(v))
    if not v:
        return return_type()
    return v


def first_envelope(notification: Notification, delivery: str) -> Envelope:
    return notification.deliveries[delivery][EnvelopeOutcome.SUCCESS][0]  # type: ignore


def _as_transport_type_dict(
    transport_types: list[type[Transport]] | dict[type[Transport], dict[str, Any]] | None,
) -> dict[type[Transport], dict[str, Any]]:
    if transport_types is None:
        return {}
    if isinstance(transport_types, dict):
        return dict(transport_types)
    return {cls: {} for cls in transport_types}


def _force_viable_class(cls: type[Transport]) -> type[Transport]:
    """A dynamic subclass whose is_viable() always returns True - not a class-level
    monkeypatch, so it can't leak between tests the way mutating `cls` itself would.

    Exists to let a transport's *explicit* delivery register despite failing real discovery
    (is_viable() can't see delivery-level config - see e.g. generic/email/chime's own
    is_viable() docstrings in production for the general shape of this problem). It must
    NOT also fabricate an auto-generated delivery out of nothing: most transports (per the
    contract in transport.py) trust is_viable() was already checked and no longer re-verify
    real discovery signals in build_standard_deliveries() themselves. So
    build_standard_deliveries() here re-checks the class's *real*, un-forced is_viable()
    first - a genuinely configured transport (real chime_aliases, a real direct-SMTP
    connection, ...) still auto-generates normally; one that only passes because of the
    forcing above does not.
    """

    def _build_standard_deliveries(self: Transport, hass_api: HomeAssistantAPI) -> dict[str, ConfigType]:
        if cls.is_viable(self, hass_api):
            return cls.build_standard_deliveries(self, hass_api)
        return {}

    return type(
        cls.__name__,
        (cls,),
        {"is_viable": lambda self, hass_api: True, "build_standard_deliveries": _build_standard_deliveries},
    )


def _resolve_transport_types(
    transport_types: list[type[Transport]] | dict[type[Transport], dict[str, Any]] | None,
    viable_transport_types: list[type[Transport]] | dict[type[Transport], dict[str, Any]] | None,
    configured_transport_names: set[str],
) -> dict[type[Transport], dict[str, Any]] | None:
    """Combine transport_types (real is_viable()) and viable_transport_types (assumed
    viable, for tests that just want to exercise a transport's mechanics) into one dict.

    A class from transport_types is also assumed viable if it has its own `transports:`
    config entry (in configured_transport_names) - explicitly configuring a transport is
    itself a strong signal it's meant to be used, same reasoning as viable_transport_types.
    """
    strict = _as_transport_type_dict(transport_types)
    assumed = _as_transport_type_dict(viable_transport_types)
    if not strict and not assumed:
        return None

    # keyed by transport name, not class, so viable_transport_types properly replaces
    # (rather than duplicate-registers alongside) the same transport from transport_types
    by_name: dict[str, tuple[type[Transport], dict[str, Any]]] = {}
    for cls, kwargs in strict.items():
        by_name[cls.name] = (_force_viable_class(cls) if cls.name in configured_transport_names else cls, kwargs)
    for cls, kwargs in assumed.items():
        by_name[cls.name] = (_force_viable_class(cls), kwargs)
    return dict(by_name.values())


class _EntityRegistryItems(UserDict[str, RegistryEntry]):
    """A plain dict standing in for EntityRegistryItems, with its lookup by device"""

    def get_entries_for_device_id(self, device_id: str, include_disabled_entities: bool = False) -> list[RegistryEntry]:
        return [e for e in self.values() if e.device_id == device_id]


class TestingContext(Context):
    """Build a test context and associated services for unit testing.

    All supernotify components are real and not mocked. HomeAssistant is optionally mocked.
    """

    __test__ = False

    def __init__(
        self,
        yaml: str | None = None,
        deliveries: ConfigType | str | None = None,
        scenarios: ConfigType | str | None = None,
        recipients: list[dict[str, Any]] | str | None = None,
        mobile_actions: ConfigType | str | None = None,
        transports: ConfigType | str | None = None,
        transport_instances: list[Transport] | None = None,
        transport_types: list[type[Transport]] | dict[type[Transport], dict[str, Any]] | None = None,
        viable_transport_types: list[type[Transport]] | dict[type[Transport], dict[str, Any]] | None = None,
        devices: list[tuple[str, str, bool]] | None = None,
        entities: dict[str, Any] | None = None,
        entity_platforms: dict[str, str] | None = None,
        hass_external_url: str | None = None,
        archive_config: ConfigType | str | None = None,
        homeassistant: HomeAssistant | None = None,
        services: dict[str, list[str] | list[dict[str, Any]]] | None = None,
        components: dict[str, dict[str, Any]] | None = None,
        media_path: Path | None = None,
        template_path: Path | None = None,
        **kwargs: Any,
    ) -> None:
        self.hass: HomeAssistant

        self.devices = {
            did: Mock(spec=DeviceEntry, id=did, disabled=False, discover=discover, identifiers=[(ddomain, did)])
            for ddomain, did, discover in devices or []
        }
        self.entities = entities or {}
        self.entity_platforms = entity_platforms or {}
        self.services: dict[str, Any] = {}

        raw_config: ConfigType = cast("ConfigType", load_config(yaml))
        # Some fixtures still embed the legacy notify-platform `name`/`platform` keys - neither
        # is part of FULL_CONFIG_SCHEMA any more (that platform is retired), so drop them here
        # rather than editing every fixture.
        raw_config.pop("name", None)
        raw_config.pop("platform", None)
        if deliveries:
            raw_config[CONF_DELIVERY] = load_config(deliveries)
        if recipients:
            raw_config[CONF_RECIPIENTS] = load_config(recipients, return_type=list)
        if scenarios:
            raw_config[CONF_SCENARIOS] = load_config(scenarios)
        if mobile_actions:
            raw_config[CONF_ACTION_GROUPS] = load_config(mobile_actions)
        if transports:
            raw_config[CONF_TRANSPORT] = load_config(transports)
        if archive_config:
            raw_config[CONF_ARCHIVE] = load_config(archive_config)
        if template_path:
            raw_config[CONF_TEMPLATE_PATH] = str(template_path)
        if media_path:
            raw_config[CONF_MEDIA_PATH] = str(media_path)
        if transport_instances:
            # left entirely alone - it's the caller's own responsibility to make an
            # already-constructed instance behave as it needs
            TRANSPORT_VALUES.extend([t.name for t in transport_instances])

        if transport_types:
            TRANSPORT_VALUES.extend([t.name for t in transport_types])
        if viable_transport_types:
            TRANSPORT_VALUES.extend([t.name for t in viable_transport_types])

        self.config = FULL_CONFIG_SCHEMA(raw_config)
        self.components = components

        if homeassistant is not None:  # real class or own mock
            self.hass = homeassistant
            _LOGGER.debug("TESTCONTEXT Real HomeAssistant")
        else:
            _LOGGER.debug("TESTCONTEXT Mock HomeAssistant")
            self.hass = Mock(spec=MockableHomeAssistant)
            self.hass.states = Mock(StateMachine)
            # a typical test install has a phone with a notify entity registered and a
            # media player, so notify_entity's/media_player's/tts's is_viable() (each gated
            # on at least one entity existing in their respective domain) behaves the same
            # as it would in a real house by default
            self.hass.states.async_entity_ids = lambda domain=None: {
                "notify": ["notify.mock_notify_target"],
                "media_player": ["media_player.mock_speaker"],
                "tts": ["tts.home_assistant_cloud"],
            }.get(domain, [])
            self.hass.services = Mock(ServiceRegistry)
            # explicit return_value=None: an unconfigured AsyncMock's awaited result is itself
            # an AsyncMock, not the None a real un-return_response'd service call gives back -
            # that fake response then leaks into CallRecord.service_response and trips up
            # production code (e.g. common.sanitize()'s hasattr(v, "contents") duck-typing)
            # with unawaited-coroutine warnings
            self.hass.services.async_call = AsyncMock(return_value=None)
            self.hass.services.async_services_for_domain = lambda domain: self.services.get(domain, {})
            self.hass.config.internal_url = "http://127.0.0.1:28123"
            self.hass.config.external_url = hass_external_url or "https://my.home"
            # Store (helpers.storage), used by load_storage()/save_storage(), needs a real path
            # here - an unconfigured Mock trips `Path(hass.config.config_dir)` with a TypeError,
            # which load_storage() logs as a misleading "Unable to load storage" warning
            self.hass.config.config_dir = tempfile.mkdtemp(prefix="supernotify_test_")
            # like a real Config.path(), relative to the config dir
            config_dir: str = self.hass.config.config_dir
            self.hass.config.path = lambda *path: os.path.join(config_dir, *path)
            self.hass.data = {}
            self.device_registry = AsyncMock(spec=DeviceRegistry)
            self.device_registry.devices = [dev for dev in self.devices.values() if dev.discover]
            self.device_registry.async_get = lambda did, **_kwargs: self.devices.get(did)
            self.hass.data["device_registry"] = self.device_registry
            self.entity_registry = AsyncMock(spec=EntityRegistry)
            self.entity_registry.async_get = lambda eid: (
                Mock(spec=RegistryEntry, platform=self.entity_platforms[eid]) if eid in self.entity_platforms else None
            )
            # a bare AsyncMock(spec=EntityRegistry).entities is an unconfigured Mock, not a
            # real (iterable) dict - entity_ids_for_platform() (alexa_devices, html5) would
            # crash on .entities.values() rather than just finding no match, without this
            self.entity_registry.entities = _EntityRegistryItems()

            self.hass.data["entity_registry"] = self.entity_registry
            self.hass.http = AsyncMock()
            self.issue_registry = AsyncMock(spec=IssueRegistry)
            self.hass.data["issue_registry"] = self.issue_registry
            self.hass.data[DATA_MQTT] = Mock(spec=MqttData)
            self.hass.data[DATA_MQTT].client = AsyncMock(spec=MQTT)
            self.hass.data[DATA_MQTT].client.connected = True
            self.hass.config_entries._entries = ConfigEntryItems(self.hass)
            # a typical test install is assumed to have every config-entry-based integration
            # transports check for in is_viable() (mobile_app, telegram_bot, mqtt, ...) - a
            # test after a specific transport's non-viability uses a real `hass` fixture with
            # MockConfigEntry instead (see test_transport_auto_configure.py), which bypasses
            # this mock hass path entirely
            # created before v2.11.0, so an old install, see Delivery.check_lost_implicit_inclusion()
            entry = Mock(data={}, created_at=dt.datetime(2026, 1, 1, tzinfo=dt.UTC))
            self.hass.config_entries.async_entries = lambda domain, **_kwargs: [entry]
            self.hass.loop_thread_id = 0
            self.hass.loop.time.return_value = 0.0

            for recipient in self.config.get(CONF_RECIPIENTS, []):
                if recipient.get(CONF_PERSON):
                    # explicit state=STATE_HOME: without it, an unconfigured Mock(spec=State)'s
                    # .state is itself a Mock rather than a str, and PeopleRegistry's
                    # _fetch_person_entity_state() (people.py) logs a misleading "Unexpected
                    # state" warning for every configured recipient - tests that care about a
                    # specific occupancy state already override this via set_state() below
                    self.entities[recipient.get(CONF_PERSON)] = Mock(spec=State, state=STATE_HOME, attributes=recipient)

            self.hass.states.get.side_effect = lambda v: self.entities.get(v)

            def set_state(entity_id, v, attributes=None):  # type: ignore[possibly-missing-attribute]
                self.entities.setdefault(entity_id, Mock(spec=State, state=v, attributes=attributes or {}))
                self.entities[entity_id].state = v
                if attributes:
                    self.entities[entity_id].attributes = attributes

            self.hass.states.set.side_effect = set_state
            self.hass.states.async_set.side_effect = set_state

        self.hass_external_url = hass_external_url
        if services:
            for domain, actions in services.items():
                self.services.setdefault(domain, {})
                for action_or_action_kwargs in actions:
                    if isinstance(action_or_action_kwargs, dict):
                        action = action_or_action_kwargs.pop("action", "test_action")
                        self.services[domain][action] = DummyService(
                            self.hass, domain, action, **action_or_action_kwargs
                        )
                    else:
                        self.services[domain][action_or_action_kwargs] = DummyService(
                            self.hass, domain, action_or_action_kwargs
                        )

        hass_api = HomeAssistantAPI(self.hass)
        if isinstance(self.hass, Mock):
            hass_api.translations = english_translations  # type: ignore[assignment,method-assign]  # ty: ignore[invalid-assignment]
        people_registry = PeopleRegistry(self.config.get(CONF_RECIPIENTS) or [], hass_api)
        scenario_registry = ScenarioRegistry(self.config.get(CONF_SCENARIOS) or {}, {}, people_registry)
        archive = NotificationArchive(self.config.get(CONF_ARCHIVE) or {}, hass_api)
        media_storage = MediaStorage(
            self.config.get(CONF_MEDIA_PATH),
            media_url_prefix=self.config.get(CONF_MEDIA_URL_PREFIX),
            days=self.config.get(CONF_MEDIA_STORAGE_DAYS, 7),
        )
        dupe_checker = DupeChecker(self.config.get(CONF_DUPE_CHECK, {}))
        transport_configs = self.config.get(CONF_TRANSPORT) or {}
        if transport_instances:
            resolved_transport_types = None
        else:
            # viable_transport_types *alone* means "just this transport" (a test
            # exercising it in isolation) - to add it on top of the full default set
            # instead, also pass transport_types=TRANSPORTS explicitly
            if transport_types is None and viable_transport_types is None:
                transport_types = TRANSPORTS
            resolved_transport_types = _resolve_transport_types(
                transport_types, viable_transport_types, set(transport_configs)
            )

        delivery_registry = DeliveryRegistry(
            deliveries=self.config.get(CONF_DELIVERY) or {},
            transport_instances=transport_instances or None,
            transport_types=resolved_transport_types,
            transport_configs=transport_configs,
            delivery_control=self.config.get(CONF_DELIVERY_CONTROL),
        )
        self.initialized: bool = False
        super().__init__(
            hass_api,
            people_registry,
            scenario_registry,
            delivery_registry,
            dupe_checker,
            archive,
            media_storage,
            Snoozer(),
            recipients=self.config.get(CONF_RECIPIENTS),
            mobile_actions=self.config.get(CONF_ACTION_GROUPS),
            cameras=self.config.get(CONF_CAMERAS),
            template_path=self.config.get(CONF_TEMPLATE_PATH),
            **kwargs,
        )

    async def test_initialize(self, transport_instances: list[Transport] | None = None) -> None:
        if transport_instances:
            super().configure_for_tests(transport_instances)
        await self.initialize()
        self.hass_api.initialize()
        if self.hass_external_url:
            self.hass_api.external_url = self.hass_external_url
        await self.people_registry.initialize()
        await self.archive.initialize()
        await self.media_storage.initialize(self.hass_api)
        await self.delivery_registry.initialize(self)
        await self.scenario_registry.initialize(self.delivery_registry, self.mobile_actions, self.hass_api)
        if self.components and not isinstance(self.hass, Mock):
            for component_name, component_def in self.components.items():
                if component_name not in self.hass.config.components:
                    await setup.async_setup_component(self.hass, component_name, component_def)
            await self.hass.async_block_till_done()

        self.initialized = True

    def transport(self, transport_name: str, force: bool = False) -> Transport:
        """Get a transport by name.

        By default, requires it to actually be registered (raises KeyError otherwise) - a
        transport that failed to register (not is_viable() and no explicit delivery for it)
        should fail the test loudly, not silently swap in a bare, unregistered stand-in.
        Pass force=True for a test that wants a bare instance regardless - e.g. one
        unit-testing is_viable()/auto_configure() itself, where "not registered" is the
        point being tested.
        """
        if self.initialized and not force:
            return self.delivery_registry.transports[transport_name]
        return next(t for t in TRANSPORTS if t.name == transport_name)(self)

    def delivery(self, delivery_name: str) -> Delivery:
        return self.delivery_registry.deliveries[delivery_name]

    def delivery_config(self, delivery_name: str) -> dict[str, Any]:
        return self.config.get(CONF_DELIVERY, {}).get(delivery_name)

    def add_delivery(self, delivery_name: str, transport: str, **kwargs: Any) -> None:
        self.delivery_registry._config_deliveries[delivery_name] = {
            CONF_NAME: delivery_name,
            CONF_TRANSPORT: transport,
            **kwargs,
        }
        if self.initialized:
            delivery = Delivery(delivery_name, {CONF_TRANSPORT: transport, **kwargs}, self.transport(transport))
            self.delivery_registry.deliveries[delivery_name] = delivery


def set_state(
    hass_api: HomeAssistantAPI,
    entity_id: str,
    state: str | int | bool,
    attributes: dict[str, Any] | None = None,
) -> None:
    """Set an entity state from test code, which may or may not be inside the hass event loop"""
    states = hass_api._hass.states
    if hass_api.in_hass_loop():
        states.async_set(entity_id, str(state), attributes=attributes)
    else:
        states.set(entity_id, str(state), attributes=attributes)


async def setup_supernotify(hass: HomeAssistant, config: dict[str, Any]) -> None:
    """Set up Supernotify from a test config combining the top-level YAML with settings like
    `archive`, which go to the config entry as options, as the options flow would set them"""
    options: dict[str, Any] = {key: config[key] for key in ENTRY_OWNED_KEYS if key in config}
    if options:
        MockConfigEntry(domain=SUPERNOTIFY_DOMAIN, data={}, options=options).add_to_hass(hass)
    yaml_config: dict[str, Any] = {key: value for key, value in config.items() if key not in ENTRY_OWNED_KEYS}
    assert await setup.async_setup_component(hass, SUPERNOTIFY_DOMAIN, {SUPERNOTIFY_DOMAIN: yaml_config})
    await hass.async_block_till_done()


def register_mobile_app(
    hass_api: HomeAssistantAPI | None,
    person: str | None = "person.test_user",
    manufacturer: str = "xUnit",
    model: str = "PyTest001",
    device_name: str = "phone01",
    domain: str = "mobile_app",
    source: str = "unit_test",
    os_name: str = "iOS",
    user_id: str | None = None,
    os_version: str | None = None,
) -> DeviceEntry | None:
    """person=None registers the device against a bare user_id, with no Person entity at all -
    as real HA mobile_app itself only requires a User (see CONF_USER_ID in const.py). A user_id
    must then be supplied explicitly, since there's no person state to read or store it on."""
    if hass_api is None:
        _LOGGER.warning("Unable to mess with HASS config entries for mobile app faking")
        return None
    # set_state(hass_api, person, "home")
    existing: State | None = hass_api.get_state(person) if person else None
    if existing and existing.attributes and ATTR_USER_ID in existing.attributes:
        user_id = existing.attributes[ATTR_USER_ID]
    elif person:
        user_id = user_id or str(uuid.uuid1())
        attrs = dict(existing.attributes) if existing and existing.attributes else {}
        attrs[ATTR_USER_ID] = user_id
        set_state(hass_api, person, "home", attributes=attrs)
    else:
        user_id = user_id or str(uuid.uuid1())

    config_entry = config_entries.ConfigEntry(
        domain=domain,
        data={ATTR_USER_ID: user_id, ATTR_OS_NAME: os_name, **({ATTR_OS_VERSION: os_version} if os_version else {})},
        version=1,
        minor_version=1,
        unique_id=None,
        options=None,
        title=device_name,
        source=source,
        discovery_keys=MappingProxyType({}),
        subentries_data=None,
    )
    try:
        hass_api._hass.config_entries._entries[config_entry.entry_id] = config_entry
        hass_api._hass.config_entries._entries._domain_index.setdefault(config_entry.domain, []).append(config_entry)
    except Exception as e:
        _LOGGER.warning("Unable to mess with HASS config entries for mobile app faking: %s", e)

    device_slug: str = slugify(device_name)
    if person:
        if not existing or "device_trackers" not in existing.attributes:
            set_state(
                hass_api,
                person,
                "home",
                attributes={"user_id": user_id, "device_trackers": [f"device_tracker.mobile_app_{device_slug}"]},
            )
        else:
            trackers: list[str] = [f"device_tracker.mobile_app_{device_slug}"]
            trackers.extend(existing.attributes.get("device_trackers", []))
            set_state(hass_api, person, "home", attributes={"user_id": user_id, "device_trackers": trackers})

    device_registry = hass_api.device_registry()
    device_entry = None
    if device_registry:
        device_entry = device_registry.async_get_or_create(
            config_entry_id=config_entry.entry_id,
            manufacturer=manufacturer,
            model=model,
            name=device_name,
            identifiers={(domain, f"device-id_{device_slug}")},
        )

    if hass_api._hass.services and device_entry:

        def fake_service(service: ServiceCall) -> None:
            _LOGGER.debug("Fake service called with service call: %s", service)

        # device.name seems to be derived from title, not the name supplied here
        hass_api._hass.services.async_register(
            "notify",
            slugify(f"mobile_app_{device_name}"),
            service_func=fake_service,
            supports_response=SupportsResponse.NONE,
        )
    entity_registry: EntityRegistry | None = hass_api.entity_registry()
    if entity_registry and device_entry:
        entity_registry.async_get_or_create(
            "device_tracker", "mobile_app", device_name, suggested_object_id=device_slug, device_id=device_entry.id
        )
    hass_api.devices.build_mobile_app_cache()
    return device_entry


def register_device(
    hass_api: HomeAssistantAPI | None = None,
    device_id: str = "00001111222233334444555566667777",
    domain: str = "unit_testing",
    domain_id: str = "test_01",
    title: str = "test fixture",
    model: str | None = None,
    manufacturer: str | None = None,
    identifiers: Any = None,  # ruff: ignore[any-type]
) -> DeviceEntry | None:
    config_entry = config_entries.ConfigEntry(
        domain=domain,
        data={},
        version=1,
        minor_version=1,
        unique_id=device_id,
        options=None,
        title=title,
        source="",
        discovery_keys=MappingProxyType({}),
        subentries_data=None,
    )
    if hass_api is None:
        _LOGGER.warning("Unable to mess with HASS config entries for device registry")
        return None
    try:
        hass_api._hass.config_entries._entries[config_entry.entry_id] = config_entry
        hass_api._hass.config_entries._entries._domain_index.setdefault(config_entry.domain, []).append(config_entry)
    except Exception as e:
        _LOGGER.warning("Unable to mess with HASS config entries for device registry: %s", e)
    device_registry = hass_api.device_registry()
    device_entry = None
    if device_registry:
        device_entry = device_registry.async_get_or_create(
            config_entry_id=config_entry.entry_id,
            model=model,
            manufacturer=manufacturer,
            identifiers=identifiers or {(domain, f"{domain_id}")},
        )
    return device_entry


def serialize_form(schema: Any) -> list[dict[str, Any]]:  # ruff: ignore[any-type]
    """A form's schema as Home Assistant sends it to the frontend - with probatio where Home
    Assistant uses it (2026.10 on), and voluptuous_serialize before that"""
    import importlib

    from homeassistant.helpers import config_validation as cv
    from homeassistant.helpers import data_entry_flow

    serializer = (
        importlib.import_module("probatio").to_field_list
        if hasattr(data_entry_flow, "probatio")
        else importlib.import_module("voluptuous_serialize").convert
    )
    return cast("list[dict[str, Any]]", serializer(schema, custom_serializer=cv.custom_serializer))
