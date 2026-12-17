from __future__ import annotations

import asyncio
import datetime
import io
import logging
import pathlib
import threading
from dataclasses import dataclass
from shutil import copytree
from typing import TYPE_CHECKING, Any
from unittest.mock import DEFAULT, AsyncMock, MagicMock, Mock, patch

import aiohttp
import pytest
import pytest_asyncio
import respx
from anyio import Path
from homeassistant.components.mqtt.client import MQTT
from homeassistant.components.mqtt.models import DATA_MQTT, MqttData
from homeassistant.components.notify.const import DOMAIN, NOTIFY_SERVICE_SCHEMA
from homeassistant.components.notify.legacy import BaseNotificationService
from homeassistant.components.person.const import DOMAIN as PERSON_DOMAIN
from homeassistant.config_entries import ConfigEntryItems
from homeassistant.const import (
    STATE_HOME,
    STATE_NOT_HOME,
)
from homeassistant.core import HassJob, HomeAssistant, ServiceRegistry, State, StateMachine, SupportsResponse, callback
from homeassistant.helpers.device_registry import DeviceRegistry
from homeassistant.helpers.entity_component import EntityComponent
from homeassistant.helpers.entity_registry import EntityRegistry
from homeassistant.helpers.issue_registry import IssueRegistry
from homeassistant.helpers.template import Template
from homeassistant.util import dt as dt_util
from homeassistant.util.async_ import get_scheduled_timer_handles
from pytest_httpserver import HTTPServer

from custom_components.supernotify.archive import NotificationArchive
from custom_components.supernotify.common import DupeChecker
from custom_components.supernotify.const import (
    CONF_MOBILE_APP_ID,
    CONF_MOBILE_DEVICES,
    CONF_MOBILE_DISCOVERY,
    CONF_PERSON,
)
from custom_components.supernotify.context import Context
from custom_components.supernotify.delivery import Delivery, DeliveryRegistry
from custom_components.supernotify.device import Devices
from custom_components.supernotify.hass_api import HomeAssistantAPI
from custom_components.supernotify.media_grab import MediaStorage
from custom_components.supernotify.people import PeopleRegistry
from custom_components.supernotify.scenario import Scenario, ScenarioRegistry
from custom_components.supernotify.snoozer import Snoozer
from custom_components.supernotify.transport import Transport
from custom_components.supernotify.transports.chime import ChimeTransport
from custom_components.supernotify.transports.email import EmailTransport
from custom_components.supernotify.transports.mobile_push import MobilePushTransport
from tests.components.supernotify.doubles_lib import MockCameraEntity, MockImageEntity
from tests.components.supernotify.ha_testing import get_test_config_dir

try:
    from pytest_homeassistant.plugins import (  # type: ignore[import-not-found,unused-ignore]
        INSTANCES,
        HASocketBlockedError,
        long_repr_strings,
    )
except ImportError:  # before 2026.11, see tests/components/supernotify/ha_testing.py
    from pytest_homeassistant_custom_component.plugins import (  # type: ignore[import-untyped,unused-ignore]
        INSTANCES,
        HASocketBlockedError,
        long_repr_strings,
    )
from tests.components.supernotify.hass_setup_lib import MockableHomeAssistant, english_translations

if TYPE_CHECKING:
    from collections.abc import Generator
    from ssl import SSLContext

_LOGGER = logging.getLogger(__name__)

# Quiet noisy upstream DEBUG chatter (bus event handling, event-loop teardown) so
# `--log-cli-level=DEBUG` surfaces supernotify's own logs instead of HA/asyncio internals.
logging.getLogger("homeassistant.core").setLevel(logging.INFO)
logging.getLogger("asyncio").setLevel(logging.INFO)
logging.getLogger("PIL").setLevel(logging.INFO)

IMAGE_PATH: Path = Path("tests") / "components" / "supernotify" / "fixtures" / "media"


@dataclass
class TestImage:
    __test__ = False
    contents: bytes
    path: Path
    ext: str
    mime_type: str


class DummyNotificationService(BaseNotificationService):
    """A test class for notification services."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.calls: list[tuple[str, str | None, str | None, dict[str, Any]]] = []
        # normally set by BaseNotificationService.async_setup(); _async_notify_message_service
        # reads it directly, so it must exist even though this double skips async_setup
        self.registered_targets = {}

    @callback
    async def async_send_message(
        self, message: str = "", title: str | None = None, target: str | None = None, **kwargs: dict[str, Any]
    ) -> None:
        self.calls.append((message, title, target, kwargs))


@pytest.fixture
def hass_config_dir(tmp_path_factory: pytest.TempPathFactory) -> str:
    """A throwaway Home Assistant config dir, so the media, archive and template paths, relative
    to it by default, leave nothing behind in the shared testing_config - apart from the test's
    own tmp_path, which tests use for media and archive directories of their own"""
    config_dir: pathlib.Path = tmp_path_factory.mktemp("hass_config")
    # pytest-homeassistant-custom-component ships a testing_config, while pytest-home-assistant
    # looks for one in the project's own tests, which this doesn't need
    if pathlib.Path(source := get_test_config_dir()).is_dir():
        copytree(source, config_dir, symlinks=True, dirs_exist_ok=True)
    return str(config_dir)


@pytest.fixture
def mock_device_registry() -> DeviceRegistry:
    mocked = Mock(spec=DeviceRegistry)
    mocked.devices = {}
    return mocked


@pytest.fixture
def mock_entity_registry() -> EntityRegistry:
    return Mock(spec=EntityRegistry)


@pytest.fixture
def mock_issue_registry() -> IssueRegistry:
    return Mock(spec=IssueRegistry)


@pytest.fixture
def mock_hass(
    mock_device_registry: DeviceRegistry,
    mock_entity_registry: EntityRegistry,
    mock_issue_registry: IssueRegistry,
    tmp_path: pathlib.Path,
) -> HomeAssistant:
    hass = Mock(spec=MockableHomeAssistant)
    hass.states = Mock(StateMachine)
    auto_discovered_entity_ids = ["supernotify.test_1", "supernotify.test_2"]
    # domain-blind: a real StateMachine.async_entity_ids(domain) only returns entities of that
    # domain, but this stub returns the same list regardless of `domain` - so it also feeds
    # find_people() (people.py, via entity_ids_for_domain(PERSON_DOMAIN)), auto-discovering
    # these two as extra person recipients whenever recipients_discovery isn't disabled
    hass.states.async_entity_ids.return_value = auto_discovered_entity_ids
    # unconfigured, states.get() returns a bare Mock whose .state is itself a Mock, not a str -
    # PeopleRegistry._fetch_person_entity_state() (people.py) then logs a misleading "Unexpected
    # state" warning for every person recipient a test configures (including the two above, via
    # the auto-discovery quirk noted there). Give person entities a real, valid state by default
    # (STATE_HOME, matching _fetch_person_entity_state()'s own "default to at home if unknown
    # tracker" fallback, so this changes no test's occupancy outcome) and leave every other
    # domain's lookup exactly as before by falling through to DEFAULT
    hass.states.get.side_effect = lambda entity_id: (
        State(entity_id, STATE_HOME)
        if entity_id.startswith(f"{PERSON_DOMAIN}.") or entity_id in auto_discovered_entity_ids
        else DEFAULT
    )
    hass.services = Mock(ServiceRegistry)
    # explicit return_value=None: an unconfigured AsyncMock's awaited result is itself an
    # AsyncMock, not the None a real un-return_response'd service call gives back - that fake
    # response then leaks into CallRecord.service_response and trips up production code (e.g.
    # common.sanitize()'s hasattr(v, "contents") duck-typing) with unawaited-coroutine warnings
    hass.services.async_call = AsyncMock(return_value=None)
    # unconfigured, async_services_for_domain() returns a bare Mock rather than a dict -
    # find_service() then blows up trying to iterate Mock().items() and silently swallows it,
    # logging a misleading "Unable to find service" warning instead of just finding none
    hass.services.async_services_for_domain = lambda _domain: {}
    hass.config.internal_url = "http://127.0.0.1:28123"
    hass.config.external_url = "https://my.home"
    # Store (helpers.storage), used by load_storage()/save_storage(), needs a real path here -
    # an unconfigured Mock trips `Path(hass.config.config_dir)` with a TypeError, which
    # load_storage() logs as a misleading "Unable to load storage" warning
    hass.config.config_dir = str(tmp_path)
    # like a real Config.path(), relative to the config dir
    hass.config.path = lambda *path: str(tmp_path.joinpath(*path))
    hass.data = {}
    hass.data["device_registry"] = mock_device_registry
    hass.data["entity_registry"] = mock_entity_registry
    hass.data["issue_registry"] = mock_issue_registry
    hass.data[DATA_MQTT] = Mock(spec=MqttData)
    hass.data[DATA_MQTT].client = AsyncMock(spec=MQTT)
    hass.data[DATA_MQTT].client.connected = True
    hass.config_entries._entries = ConfigEntryItems(hass)
    # a typical test install has a paired companion app, so mobile_push's auto_configure
    # (gated on a mobile_app config entry existing) behaves the same as it would in a real
    # house by default
    hass.config_entries.async_entries = lambda domain, **_kwargs: [Mock(data={})] if domain == "mobile_app" else []
    hass.loop_thread_id = "99999"
    hass.loop.time.return_value = 0.0  # timers (async_track_time_interval) do arithmetic on loop.time()
    # unconfigured, auth.async_get_users() awaits to a bare Mock, which async_real_user_ids()
    # (hass_api.py, feeding PeopleRegistry's User-only recipient auto-discovery) can't iterate -
    # no real HA users in this mocked house by default, same "give it a sensible default" as the
    # rest of this fixture, not the empty-Mock behavior Mock(spec=...) would otherwise leave in
    hass.auth = AsyncMock()
    hass.auth.async_get_users = AsyncMock(return_value=[])
    return hass


@pytest.fixture
def mock_people_registry(mock_hass_api: HomeAssistantAPI) -> PeopleRegistry:
    registry = Mock(spec=PeopleRegistry)
    registry.hass_api = mock_hass_api
    registry.devices_notified_by.return_value = set()
    registry.people = {
        "person.new_home_owner": {CONF_PERSON: "person.new_home_owner"},
        "person.bidey_in": {
            CONF_PERSON: "person.bidey_in",
            CONF_MOBILE_DISCOVERY: False,
            CONF_MOBILE_DEVICES: [
                {CONF_MOBILE_APP_ID: "mobile_app_iphone"},
                {CONF_MOBILE_APP_ID: "mobile_app_nophone"},
            ],
        },
    }
    registry.determine_occupancy.return_value = {
        STATE_HOME: [{CONF_PERSON: "person.bidey_in"}],
        STATE_NOT_HOME: [{CONF_PERSON: "person.new_home_owner"}],
    }
    registry.enabled_recipients.return_value = registry.people.values()
    return registry


@pytest.fixture
def mock_scenario_registry() -> ScenarioRegistry:
    registry = AsyncMock(spec=ScenarioRegistry)
    registry.scenarios = {}
    return registry


@pytest.fixture
def mock_delivery_registry() -> DeliveryRegistry:
    registry = AsyncMock(spec=DeliveryRegistry)
    registry.deliveries = {}
    registry.transports = {}
    registry.default_inclusion = None
    return registry


@pytest.fixture
def hass_api(hass: HomeAssistant) -> HomeAssistantAPI:
    return HomeAssistantAPI(hass)


@pytest.fixture
async def hass_api_with_image(hass_api: HomeAssistantAPI, sample_image: TestImage) -> HomeAssistantAPI:
    image_entity = MockImageEntity(sample_image.path)
    await image_entity.load()
    hass_api._hass.data["image"] = Mock(spec=EntityComponent)  # type: ignore[attr-defined,union-attr]
    hass_api._hass.data["image"].get_entity = Mock(return_value=image_entity)  # type: ignore[attr-defined,union-attr]
    return hass_api


@pytest.fixture
async def hass_api_with_camera(hass_api: HomeAssistantAPI, sample_image: TestImage) -> HomeAssistantAPI:
    camera_entity = MockCameraEntity(sample_image.path)
    await camera_entity.load()
    hass_api._hass.data["camera"] = Mock(spec=EntityComponent)  # type: ignore[attr-defined,union-attr]
    hass_api._hass.data["camera"].get_entity = Mock(return_value=camera_entity)  # type: ignore[attr-defined,union-attr]
    return hass_api


@pytest.fixture
def mock_hass_api(mock_hass: HomeAssistant) -> HomeAssistantAPI:
    mocked = AsyncMock(spec=HomeAssistantAPI)
    mocked._hass = mock_hass
    mocked.devices = MagicMock(spec=Devices)
    mocked._hass.get_state = Mock(return_value=Mock(spec=State))
    mocked.template = Mock(return_value=Mock(spec=Template))
    mocked.group_members = Mock(return_value=None)
    mock_http_session: AsyncMock = AsyncMock(spec=aiohttp.ClientSession)
    mock_http_session.get = AsyncMock()
    mocked.http_session.return_value = mock_http_session
    mocked.create_job = AsyncMock()
    mocked.entity_ids_for_domain.return_value = []
    mocked.entity_ids_for_platform.return_value = []
    mocked.translations.side_effect = english_translations
    # like a real config_path(), relative to the config dir
    mocked.config_path = Mock(side_effect=lambda path: str(pathlib.Path(mock_hass.config.config_dir) / path))
    return mocked


@pytest.fixture
def tmp_aiopath(tmp_path: pathlib.Path):
    # within tmp_path, which is the mock Home Assistant's config dir, and so can't itself hold media
    media_path: pathlib.Path = tmp_path / "aio"
    media_path.mkdir()
    return Path(media_path)


@pytest.fixture
def mock_context(
    mock_hass: HomeAssistant,
    mock_people_registry: PeopleRegistry,
    mock_scenario_registry: ScenarioRegistry,
    mock_hass_api: HomeAssistantAPI,
    mock_delivery_registry: DeliveryRegistry,
    tmp_aiopath: Path,
) -> Context:
    context = Mock(spec=Context)
    context.scenario_registry = mock_scenario_registry
    context.people_registry = mock_people_registry
    context.delivery_registry = mock_delivery_registry
    context.media_storage = Mock()
    context.media_storage.media_path = tmp_aiopath / "media"
    context.hass_api = mock_hass_api
    context.cameras = {}
    context.snoozer = Snoozer()
    context.mobile_actions = {}
    context.hass_api.internal_url = "http://hass-dev"
    context.hass_api.external_url = "http://hass-dev.nabu.casa"
    context.custom_template_path = tmp_aiopath / "templates"

    mock_delivery_registry._deliveries = {
        "plain_email": Delivery("plain_email", {}, EmailTransport(context)),
        "mobile": Delivery("mobile", {}, MobilePushTransport(context)),
        "chime": Delivery("chime", {}, ChimeTransport(context)),
    }

    return context


def test_image(format: str = "jpeg") -> TestImage:  # noqa: PT028
    path = IMAGE_PATH / f"example_image.{format}"
    return TestImage(io.FileIO(path, "rb").readall(), path, format, f"image/{format}")


@pytest.fixture(scope="module", params=["jpeg", "png", "gif", "webp"])
def sample_image(request) -> TestImage:
    return test_image(request.param)


@pytest.fixture
def sample_jpeg(request) -> TestImage:
    return test_image("jpeg")


@pytest.fixture
def sample_image_entity_id() -> str:
    return "image.testing"


@pytest.fixture
def deliveries(mock_context: Context) -> dict[str, Delivery]:
    return mock_context.delivery_registry._deliveries


@pytest.fixture
def dummy_notify(hass: HomeAssistant) -> DummyNotificationService:
    dummy_action: DummyNotificationService = DummyNotificationService()
    # register the bound service handler, like BaseNotificationService.async_register_services()
    # does - registering the DummyNotificationService instance itself isn't a valid service handler
    hass.services.async_register(
        DOMAIN,
        "dummy",
        dummy_action._async_notify_message_service,
        schema=NOTIFY_SERVICE_SCHEMA,
        supports_response=SupportsResponse.NONE,
    )
    return dummy_action


@pytest.fixture
def mock_transport() -> AsyncMock:
    m = AsyncMock(spec=Transport)
    m.name = "unit_test"
    m.delivery_config = Mock(return_value={})
    m.deliver = AsyncMock(return_value=True)
    return m


@pytest.fixture
def dummy_scenario(mock_hass_api, mock_delivery_registry) -> Scenario:
    return Scenario("mockery", {}, mock_delivery_registry, mock_hass_api)


@pytest.fixture
def unmocked_hass_api(hass: HomeAssistant) -> HomeAssistantAPI:
    return HomeAssistantAPI(hass)


@pytest.fixture
async def unmocked_config(uninitialized_unmocked_config: Context, mock_hass: HomeAssistant) -> Context:
    config = uninitialized_unmocked_config
    await config.initialize()
    await config.people_registry.initialize()
    hass_api = HomeAssistantAPI(mock_hass)
    await config.delivery_registry.initialize(uninitialized_unmocked_config)
    await config.scenario_registry.initialize(config.delivery_registry, {}, hass_api)
    return config


@pytest.fixture
def uninitialized_unmocked_config(mock_hass_api: HomeAssistantAPI, tmp_path) -> Context:
    people_registry = PeopleRegistry([], mock_hass_api)
    scenario_registry = ScenarioRegistry({}, {}, people_registry)
    delivery_registry = DeliveryRegistry({})
    dupe_checker = DupeChecker({})
    media_storage = MediaStorage(tmp_path / "media", days=1)
    archive = NotificationArchive({}, mock_hass_api)
    return Context(
        mock_hass_api,
        people_registry,
        scenario_registry,
        delivery_registry,
        dupe_checker,
        archive,
        media_storage,
        Snoozer(),
    )


@pytest.fixture
def local_server(httpserver_ssl_context: SSLContext | None, socket_enabled: bool) -> Generator[HTTPServer]:
    """pytest-socket will fail at fixture creation time, before test that uses it"""
    server = HTTPServer(host="127.0.0.1", port=0, ssl_context=httpserver_ssl_context)
    server.start()
    yield server
    server.clear()  # type: ignore
    if server.is_running():
        server.stop()  # type: ignore


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: bool) -> None:
    """Enable custom integrations in all tests."""
    return


# This fixture is used to prevent HomeAssistant from attempting to create and dismiss persistent
# notifications. These calls would fail without this fixture since the persistent_notification
# integration is never loaded during a test.


@pytest.fixture(name="skip_notifications", autouse=True)
def skip_notifications_fixture() -> Generator[None]:
    """Skip notification calls."""
    with (
        patch("homeassistant.components.persistent_notification.async_create"),
        patch("homeassistant.components.persistent_notification.async_dismiss"),
    ):
        yield


# pytest-homeassistant-custom-component>=0.13.348 decorates this with @pytest_asyncio.fixture
# instead of @pytest.fixture, "to make sure the correct event loop is set"; match whichever
# variant this environment's pin uses rather than picking one for both.
_verify_cleanup_fixture = pytest_asyncio.fixture if HASocketBlockedError is not None else pytest.fixture


@_verify_cleanup_fixture(autouse=True)  # type: ignore[type-var]  # sync generator, deliberately: see docstring
def verify_cleanup(
    expected_lingering_tasks: bool,
    expected_lingering_timers: bool,
) -> Generator[None]:
    """Verify that the test has cleaned up resources correctly.

    Copied from pytest_homeassistant_custom_component.plugins.verify_cleanup, with
    "AnyIO worker thread" added to the set of benign thread names. Supernotify uses
    anyio.Path for async filesystem I/O; anyio's worker-thread pool signals shutdown
    by queueing a sentinel rather than joining, so the Python thread object can still
    be alive - briefly and harmlessly - by the time this check runs. The upstream
    fixture has no awareness of anyio and treats that as a leaked thread.
    """
    event_loop = asyncio.get_event_loop()
    threads_before = frozenset(threading.enumerate())
    tasks_before = asyncio.all_tasks(event_loop)
    yield

    event_loop.run_until_complete(event_loop.shutdown_default_executor())

    if len(INSTANCES) >= 2:
        count = len(INSTANCES)
        for inst in INSTANCES:
            inst.stop()
        pytest.exit(f"Detected non stopped instances ({count}), aborting test run")

    # Warn and clean-up lingering tasks and timers
    # before moving on to the next test.
    tasks = asyncio.all_tasks(event_loop) - tasks_before
    for task in tasks:
        if expected_lingering_tasks:
            _LOGGER.warning("Lingering task after test %r", task)
        else:
            pytest.fail(f"Lingering task after test {task!r}")
        task.cancel()
    if tasks:
        event_loop.run_until_complete(asyncio.wait(tasks))

    for handle in get_scheduled_timer_handles(event_loop):
        if not handle.cancelled():
            with long_repr_strings():
                if expected_lingering_timers:
                    _LOGGER.warning("Lingering timer after test %r", handle)
                elif handle._args and isinstance(job := handle._args[-1], HassJob):
                    if job.cancel_on_shutdown:
                        continue
                    pytest.fail(f"Lingering timer after job {job!r}")
                else:
                    pytest.fail(f"Lingering timer after test {handle!r}")
                handle.cancel()

    # Verify no threads where left behind.
    threads = frozenset(threading.enumerate()) - threads_before
    for thread in threads:
        assert (
            isinstance(thread, threading._DummyThread)
            or thread.name.startswith("waitpid-")
            or "_run_safe_shutdown_loop" in thread.name
            or thread.name == "AnyIO worker thread"
        )

    try:
        # Verify the default time zone has been restored
        assert dt_util.DEFAULT_TIME_ZONE is datetime.UTC
    finally:
        # Restore the default time zone to not break subsequent tests
        dt_util.DEFAULT_TIME_ZONE = datetime.UTC

    try:
        # Verify respx.mock has been cleaned up
        assert not respx.mock.routes, (
            "respx.mock routes not cleaned up, maybe the test needs to be decorated with @respx.mock"
        )
    finally:
        # Clear mock routes not break subsequent tests
        respx.mock.clear()

    if HASocketBlockedError is not None:
        try:
            # Verify no socket connections were attempted
            assert not HASocketBlockedError.instances, "the test opens sockets"  # type:ignore
        except AssertionError:
            for instance in HASocketBlockedError.instances:  # type:ignore
                _LOGGER.exception("Socket opened during test", exc_info=instance)
            raise
        finally:
            # Reset socket connection instance count to not break subsequent tests
            HASocketBlockedError.instances = []  # type:ignore
