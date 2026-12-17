from __future__ import annotations

import logging
import socket
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, Mock, patch

import pytest
import voluptuous as vol
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import SupportsResponse
from homeassistant.exceptions import (
    ConditionErrorContainer,
    ConditionErrorMessage,
    HomeAssistantError,
    ServiceNotFound,
)
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.condition import ConditionsChecker
from homeassistant.helpers.template import Template
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util

from custom_components.supernotify.delivery import Delivery
from custom_components.supernotify.hass_api import (
    ATTR_APP_VERSION,
    ATTR_OS_NAME,
    ATTR_OS_VERSION,
    CONF_USER_ID,
    ConditionErrorLoggingAdaptor,
    HomeAssistantAPI,
    TemplateWrapper,
    force_strict_template_mode,
)
from custom_components.supernotify.model import ConditionVariables, SelectionRule
from custom_components.supernotify.target import Target
from custom_components.supernotify.transports.media_player import MediaPlayerTransport
from tests.components.supernotify.ha_testing import async_fire_time_changed
from tests.components.supernotify.hass_setup_lib import TestingContext, set_state

from .hass_setup_lib import register_device, register_mobile_app

if TYPE_CHECKING:
    from typing import Any

    from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse

    from custom_components.supernotify.schema import ConditionsFunc


def test_abs_url(hass: HomeAssistant) -> None:
    hass_api = HomeAssistantAPI(hass)
    hass_api.initialize()
    hass_api.internal_url = "http://localhost:8123"
    hass_api.external_url = "https://testy001.nabucase.org"
    assert hass_api.abs_url("home", prefer_external=False) == "http://localhost:8123/home"
    assert hass_api.abs_url("/foo/home", prefer_external=False) == "http://localhost:8123/foo/home"
    assert hass_api.abs_url("home") == "https://testy001.nabucase.org/home"
    assert hass_api.abs_url("http:/11.5.6.3/me") == "http:/11.5.6.3/me"


def test_basic_setup(hass: HomeAssistant) -> None:
    hass_api = HomeAssistantAPI(hass)
    hass_api.initialize()
    assert hass_api.hass_name == "test home"
    assert hass_api.internal_url == f"http://{socket.gethostname()}:8123"
    assert hass_api.external_url == hass_api.internal_url


async def test_evaluate_with_bad_conditions(hass: HomeAssistant) -> None:
    hass_api = HomeAssistantAPI(hass)

    condition = cv.CONDITIONS_SCHEMA({"condition": "xor"})
    with pytest.raises(HomeAssistantError):
        await hass_api.build_conditions(condition)


async def test_evaluates_good_true_conditions(hass: HomeAssistant) -> None:
    hass_api = HomeAssistantAPI(hass)
    condition = cv.CONDITIONS_SCHEMA({
        "condition": "template",
        "value_template": """
                        {% set n = "19.12" | float %}
                        {{ 15 <= n <= 20 }}""",
    })
    checker: ConditionsFunc | None = await hass_api.build_conditions(condition)
    assert checker
    assert hass_api.evaluate_conditions(checker, ConditionVariables()) is True


async def test_evaluates_good_false_conditions(hass: HomeAssistant) -> None:
    hass_api = HomeAssistantAPI(hass)
    condition = cv.CONDITIONS_SCHEMA({
        "condition": "template",
        "value_template": """
                        {% set n = "23.12" | float %}
                        {{ 15 <= n <= 20 }}""",
    })
    checker: ConditionsFunc | None = await hass_api.build_conditions(condition)
    assert checker
    assert hass_api.evaluate_conditions(checker, ConditionVariables()) is False


@pytest.mark.parametrize(argnames="validate", argvalues=[True, False], ids=["validated", "unvalidated"])
async def test_unstrict_evaluates_ignores_missing_vars(hass: HomeAssistant, validate: bool) -> None:
    hass_api = HomeAssistantAPI(hass)
    condition = cv.CONDITIONS_SCHEMA({
        "condition": "template",
        "value_template": "{{ notification_priority == 'critical' }}",
    })
    checker: ConditionsFunc | None = await hass_api.build_conditions(condition, validate=validate)
    assert checker
    assert hass_api.evaluate_conditions(checker, ConditionVariables()) is False


@pytest.mark.parametrize(argnames="validate", argvalues=[True, False], ids=["validated", "unvalidated"])
async def test_strict_evaluates_detects_missing_vars(hass: HomeAssistant, validate: bool) -> None:
    hass_api = HomeAssistantAPI(hass)

    condition = cv.CONDITIONS_SCHEMA({
        "condition": "template",
        "value_template": "{{ xotification_priority == 'critical' }}",
    })
    with pytest.raises(HomeAssistantError):
        await hass_api.build_conditions(condition, validate=validate, strict=True)


@pytest.mark.parametrize(
    argnames=("compound", "short_circuit"),
    argvalues=[
        ("and", "{{ notification_priority == 'low' }}"),
        ("or", "{{ notification_priority == 'medium' }}"),
    ],
    ids=["and", "or"],
)
@pytest.mark.parametrize(
    argnames="bad_template",
    argvalues=[
        "{{ alarm_control_panel.home_alarm_control == 'armed_night' }}",
        "{{ xotification_priority == 'critical' }}",
    ],
    ids=["undefined_attribute", "undefined_var"],
)
async def test_strict_detects_bad_template_behind_short_circuit(
    hass: HomeAssistant, compound: str, short_circuit: str, bad_template: str
) -> None:
    """Regression: a bad template was only found if the default variables happened to reach it"""
    hass_api = HomeAssistantAPI(hass)

    condition = cv.CONDITIONS_SCHEMA({
        "condition": "not",
        "conditions": [{"condition": compound, "conditions": [short_circuit, bad_template]}],
    })
    with pytest.raises(HomeAssistantError):
        await hass_api.build_conditions(condition, validate=True, strict=True)


async def test_strict_detects_bad_value_template_behind_short_circuit(hass: HomeAssistant) -> None:
    hass_api = HomeAssistantAPI(hass)
    hass.states.async_set("sensor.bedroom_temperature", "18")

    condition = cv.CONDITIONS_SCHEMA({
        "condition": "and",
        "conditions": [
            "{{ notification_priority == 'low' }}",
            {
                "condition": "numeric_state",
                "entity_id": "sensor.bedroom_temperature",
                "value_template": "{{ sensor.bedroom_temperature | float }}",
                "above": 15,
            },
        ],
    })
    with pytest.raises(HomeAssistantError):
        await hass_api.build_conditions(condition, validate=True, strict=True)


async def test_strict_logs_unresolved_entities_without_failing(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    """Entities may belong to integrations not loaded yet, so can't be treated as errors"""
    hass_api = HomeAssistantAPI(hass)
    hass.states.async_set("alarm_control_panel.home_alarm_control", "disarmed")

    condition = cv.CONDITIONS_SCHEMA({
        "condition": "and",
        "conditions": [
            "{{ notification_priority == 'low' }}",
            {"condition": "state", "entity_id": "alarm_control_panel.home_alarm_control", "state": "armed_night"},
            {"condition": "state", "entity_id": "alarm_control_panel.typo", "state": "armed_night"},
            {
                "condition": "numeric_state",
                "entity_id": "sensor.not_loaded_yet",
                "value_template": "{{ state.state | float }}",
                "above": 15,
            },
        ],
    })
    checker: ConditionsFunc | None = await hass_api.build_conditions(
        condition, validate=True, strict=True, name="bedtime"
    )
    assert checker
    warnings = [r.getMessage() for r in caplog.records if "unknown entity" in r.getMessage()]
    assert len(warnings) == 2
    assert any("bedtime" in w and "alarm_control_panel.typo" in w for w in warnings)
    assert any("bedtime" in w and "sensor.not_loaded_yet" in w for w in warnings)


async def test_strict_leaves_nested_templates_lax_at_runtime(hass: HomeAssistant) -> None:
    hass_api = HomeAssistantAPI(hass)

    condition = cv.CONDITIONS_SCHEMA({
        "condition": "and",
        "conditions": ["{{ notification_priority == 'low' }}", "{{ notification_message is defined }}"],
    })
    checker: ConditionsFunc | None = await hass_api.build_conditions(condition, validate=True, strict=True)
    assert checker
    assert hass_api.evaluate_conditions(checker, ConditionVariables()) is False
    assert not any(isinstance(v, TemplateWrapper) for c in condition[0]["conditions"] for v in c.values())


@pytest.mark.parametrize(argnames="validate", argvalues=[True, False], ids=["validated", "unvalidated"])
@pytest.mark.parametrize(argnames="strict", argvalues=[True, False], ids=["strict", "lax"])
async def test_evaluates_respects_conditionvars(hass: HomeAssistant, validate: bool, strict: bool) -> None:
    hass_api = HomeAssistantAPI(hass)

    condition = cv.CONDITIONS_SCHEMA({
        "condition": "template",
        "value_template": "{{ notification_priority != 'no_such_value' }}",
    })
    checker: ConditionsFunc | None = await hass_api.build_conditions(condition, validate=validate, strict=strict)
    assert checker
    assert hass_api.evaluate_conditions(checker, ConditionVariables())


def test_roundtrips_entity_state(hass: HomeAssistant) -> None:
    hass_api = HomeAssistantAPI(hass)

    assert hass_api.get_state("entity.testablity") is None
    set_state(hass_api, "entity.testablity", "on")
    state = hass_api.get_state("entity.testablity")
    assert state is not None
    assert state.state == "on"

    set_state(hass_api, "entity.testablity", "off")
    state = hass_api.get_state("entity.testablity")
    assert state is not None
    assert state.state == "off"


def test_async_roundtrips_entity_state(hass: HomeAssistant) -> None:
    hass_api = HomeAssistantAPI(hass)

    assert hass_api.get_state("entity.testablity") is None
    set_state(hass_api, "entity.testablity", "on")
    state = hass_api.get_state("entity.testablity")
    assert state is not None
    assert state.state == "on"

    set_state(hass_api, "entity.testablity", "off")
    state = hass_api.get_state("entity.testablity")
    assert state is not None
    assert state.state == "off"


def test_group_members(hass: HomeAssistant) -> None:
    hass_api = HomeAssistantAPI(hass)
    ent_reg = hass_api._entity_registry()
    assert ent_reg is not None
    ent_reg.async_get_or_create("media_player", "group", "all_speakers_uid", suggested_object_id="all_speakers")
    set_state(hass_api, "media_player.kitchen", "off")
    set_state(
        hass_api, "media_player.all_speakers", "off", {ATTR_ENTITY_ID: ["media_player.kitchen", "media_player.hall"]}
    )
    set_state(
        hass_api,
        "group.downstairs",
        "on",
        {ATTR_ENTITY_ID: ["media_player.all_speakers", "switch.bell", "group.upstairs"]},
    )
    set_state(
        hass_api,
        "group.upstairs",
        "on",
        {ATTR_ENTITY_ID: ["media_player.kitchen", "group.downstairs", "group.upstairs"]},
    )

    assert hass_api.group_members("media_player.kitchen") is None
    assert hass_api.group_members("media_player.no_such_thing") is None
    assert hass_api.group_members("media_player.all_speakers") == ["media_player.kitchen", "media_player.hall"]
    # nested, cyclic and self referencing groups flattened and deduped
    assert hass_api.group_members("group.downstairs") == ["media_player.kitchen", "media_player.hall", "switch.bell"]
    assert hass_api.group_members("group.upstairs") == ["media_player.kitchen", "media_player.hall", "switch.bell"]


async def test_group_members_of_real_group(hass: HomeAssistant) -> None:
    """Real group.* entities store members as a tuple, see homeassistant/components/group/entity.py"""
    hass.states.async_set("media_player.a", "off")
    hass.states.async_set("media_player.b", "off")
    assert await async_setup_component(
        hass, "group", {"group": {"speakers": {"entities": ["media_player.a", "media_player.b"]}}}
    )
    await hass.async_block_till_done()
    group_state = hass.states.get("group.speakers")
    assert group_state is not None
    assert isinstance(group_state.attributes[ATTR_ENTITY_ID], tuple)

    hass_api = HomeAssistantAPI(hass)
    assert hass_api.group_members("group.speakers") == ["media_player.a", "media_player.b"]

    ctx = TestingContext(transport_types=[MediaPlayerTransport], homeassistant=hass)
    await ctx.test_initialize()
    uut = Delivery("unit_testing", {}, MediaPlayerTransport(ctx, {}))
    assert uut.select_targets(Target(["group.speakers"])).entity_ids == ["media_player.a", "media_player.b"]


def test_group_members_outside_group_domain_needs_group_platform(hass: HomeAssistant) -> None:
    hass_api = HomeAssistantAPI(hass)
    ent_reg = hass_api._entity_registry()
    assert ent_reg is not None
    platform_group = ent_reg.async_get_or_create("media_player", "group", "speakers_uid").entity_id
    scene = ent_reg.async_get_or_create("scene", "homeassistant", "movie_uid").entity_id
    members = ("media_player.a", "media_player.b")
    set_state(hass_api, platform_group, "off", {ATTR_ENTITY_ID: members})
    set_state(hass_api, scene, "unknown", {ATTR_ENTITY_ID: list(members)})
    set_state(hass_api, "media_player.unregistered", "off", {ATTR_ENTITY_ID: members})

    assert hass_api.group_members(platform_group) == list(members)
    # scene exposes an entity_id attribute but is not a group
    assert hass_api.group_members(scene) is None
    # entity not in registry, so platform unknown, left alone
    assert hass_api.group_members("media_player.unregistered") is None


def test_group_members_without_hass_states() -> None:
    fake_hass = Mock()
    fake_hass.states = None
    hass_api = HomeAssistantAPI(fake_hass)  # type: ignore[arg-type]
    assert hass_api.group_members("group.anything") is None


def test_discover_devices_finds_nothing(hass: HomeAssistant) -> None:
    hass_api = HomeAssistantAPI(hass)
    assert hass_api.discover_devices("nosuchdomain") == []


def test_discover_devices_finds_only_devices_for_domain(hass: HomeAssistant) -> None:
    hass_api = HomeAssistantAPI(hass)
    register_device(
        hass_api,
        device_id="00001111222233334444555566667777",
        domain="unit_testing",
        domain_id="test_01",
        title="test fixture",
    )
    register_device(
        hass_api,
        device_id="10001111222233334444555566667777",
        domain="unit_testing",
        domain_id="test_02",
        title="2nd test fixture",
    )
    register_device(
        hass_api,
        device_id="20001111222233334444555566667777",
        domain="integration_testing",
        domain_id="itest_01",
        title="integration test fixture",
    )
    register_device(
        hass_api,
        device_id="10001111222233334444555566667777",
        domain="unit_testing",
        domain_id="test_02",
        identifiers={("unit_testing", "weird", "triple_identifier")},
    )
    register_device(
        hass_api,
        device_id="10001111222233334444555566667777",
        domain="unit_testing",
        domain_id="test_02",
        title="Broken device",
        identifiers={("unit_testing",)},
    )

    devices = hass_api.discover_devices("unit_testing")
    assert len(devices) == 3
    assert devices[0].identifiers == {("unit_testing", "test_01")}
    assert devices[1].identifiers == {("unit_testing", "test_02")}
    assert devices[2].identifiers == {("unit_testing", "weird", "triple_identifier")}  # type: ignore


def test_discover_devices_filters_models(hass: HomeAssistant) -> None:
    hass_api = HomeAssistantAPI(hass)
    register_device(
        hass_api,
        device_id="00001111222233334444555566667777",
        domain="testing",
        domain_id="test_01",
        title="test fixture",
    )
    register_device(
        hass_api,
        device_id="10001111222233334444555566667777",
        domain="testing",
        domain_id="test_02",
        model="Unit",
        title="2nd test fixture",
    )
    register_device(
        hass_api,
        device_id="20001111222233334444555566667777",
        domain="testing",
        domain_id="test_03",
        model="Integration",
        title="2nd test fixture",
    )

    devices = hass_api.discover_devices("testing", device_model_select=SelectionRule(["Uni.*"]))
    assert len(devices) == 1
    assert devices[0].identifiers == {("testing", "test_02")}

    devices = hass_api.discover_devices("testing", device_model_select=SelectionRule({"exclude": ["Uni.*"]}))
    assert len(devices) == 2
    assert devices[0].identifiers == {("testing", "test_01")}
    assert devices[1].identifiers == {("testing", "test_03")}


def test_hass_doesnt_have_weird_service(hass: HomeAssistant) -> None:
    hass_api = HomeAssistantAPI(hass)
    assert not hass_api.has_service("nosuchdomain", "nosuchservice")


async def test_hass_calls_service_fire_and_forget(hass: HomeAssistant) -> None:
    hass_api = HomeAssistantAPI(hass)
    with pytest.raises(ServiceNotFound):
        assert await hass_api.call_service("nosuchdomain", "nosuchservice") is None


async def test_call_service_propagates_context(hass: HomeAssistant) -> None:
    """The calling HA Context, when supplied, should reach the underlying service call
    so the logbook/trace can chain the resulting action back to its trigger."""
    from homeassistant.core import Context

    hass_api = HomeAssistantAPI(hass)
    seen_contexts: list[Context | None] = []

    async def service_call(call: ServiceCall) -> None:
        seen_contexts.append(call.context)

    hass.services.async_register("testing", "context_probe", service_call)

    caller_context = Context()
    await hass_api.call_service("testing", "context_probe", context=caller_context, blocking=True)

    assert seen_contexts == [caller_context]


async def test_call_service_blocking_is_kept_when_asked_for(hass: HomeAssistant) -> None:
    """An explicit blocking=True waits for the service, so its error reaches the caller - a
    delivery with a fallback relies on it - while the default stays fire and forget."""
    from homeassistant.exceptions import HomeAssistantError

    hass_api = HomeAssistantAPI(hass)

    async def failing(_call: ServiceCall) -> None:
        raise HomeAssistantError("down")

    hass.services.async_register("testing", "failing", failing)

    with pytest.raises(HomeAssistantError):
        await hass_api.call_service("testing", "failing", blocking=True)
    await hass_api.call_service("testing", "failing")  # not awaited, so nothing raised here
    await hass.async_block_till_done()


def test_finds_service(hass: HomeAssistant) -> None:
    hass_api = HomeAssistantAPI(hass)

    def service_call(call: ServiceCall) -> ServiceResponse | None:
        return {}

    class TestingService:
        async def service_call(self, call: ServiceCall) -> ServiceResponse | None:
            return {}

    hass.services.async_register(domain="foo", service="bar", service_func=service_call)
    hass.services.async_register(domain="foo", service="xxx", service_func=service_call)
    hass.services.async_register(domain="foo2", service="clz", service_func=TestingService.service_call)  # type: ignore

    assert hass_api.find_service("bar", "supernotify.test_hass_api") is None
    assert hass_api.find_service("foo", "supernotify.test_hass_api") == "foo.bar"
    assert hass_api.find_service("foo2", "supernotify.test_hass_api") == "foo2.clz"


def test_finds_service_skips_per_target_aliases(hass: HomeAssistant) -> None:
    """Legacy notify platforms with a targets property (e.g. alexa_media_player) register
    extra per-target services (notify.<platform>_<device>) sharing the same bound method as
    the base service. find_service must not settle on one of those aliases - it ignores any
    target: passed by the caller and always speaks through its own hard-coded device - and
    should hold out for the base platform service instead."""

    class TestingNotifyService:
        def __init__(self) -> None:
            self.registered_targets = {"foo_device_one": "device_one", "foo_device_two": "device_two"}

        async def service_call(self, call: ServiceCall) -> ServiceResponse | None:
            return {}

    svc = TestingNotifyService()

    # per-target aliases registered first, as the real notify platform does, base service last
    hass.services.async_register(domain="foo", service="foo_device_one", service_func=svc.service_call)  # type: ignore
    hass.services.async_register(domain="foo", service="foo_device_two", service_func=svc.service_call)  # type: ignore
    hass.services.async_register(domain="foo", service="foo", service_func=svc.service_call)  # type: ignore

    hass_api = HomeAssistantAPI(hass)
    assert hass_api.find_service("foo", "supernotify.test_hass_api") == "foo.foo"


async def test_coerce_schema_does_nothing_for_unknown_service(hass) -> None:
    ctx = TestingContext(homeassistant=hass)
    await ctx.test_initialize()
    data = {"m": 123, "data": {"bob": "joe"}}
    assert ctx.hass_api.coerce_schema("foo", "bar", data) == data


async def test_coerce_schema_cleans_up_notify_entity_action(hass) -> None:
    ctx = TestingContext(homeassistant=hass)
    assert await async_setup_component(hass, "notify", {})
    await hass.async_block_till_done()
    await ctx.test_initialize()

    data = {"message": 123, "data": {"bob": "joe"}, "funky": True}
    cleaned = ctx.hass_api.coerce_schema("notify", "send_message", data)
    assert cleaned["message"] == "123"
    assert "data" not in cleaned
    assert "funky" not in cleaned


async def test_coerce_schema_cleans_up_legacy_action(hass) -> None:
    ctx = TestingContext(homeassistant=hass)
    config = {"notify_events": {"token": "ABC"}, "notify": [{"name": "eventer", "platform": "notify_events"}]}
    assert await async_setup_component(hass, "notify_events", config)

    await hass.async_block_till_done()
    await ctx.test_initialize()

    data = {"message": 123, "data": {"bob": "joe"}, "funky": True}
    cleaned = ctx.hass_api.coerce_schema("notify", "eventer", data)
    assert cleaned["message"] == "123"
    assert cleaned["data"] == {"bob": "joe"}
    assert "funky" not in cleaned


async def test_coerce_schema_cleans_up_non_notify_action(hass) -> None:
    ctx = TestingContext(homeassistant=hass)
    assert await async_setup_component(hass, "siren", {"siren": {"platform": "demo"}})
    await hass.async_block_till_done()
    await ctx.test_initialize()

    data = {"duration": 1.0, "foo": 123, "funky": True}
    cleaned = ctx.hass_api.coerce_schema("siren", "turn_on", data)
    assert cleaned["duration"] == pytest.approx(1.0, rel=0.01)
    assert "funky" not in cleaned
    assert "foo" not in cleaned


async def test_mqtt_publish(mock_hass) -> None:
    hass_api = HomeAssistantAPI(mock_hass)
    hass_api.initialize()
    await hass_api.mqtt_publish("test.topic", {"foo": 123})
    # older HA versions don't pass message_expiry_interval to client.async_publish at all
    call = mock_hass.data["mqtt"].client.async_publish.call_args
    assert call.args == ("test.topic", '{"foo":123}', 0, False)
    assert call.kwargs.get("message_expiry_interval") is None


async def test_subscribe_and_unsubscribe(hass: HomeAssistant) -> None:
    hass_api = HomeAssistantAPI(hass)
    calls: int = 0

    def listener(*args: Any, **kwargs: Any):
        nonlocal calls
        calls += 1

    hass_api.subscribe_event("wonders_of_core", listener)
    hass.bus.async_fire("wonders_of_core", {})
    await hass.async_block_till_done()  # type: ignore
    assert calls == 1

    assert hass_api.unsubscribes[0].args[0] == "wonders_of_core"  # type: ignore

    hass_api.disconnect()
    assert not hass_api.unsubscribes
    hass.bus.async_fire("wonders_of_core", {})
    await hass.async_block_till_done()
    assert calls == 1


def test_device_info_equality() -> None:
    from custom_components.supernotify.hass_api import TrackedDeviceDetails

    d1 = TrackedDeviceDetails(device_id="abc", device_name="My Device")
    d2 = TrackedDeviceDetails(device_id="abc", device_name="My Device")
    d3 = TrackedDeviceDetails(device_id="xyz", device_name="Other")
    assert d1 == d2
    assert d1 != d3
    assert d1 != None  # noqa: RUF100, E711


def test_disconnect_handles_unsubscribe_error(hass: HomeAssistant) -> None:
    # Lines 159-160: error during unsubscribe is caught and logged
    hass_api = HomeAssistantAPI(hass)

    def bad_unsub() -> None:
        raise RuntimeError("unsub failed")

    hass_api.unsubscribes.append(bad_unsub)  # type: ignore[arg-type]
    hass_api.disconnect()  # should not raise
    assert hass_api.unsubscribes == []


def test_raise_issue(mock_hass: HomeAssistant) -> None:
    # Line 392: raise_issue calls ir.async_create_issue
    hass_api = HomeAssistantAPI(mock_hass)
    hass_api.initialize()
    # Should not raise even with mock hass
    hass_api.raise_issue("test_issue", "test_key", {"key": "value"})


def test_build_mobile_app_cache_no_entity_registry(mock_hass: HomeAssistant) -> None:
    # Lines 407-408: logs warning when entity registry unavailable
    from unittest.mock import patch

    hass_api = HomeAssistantAPI(mock_hass)
    with patch.object(hass_api, "_entity_registry", return_value=None):
        hass_api.build_mobile_app_cache()  # should not raise


def test_discover_devices_skips_disabled(hass: HomeAssistant) -> None:
    # Line 477: disabled devices are skipped
    from homeassistant.helpers.device_registry import DeviceEntryDisabler

    hass_api = HomeAssistantAPI(hass)
    dev_entry = register_device(hass_api, domain="test_disabled", domain_id="dd_01")
    dev_reg = hass_api._device_registry()
    if dev_entry and dev_reg:
        dev_reg.async_update_device(dev_entry.id, disabled_by=DeviceEntryDisabler.USER)
    devices = hass_api.discover_devices("test_disabled")
    assert len(devices) == 0


def test_is_state(hass: HomeAssistant) -> None:
    # Line 178
    hass_api = HomeAssistantAPI(hass)
    set_state(hass_api, "entity.is_state_test", "on")
    assert hass_api.is_state("entity.is_state_test", "on")
    assert not hass_api.is_state("entity.is_state_test", "off")


async def test_fire_event(hass: HomeAssistant) -> None:
    # Line 201
    hass_api = HomeAssistantAPI(hass)
    calls: list[dict] = []
    hass.bus.async_listen("supernotify_test_fire_event", lambda event: calls.append(event.data))
    hass_api.fire_event("supernotify_test_fire_event", {"foo": "bar"})
    await hass.async_block_till_done()
    assert calls == [{"foo": "bar"}]


def test_mobile_app_by_tracker_unknown(hass: HomeAssistant) -> None:
    # Line 470
    hass_api = HomeAssistantAPI(hass)
    assert hass_api.mobile_app_by_tracker("device_tracker.nope") is None


def test_initialize_warns_on_invalid_internal_url(hass: HomeAssistant, caplog: pytest.LogCaptureFixture) -> None:
    hass_api = HomeAssistantAPI(hass)
    with patch("custom_components.supernotify.hass_api.get_url", return_value="ftp://nope"):
        hass_api.initialize()
    assert "Invalid internal hass url ftp://nope" in caplog.text


def test_urls_follow_home_assistant_when_used(hass: HomeAssistant) -> None:
    """Worked out when used, so a URL that only comes later, like a Home Assistant Cloud one
    when Cloud connects after Supernotify starts, is still used"""
    hass_api = HomeAssistantAPI(hass)
    urls: dict[bool, str] = {False: "http://ha.local:8123", True: "http://ha.local:8123"}
    with patch(
        "custom_components.supernotify.hass_api.get_url",
        side_effect=lambda _hass, prefer_external: urls[prefer_external],
    ):
        hass_api.initialize()
        assert hass_api.external_url == "http://ha.local:8123"
        urls[True] = "https://abcdef.ui.nabu.casa"
        assert hass_api.internal_url == "http://ha.local:8123"
        assert hass_api.external_url == "https://abcdef.ui.nabu.casa"


def test_find_config_entry_data_unavailable() -> None:
    # Line 330: hass_avail guard returns None when config_entries isn't present
    fake_hass = Mock()
    fake_hass.config_entries = None
    hass_api = HomeAssistantAPI(fake_hass)  # type: ignore[arg-type]
    assert hass_api.find_config_entry_data("foo") is None


async def test_coerce_schema_handles_unexpected_coercion_failure(hass: HomeAssistant) -> None:
    # Lines 283-285: any exception raised while coercing is caught and original data returned
    hass_api = HomeAssistantAPI(hass)
    hass_api._service_info[("foo", "bar")] = {"schema": vol.Schema({vol.Required("num"): int})}
    data = {"num": "not-an-int"}
    assert hass_api.coerce_schema("foo", "bar", data) == data


def test_service_info_handles_exception(mock_hass: HomeAssistant) -> None:
    # Lines 303-304
    hass_api = HomeAssistantAPI(mock_hass)
    mock_hass.services.async_services_for_domain.side_effect = RuntimeError("boom")
    assert hass_api.service_info("foo", "bar") == SupportsResponse.NONE


async def test_build_conditions_validate_failure_reraises(hass: HomeAssistant) -> None:
    # Lines 401-403
    hass_api = HomeAssistantAPI(hass)
    condition = cv.CONDITIONS_SCHEMA({"condition": "template", "value_template": "{{ true }}"})
    with (
        patch(
            "custom_components.supernotify.hass_api.condition_helper.async_validate_conditions_config",
            AsyncMock(side_effect=RuntimeError("boom")),
        ),
        pytest.raises(RuntimeError),
    ):
        await hass_api.build_conditions(condition, validate=True)


def test_evaluate_conditions_warns_on_missing_vars(hass: HomeAssistant) -> None:
    # Lines 433-434: warns and passes None through when condition_variables is None
    hass_api = HomeAssistantAPI(hass)
    checker = Mock()
    checker.async_check.side_effect = lambda variables: variables is None
    assert hass_api.evaluate_conditions(checker, None) is True  # type: ignore[arg-type]


def test_evaluate_conditions_reraises_exception(hass: HomeAssistant) -> None:
    # Lines 435-437
    hass_api = HomeAssistantAPI(hass)

    bad_conditions = Mock()
    bad_conditions.async_check.side_effect = RuntimeError("boom")

    with pytest.raises(RuntimeError):
        hass_api.evaluate_conditions(bad_conditions, ConditionVariables())


async def test_trace_conditions_propagates_exception(hass: HomeAssistant) -> None:
    # Lines 758-761: trace_action re-raises exceptions from the traced body
    hass_api = HomeAssistantAPI(hass)

    bad_conditions = Mock()
    bad_conditions.async_check.side_effect = RuntimeError("boom")

    with pytest.raises(RuntimeError):
        await hass_api.trace_conditions(bad_conditions, ConditionVariables())


async def test_trace_conditions_returns_trace_without_storing_it(hass: HomeAssistant) -> None:
    """The trace goes back to the caller, not into Home Assistant's store of automation and script traces"""
    hass_api = HomeAssistantAPI(hass)
    checker = await hass_api.build_conditions(
        cv.CONDITIONS_SCHEMA({"condition": "template", "value_template": "{{ true }}"})
    )
    assert checker

    result, trace = await hass_api.trace_conditions(checker, ConditionVariables(), trace_name="scenario_bedtime")

    assert result is True
    assert trace is not None
    assert trace.as_extended_dict()["trace"]
    assert not any(str(key).endswith("scenario_bedtime") for key in hass.data.get("trace", {}))


async def test_saves_in_quick_succession_keep_the_last(hass: HomeAssistant) -> None:
    hass_api = HomeAssistantAPI(hass)

    hass_api.save_storage("supernotify_test", ["first"])
    hass_api.save_storage("supernotify_test", ["second"])
    await hass.async_block_till_done()

    assert await hass_api.load_storage("supernotify_test") == ["second"]


def test_build_mobile_app_cache_warns_when_no_notify_service(hass: HomeAssistant) -> None:
    # Line 499: no matching notify.* service found for a discovered mobile_app device
    hass_api = HomeAssistantAPI(hass)
    register_device(
        hass_api,
        device_id="30001111222233334444555566667777",
        domain="mobile_app",
        domain_id="no_notify_service",
        title="No Notify Phone",
    )
    hass_api.build_mobile_app_cache()
    found = hass_api.mobile_app_by_id("mobile_app_no_notify_phone")
    assert found is not None
    assert found.action is None


def test_build_mobile_app_cache_handles_device_exception(hass: HomeAssistant) -> None:
    # Lines 522-523: a failure examining one device is logged, not raised
    hass_api = HomeAssistantAPI(hass)
    register_device(
        hass_api, device_id="40001111222233334444555566667777", domain="mobile_app", domain_id="broken_device"
    )
    with patch.object(hass_api, "has_service", side_effect=RuntimeError("boom")):
        hass_api.build_mobile_app_cache()  # should not raise
    assert hass_api.mobile_app_by_device_id("40001111222233334444555566667777") is None


def test_device_config_info_falls_back_to_deprecated_config_entries(hass: HomeAssistant) -> None:
    # Lines 532-534: pre-2026.8 devices without config_entry_id fall back to config_entries
    hass_api = HomeAssistantAPI(hass)
    device = Mock(spec=["config_entries"])
    device.config_entries = ()
    result = hass_api.device_config_info(device)  # type: ignore[arg-type]
    assert result == {ATTR_OS_NAME: None, ATTR_OS_VERSION: None, CONF_USER_ID: None, ATTR_APP_VERSION: None}


def test_discover_devices_no_device_registry(hass: HomeAssistant) -> None:
    # Lines 554-555
    hass_api = HomeAssistantAPI(hass)
    with patch.object(hass_api, "_device_registry", return_value=None):
        assert hass_api.discover_devices("mobile_app") == []


def test_discover_devices_filters_os_area_and_labels(hass: HomeAssistant) -> None:
    # Lines 579-583, 585-587, 589-591
    hass_api = HomeAssistantAPI(hass)
    register_mobile_app(hass_api, person="person.filter_test", device_name="filterphone", os_name="iOS")

    assert hass_api.discover_devices("mobile_app", device_os_select=SelectionRule(["Android"])) == []
    assert hass_api.discover_devices("mobile_app", device_area_select=SelectionRule(["kitchen"])) == []
    assert hass_api.discover_devices("mobile_app", device_label_select=SelectionRule(["urgent"])) == []


def test_discover_devices_logs_unexpected_device_without_id(hass: HomeAssistant) -> None:
    # Line 612
    hass_api = HomeAssistantAPI(hass)
    register_device(
        hass_api,
        device_id="60001111222233334444555566667777",
        domain="unit_testing",
        domain_id="empty_id",
        identifiers={()},
    )
    devices = hass_api.discover_devices("unit_testing")
    assert devices == []


def test_domain_for_device_no_match_returns_none(hass: HomeAssistant) -> None:
    # Lines 632-636
    hass_api = HomeAssistantAPI(hass)
    dev_entry = register_device(
        hass_api, device_id="50001111222233334444555566667777", domain="unit_testing", domain_id="dfd_01"
    )
    assert dev_entry is not None
    assert hass_api.domain_for_device(dev_entry.id, ["some_other_domain"]) is None


def test_entity_registry_handles_exception(hass: HomeAssistant) -> None:
    # Lines 646-647
    hass_api = HomeAssistantAPI(hass)
    with patch("custom_components.supernotify.hass_api.er.async_get", side_effect=RuntimeError("boom")):
        assert hass_api._entity_registry() is None


def test_device_registry_handles_exception(hass: HomeAssistant) -> None:
    # Lines 658-659
    hass_api = HomeAssistantAPI(hass)
    with patch("custom_components.supernotify.hass_api.dr.async_get", side_effect=RuntimeError("boom")):
        assert hass_api._device_registry() is None


async def test_mqtt_available_raises_by_default(mock_hass: HomeAssistant) -> None:
    # Lines 667-671
    hass_api = HomeAssistantAPI(mock_hass)
    with (
        patch("homeassistant.components.mqtt.async_wait_for_mqtt_client", AsyncMock(side_effect=RuntimeError("boom"))),
        pytest.raises(RuntimeError),
    ):
        await hass_api.mqtt_available()


async def test_mqtt_available_swallows_when_not_raising(mock_hass: HomeAssistant) -> None:
    # Lines 667-671
    hass_api = HomeAssistantAPI(mock_hass)
    with patch("homeassistant.components.mqtt.async_wait_for_mqtt_client", AsyncMock(side_effect=RuntimeError("boom"))):
        assert await hass_api.mqtt_available(raise_on_error=False) is False


async def test_mqtt_publish_raises_by_default(mock_hass: HomeAssistant) -> None:
    # Lines 686-689
    hass_api = HomeAssistantAPI(mock_hass)
    with (
        patch("homeassistant.components.mqtt.async_publish", AsyncMock(side_effect=RuntimeError("boom"))),
        pytest.raises(RuntimeError),
    ):
        await hass_api.mqtt_publish("test.topic", {"a": 1})


async def test_mqtt_publish_swallows_when_not_raising(mock_hass: HomeAssistant) -> None:
    # Lines 686-689
    hass_api = HomeAssistantAPI(mock_hass)
    with patch("homeassistant.components.mqtt.async_publish", AsyncMock(side_effect=RuntimeError("boom"))):
        await hass_api.mqtt_publish("test.topic", {"a": 1}, raise_on_error=False)  # should not raise


def test_condition_error_logging_adaptor_captures_errors() -> None:
    # Lines 703, 706-707: capture() collects ConditionError/ConditionErrorContainer instances
    # A mock logger is used because ConditionErrorLoggingAdaptor.error()/warning() pass args
    # as `self.logger.error(msg, args, kwargs)` rather than `self.logger.error(msg, *args, **kwargs)` -
    # a real logger's message formatting blows up on the resulting mismatched args (see report).
    mock_logger = Mock(spec=logging.Logger)
    adaptor = ConditionErrorLoggingAdaptor(mock_logger)
    err = ConditionErrorMessage(type="test", message="bad condition")
    adaptor.error("problem: %s", err)
    assert adaptor.condition_errors == [err]
    mock_logger.error.assert_called_once()

    container = ConditionErrorContainer("and", errors=[err])
    adaptor.warning("problem: %s", container)
    assert adaptor.condition_errors == [err, err]
    mock_logger.warning.assert_called_once()


def test_force_strict_template_mode_wraps_templates(hass: HomeAssistant) -> None:
    # Lines 722, 737: __getattr__ passthrough and recursion into nested dicts.
    tmpl = Template("{{ 1 }}", hass)
    nested_tmpl = Template("{{ 2 }}", hass)
    cond: dict[str, Any] = {"value_template": tmpl, "nested": {"value_template": nested_tmpl}}

    force_strict_template_mode([cond], undo=False)
    wrapped = cond["value_template"]
    assert wrapped.hass is hass  # __getattr__ passthrough, line 722
    nested_wrapped = cond["nested"]["value_template"]
    assert nested_wrapped.hass is hass  # recursion into nested dict, line 737


def test_force_strict_template_mode_undo_restores_original_template(hass: HomeAssistant) -> None:
    # Line 735: undo=True on a separate call must restore the original Template objects.
    tmpl = Template("{{ 1 }}", hass)
    cond: dict[str, Any] = {"value_template": tmpl}

    force_strict_template_mode([cond], undo=False)
    force_strict_template_mode([cond], undo=True)

    assert cond["value_template"] is tmpl


async def test_disconnect_debug_log_does_not_render_unsubscribe_callables(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    """disconnect() must not str() the unsubscribe callables when debug logging is on.

    A state tracker's unsubscribe is a partial over HA's dict of every state listener in the
    instance; rendering it blocked the event loop for minutes on a large instance during
    supernotify.reload.
    """
    from homeassistant.core import Event, EventStateChangedData
    from homeassistant.helpers.event import async_track_state_change_event

    rendered: list[str] = []

    class Expensive:
        def __repr__(self) -> str:
            rendered.append("repr")
            return "expensive"

        def handle(self, event: Event[EventStateChangedData]) -> None:
            pass

    # a listener owned by some other integration, sharing HA's state-listener dict
    async_track_state_change_event(hass, "sensor.other", Expensive().handle)

    hass_api = HomeAssistantAPI(hass)
    hass_api.subscribe_state("sensor.watched", lambda event: None)
    hass_api.subscribe_event("wonders_of_core", lambda event: None)
    with caplog.at_level(logging.DEBUG, logger="custom_components.supernotify"):
        hass_api.disconnect()

    assert not hass_api.unsubscribes
    assert rendered == []
    assert "SUPERNOTIFY Unsubscribing: _remove_listener" in caplog.text
    assert "SUPERNOTIFY Unsubscribing: EventBus._async_remove_listener" in caplog.text


async def test_subscribe_mobile_app_changes_is_debounced_and_ignores_other_changes(hass: HomeAssistant) -> None:
    from datetime import timedelta

    hass_api = HomeAssistantAPI(hass)
    on_change = AsyncMock()
    hass_api.subscribe_mobile_app_changes(on_change, cooldown=1)

    def settle() -> None:
        async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=5))

    # not a mobile app, and not a mobile app's notify action
    register_device(hass_api, device_id="50001111222233334444555566667777", domain="unit_testing", domain_id="hub")
    hass.services.async_register("notify", "smtp", lambda _call: None)
    await hass.async_block_till_done()
    settle()
    await hass.async_block_till_done()
    on_change.assert_not_called()

    # a phone paired, with its notify action registered just after, is one change
    device = register_mobile_app(hass_api, person="person.debounce_test", device_name="New Phone")
    assert device is not None
    await hass.async_block_till_done()
    settle()
    await hass.async_block_till_done()
    assert on_change.await_count == 1

    # and so is it going away
    hass.services.async_remove("notify", "mobile_app_new_phone")
    hass_api._device_registry().async_remove_device(device.id)  # type: ignore[union-attr]
    await hass.async_block_till_done()
    settle()
    await hass.async_block_till_done()
    assert on_change.await_count == 2

    hass_api.disconnect()


def test_build_mobile_app_cache_drops_a_device_that_has_gone(hass: HomeAssistant) -> None:
    hass_api = HomeAssistantAPI(hass)
    device = register_mobile_app(hass_api, person="person.gone_test", device_name="Old Phone")
    assert device is not None
    assert hass_api.mobile_app_by_id("mobile_app_old_phone") is not None

    hass_api._device_registry().async_remove_device(device.id)  # type: ignore[union-attr]
    hass_api.build_mobile_app_cache()

    assert hass_api.mobile_app_by_id("mobile_app_old_phone") is None
    assert hass_api.mobile_app_by_device_id(device.id) is None


async def test_translations_in_configured_language(hass: HomeAssistant) -> None:
    hass.config.language = "it"
    strings = await HomeAssistantAPI(hass).translations("common")

    assert strings["component.supernotify.common.snooze_camera_title"] == "Posticipa le notifiche da {camera}"


def test_smtp_recipients_maps_addresses_to_notify_entities(hass: HomeAssistant) -> None:
    from homeassistant.config_entries import ConfigSubentryData
    from homeassistant.helpers import entity_registry as er

    from tests.components.supernotify.ha_testing import MockConfigEntry

    entry = MockConfigEntry(
        domain="smtp",
        subentries_data=[
            ConfigSubentryData(data={}, subentry_type="recipient", title="Alice", unique_id="alice@example.com"),
            ConfigSubentryData(data={}, subentry_type="recipient", title="Bob", unique_id="bob@example.com"),
        ],
    )
    entry.add_to_hass(hass)
    er.async_get(hass).async_get_or_create(
        "notify", "smtp", f"{entry.entry_id}_alice@example.com", config_entry=entry, suggested_object_id="alice"
    )

    # Bob has no notify entity yet, so can't be sent to
    assert HomeAssistantAPI(hass).smtp_recipients() == {"alice@example.com": "notify.alice"}


def test_media_dirs(hass: HomeAssistant) -> None:
    hass.config.media_dirs = {"local": "/media"}
    assert HomeAssistantAPI(hass).media_dirs == {"local": "/media"}


def test_entity_spoken_names_include_full_entity_name(hass: HomeAssistant) -> None:
    """From Home Assistant 2026.11, an entity's name is composed with its device's, while the
    friendly name stays as it was until the name is changed"""
    from homeassistant.helpers import entity_registry as er

    entry = er.async_get(hass).async_get_or_create("camera", "test", "porch", suggested_object_id="porch")
    hass.states.async_set(entry.entity_id, "idle", {"friendly_name": "Porch"})
    with patch.object(er, "async_get_full_entity_name", return_value="Doorbell Porch", create=True):
        names = HomeAssistantAPI(hass).entity_spoken_names(entry.entity_id)
    assert "doorbell porch" in names
    assert "porch" in names


ADAPTERS = [
    {"name": "eth0", "ipv4": [{"address": "192.168.1.10", "network_prefix": 24}], "ipv6": []},
    {"name": "hassio", "ipv4": [{"address": "172.30.32.1", "network_prefix": 23}], "ipv6": []},
]


@pytest.mark.parametrize(
    ("url", "local"),
    [
        ("http://homeassistant.home.example:8123/api/camera_proxy/camera.drive", True),  # Home Assistant itself
        ("https://my.home.example/local/snap.jpg", True),  # its external URL
        ("https://frigate.my.home.example/api/events/1/snapshot.jpg", True),  # a subdomain of it
        ("https://other.home.example/snap.jpg", False),  # only under the same parent domain
        ("https://my.home.example.evil.test/snap.jpg", False),
        ("https://cdn.example.org/snapshots/1.jpg", True),  # in allowlist_external_urls
        ("https://cdn.example.org/other/1.jpg", False),
        ("http://192.168.1.20/snap.jpg", True),  # on the same network
        ("http://172.30.33.5:5000/api/snap.jpg", True),
        ("http://127.0.0.1:5000/snap.jpg", True),
        ("http://192.168.2.20/snap.jpg", False),
        ("http://169.254.169.254/latest/meta-data/", False),
        ("http://8.8.8.8/snap.jpg", False),
        ("not a url", False),
    ],
)
async def test_is_local_url(hass: HomeAssistant, url: str, local: bool) -> None:
    hass.config.allowlist_external_urls = {"https://cdn.example.org/snapshots/"}
    uut = HomeAssistantAPI(hass)
    uut.internal_url = "http://homeassistant.home.example:8123"
    uut.external_url = "https://my.home.example"

    async def resolve(host: str, _port: int | None) -> list[tuple]:
        # an address as itself, and any name as somewhere on the internet
        literal = host.replace(".", "").isdigit()
        return [(socket.AF_INET, 0, 0, "", (host if literal else "8.8.8.8", 0))]

    with (
        patch("custom_components.supernotify.hass_api.network.async_get_adapters", AsyncMock(return_value=ADAPTERS)),
        patch.object(hass.loop, "getaddrinfo", resolve),
    ):
        assert await uut.is_local_url(url) is local


async def test_is_local_url_for_unresolvable_host(hass: HomeAssistant) -> None:
    uut = HomeAssistantAPI(hass)
    with (
        patch("custom_components.supernotify.hass_api.network.async_get_adapters", AsyncMock(return_value=ADAPTERS)),
        patch.object(hass.loop, "getaddrinfo", AsyncMock(side_effect=socket.gaierror("no such host"))),
    ):
        assert await uut.is_local_url("http://no-such-host.invalid/snap.jpg") is False


async def test_is_local_url_needs_every_address_local(hass: HomeAssistant) -> None:
    """A name that resolves both locally and elsewhere isn't local"""
    uut = HomeAssistantAPI(hass)
    resolved = [(socket.AF_INET, 0, 0, "", ("192.168.1.20", 0)), (socket.AF_INET, 0, 0, "", ("8.8.8.8", 0))]
    with (
        patch("custom_components.supernotify.hass_api.network.async_get_adapters", AsyncMock(return_value=ADAPTERS)),
        patch.object(hass.loop, "getaddrinfo", AsyncMock(return_value=resolved)),
    ):
        assert await uut.is_local_url("http://mixed.example/snap.jpg") is False


def test_discover_devices_skips_service_devices(hass: HomeAssistant) -> None:
    """Issue #377: alexa_devices registers a service device per Amazon account, with no model or
    serial number, which send_sound can't target"""
    from homeassistant.helpers.device_registry import DeviceEntryType

    hass_api = HomeAssistantAPI(hass)
    echo = register_device(hass_api, domain="alexa_devices", domain_id="G090L91173660T4R", model="Echo Dot")
    account = register_device(
        hass_api,
        device_id="10001111222233334444555566667777",
        domain="alexa_devices",
        domain_id="amzn1_account_service_device",
    )
    dev_reg = hass_api._device_registry()
    assert echo and account and dev_reg
    dev_reg.async_update_device(account.id, entry_type=DeviceEntryType.SERVICE)

    devices = hass_api.discover_devices(
        "alexa_devices", device_model_select=SelectionRule({"exclude": ["Speaker Group"]})
    )
    assert [d.device_id for d in devices] == [echo.id]


def test_device_unavailable(hass: HomeAssistant) -> None:
    hass_api = HomeAssistantAPI(hass)
    echo = register_device(hass_api, domain="alexa_devices", domain_id="G090L91173660T4R")
    ent_reg = hass_api._entity_registry()
    assert echo and ent_reg
    assert not hass_api.device_unavailable(echo.id)  # no entities, so nothing to say it's unavailable
    assert not hass_api.device_unavailable("nosuchdevice")

    entity_ids = [
        ent_reg.async_get_or_create(domain, "alexa_devices", f"G090L91173660T4R-{domain}", device_id=echo.id).entity_id
        for domain in ("switch", "sensor", "notify")
    ]
    ent_reg.async_get_or_create("binary_sensor", "alexa_devices", "G090L91173660T4R-no-state", device_id=echo.id)
    for entity_id in entity_ids:
        set_state(hass_api, entity_id, "unavailable")
    assert hass_api.device_unavailable(echo.id)  # the entity with no state doesn't count

    set_state(hass_api, entity_ids[0], "off")
    assert not hass_api.device_unavailable(echo.id)


async def test_build_conditions_strict_unloads_only_nested_checkers(hass: HomeAssistant) -> None:
    """The checkers built just to test nested templates are released; the one returned is kept"""
    hass_api = HomeAssistantAPI(hass)
    unloaded: list[object] = []
    original_unload = ConditionsChecker.async_unload

    def tracking_unload(self: ConditionsChecker) -> None:
        unloaded.append(self)
        original_unload(self)

    with patch.object(ConditionsChecker, "async_unload", tracking_unload):
        checker = await hass_api.build_conditions(
            cv.CONDITIONS_SCHEMA({
                "condition": "or",
                "conditions": [
                    {"condition": "template", "value_template": "{{ true }}"},
                    {"condition": "template", "value_template": "{{ false }}"},
                ],
            }),
            strict=True,
        )
    assert checker is not None
    assert len(unloaded) == 2
    assert checker not in unloaded


async def test_build_conditions_unloads_checker_that_fails(hass: HomeAssistant) -> None:
    hass_api = HomeAssistantAPI(hass)
    unloaded: list[object] = []
    original_unload = ConditionsChecker.async_unload

    def tracking_unload(self: ConditionsChecker) -> None:
        unloaded.append(self)
        original_unload(self)

    with patch.object(ConditionsChecker, "async_unload", tracking_unload), pytest.raises(Exception):  # noqa: B017
        await hass_api.build_conditions(
            cv.CONDITIONS_SCHEMA({"condition": "template", "value_template": "{{ no_such_variable > 1 }}"}),
            strict=True,
        )
    assert len(unloaded) == 1
