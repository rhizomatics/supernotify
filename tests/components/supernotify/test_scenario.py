from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant.const import CONF_ACTION, CONF_ALIAS, CONF_CONDITIONS, CONF_ENABLED
from homeassistant.helpers.issue_registry import IssueSeverity
from pytest_unordered import unordered

from custom_components.supernotify.const import (
    ATTR_PRIORITY,
    ATTR_SCENARIOS_APPLY,
    ATTR_SCENARIOS_CONSTRAIN,
    CONF_DELIVERY,
    CONF_INCLUSION,
    CONF_TRANSPORT,
    PRIORITY_CRITICAL,
    PRIORITY_MEDIUM,
)
from custom_components.supernotify.delivery import Delivery
from custom_components.supernotify.engine import TRANSPORTS
from custom_components.supernotify.envelope import Envelope
from custom_components.supernotify.hass_api import HomeAssistantAPI
from custom_components.supernotify.model import ConditionVariables, TargetRequired
from custom_components.supernotify.notification import Notification
from custom_components.supernotify.scenario import Scenario
from custom_components.supernotify.schema import SCENARIO_SCHEMA, EnvelopeOutcome
from custom_components.supernotify.transports.alexa_devices import AlexaDevicesTransport

from .doubles_lib import DummyTransport
from .hass_setup_lib import TestingContext

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)


async def test_simple_create(mock_hass_api: HomeAssistantAPI, mock_delivery_registry) -> None:
    uut = Scenario("testing", {}, mock_delivery_registry, mock_hass_api)
    assert await uut.validate()
    assert await uut.validate()
    assert not uut.evaluate(ConditionVariables())


async def test_simple_trace(mock_hass_api: HomeAssistantAPI, mock_delivery_registry) -> None:
    uut = Scenario("testing", {}, mock_delivery_registry, mock_hass_api)
    assert await uut.validate()
    assert await uut.validate()
    assert not await uut.trace(ConditionVariables())


async def test_validate(mock_hass_api: HomeAssistantAPI, mock_delivery_registry) -> None:
    uut = Scenario(
        "testing",
        {"delivery": {"good": {}, "bad": {}, "ok": {}}, "action_groups": ["lights", "snoozes"]},
        mock_delivery_registry,
        mock_hass_api,
    )
    mock_delivery_registry.deliveries = {"good": Delivery("good", {}, Mock()), "ok": Delivery("ok", {}, Mock())}
    assert not await uut.validate(valid_action_group_names=["snoozes"])
    assert "bad" not in uut.delivery_overrides
    assert "good" in uut.delivery_overrides
    assert "ok" in uut.delivery_overrides
    assert "lights" not in uut.action_groups
    assert "snoozes" in uut.action_groups
    assert uut.startup_issue_count == 2

    mock_hass_api.raise_issue.assert_any_call(  # type: ignore
        "scenario_testing_delivery_bad",
        is_fixable=False,
        issue_key="scenario_delivery",
        issue_map={"scenario": "testing", "delivery": "bad", "deliveries": "good, ok"},
        learn_more_url="https://supernotify.rhizomatics.org.uk/configuration/scenarios/",
        severity=IssueSeverity.WARNING,
    )
    mock_hass_api.raise_issue.assert_called_with(  # type: ignore
        "scenario_testing_action_group_lights",
        is_fixable=False,
        issue_key="scenario_action_group",
        issue_map={"scenario": "testing", "action_group": "lights", "action_groups": "snoozes"},
        learn_more_url="https://supernotify.rhizomatics.org.uk/configuration/scenarios/",
        severity=IssueSeverity.WARNING,
    )


async def test_validate_logs_deliveries_switched_on(
    mock_hass_api: HomeAssistantAPI, mock_delivery_registry, caplog
) -> None:
    mock_delivery_registry.deliveries = {
        name: Delivery(name, {}, Mock()) for name in ("chime_person", "email", "alexa")
    }
    uut = Scenario(
        "xmas",
        {
            "delivery": {
                "chime_person": {CONF_ENABLED: True},
                "email": {"data": {"priority": "high"}},
                "alexa": {CONF_ENABLED: None},
            }
        },
        mock_delivery_registry,
        mock_hass_api,
    )
    with caplog.at_level(logging.INFO, logger="custom_components.supernotify.scenario"):
        assert await uut.validate()

    switched_on = [r.getMessage() for r in caplog.records if "switches on" in r.getMessage()]
    assert len(switched_on) == 1
    assert "Scenario xmas switches on chime_person, email for every notification" in switched_on[0]


async def test_validate_no_log_when_only_overriding(
    mock_hass_api: HomeAssistantAPI, mock_delivery_registry, caplog
) -> None:
    mock_delivery_registry.deliveries = {"chime_person": Delivery("chime_person", {}, Mock())}
    uut = Scenario("xmas", {"delivery": {"chime_person": {CONF_ENABLED: None}}}, mock_delivery_registry, mock_hass_api)
    with caplog.at_level(logging.INFO, logger="custom_components.supernotify.scenario"):
        assert await uut.validate()

    assert not [r for r in caplog.records if "switches on" in r.getMessage()]


async def test_repair_for_bad_conditions(mock_hass_api: HomeAssistantAPI, mock_delivery_registry) -> None:
    mock_hass_api.build_conditions = AsyncMock(side_effect=Exception("integrations"))  # type: ignore[method-assign]
    uut = Scenario("testing", {CONF_CONDITIONS: [{"condition": "xor"}]}, mock_delivery_registry, mock_hass_api)
    await uut.validate()
    # the error alone, since the repair's own text says what's wrong, in the user's language
    mock_hass_api.raise_issue.assert_called_with(  # type: ignore[attr-defined]
        "scenario_testing_condition",
        is_fixable=False,
        issue_key="scenario_condition",
        issue_map={"scenario": "testing", "error": "integrations"},
        severity=IssueSeverity.ERROR,
        learn_more_url="https://supernotify.rhizomatics.org.uk/configuration/scenarios/",
    )


async def test_conditional_create(hass: HomeAssistant, mock_delivery_registry) -> None:
    hass_api = HomeAssistantAPI(hass)
    uut = Scenario(
        "testing",
        SCENARIO_SCHEMA({
            CONF_ALIAS: "test001",
            CONF_CONDITIONS: {
                "condition": "and",
                "conditions": [
                    {
                        "condition": "state",
                        "entity_id": "alarm_control_panel.home_alarm_control",
                        "state": ["armed_home", "armed_away"],
                    },
                    {
                        "condition": "template",
                        "value_template": "{{notification_priority in ['critical']}}",
                    },
                ],
            },
        }),
        mock_delivery_registry,
        hass_api,
    )
    assert await uut.validate()
    assert await uut.validate()
    assert not uut.evaluate(ConditionVariables([], [], [], PRIORITY_MEDIUM, {}))

    hass.states.async_set("alarm_control_panel.home_alarm_control", "armed_home")

    assert uut.evaluate(ConditionVariables([], [], [], PRIORITY_CRITICAL, {}))


def test_invalid_scenario_name(hass: HomeAssistant) -> None:
    import pytest
    import voluptuous as vol

    with pytest.raises(vol.Invalid, match="reserved scenario name"):
        TestingContext(homeassistant=hass, scenarios={"NO_SCENARIO": {}})


async def test_select_scenarios(hass: HomeAssistant) -> None:

    ctx = TestingContext(
        homeassistant=hass,
        scenarios={
            "select_only": {},
            "cold_day": {
                "alias": "Its a cold day",
                "conditions": {
                    "condition": "template",
                    "value_template": """
                            {% set n = states('sensor.outside_temperature') | float %}
                            {{ n <= 10 }}""",
                },
            },
            "hot_day": {
                "alias": "Its a very hot day",
                "conditions": {
                    "condition": "template",
                    "value_template": """
                                    {% set n = states('sensor.outside_temperature') | float %}
                                    {{ 30 <= n }}""",
                },
            },
        },
    )
    # register entity first so template validates
    hass.states.async_set("sensor.outside_temperature", "20")
    await ctx.test_initialize()
    uut = Notification(ctx)
    await uut.initialize()
    hass.states.async_set("sensor.outside_temperature", "42")
    enabled = await uut.select_scenarios()
    assert enabled == ["hot_day"]

    hass.states.async_set("sensor.outside_temperature", "5")
    enabled = await uut.select_scenarios()
    assert enabled == ["cold_day"]

    hass.states.async_set("sensor.outside_temperature", "15")
    enabled = await uut.select_scenarios()
    assert enabled == []


async def test_scenario_templating(hass: HomeAssistant) -> None:
    ctx = TestingContext(
        homeassistant=hass,
        scenarios={
            "softly_softly": {
                "alias": "Gentle notification",
                "delivery": {
                    "alexa": {
                        "data": {
                            "message_template": '<amazon:effect name="whispered">{{notification_message}}</amazon:effect>',
                            "title_template": "",
                        }
                    }
                },
            },
            "emotional": {
                "alias": "emotional",
                "delivery": {
                    "alexa": {
                        "data": {
                            "message_template": '<amazon:emotion name="excited" intensity="medium">{{notification_message}}</amazon:emotion>'
                        }
                    }
                },
            },
        },
        deliveries={
            "smtp": {CONF_TRANSPORT: "email", CONF_ACTION: "notify.smtp"},
            "alexa": {CONF_TRANSPORT: "alexa_devices"},
        },
        transport_types=TRANSPORTS,
        viable_transport_types=[AlexaDevicesTransport],
    )
    await ctx.test_initialize()

    notification = Notification(
        ctx,
        message="Hello from Home",
        title="Home Notification",
        action_data={"apply_scenarios": ["softly_softly"]},
    )
    await notification.initialize()

    smtp_envelope = Envelope(ctx.delivery("smtp"), notification, context=ctx)
    assert smtp_envelope._compute_message() == "Hello from Home"
    assert smtp_envelope._compute_title() == "Home Notification"
    alexa_envelope = Envelope(ctx.delivery("alexa"), notification, context=ctx)
    assert alexa_envelope._compute_message() == '<amazon:effect name="whispered">Hello from Home</amazon:effect>'
    assert alexa_envelope._compute_title() is None

    notification = Notification(
        ctx, message="Please Sir", action_data={"apply_scenarios": ["softly_softly", "emotional"]}
    )
    await notification.initialize()
    smtp_envelope = Envelope(ctx.delivery("smtp"), notification, context=ctx)
    assert smtp_envelope._compute_message() == "Please Sir"
    alexa_envelope = Envelope(ctx.delivery("alexa"), notification, context=ctx)
    assert (
        alexa_envelope._compute_message()
        == '<amazon:emotion name="excited" intensity="medium"><amazon:effect name="whispered">Please Sir</amazon:effect></amazon:emotion>'
    )

    notification = Notification(
        ctx, message="Please Sir", action_data={"apply_scenarios": ["emotional", "softly_softly"]}
    )
    await notification.initialize()
    alexa_envelope = Envelope(ctx.delivery("alexa"), notification, context=ctx)
    assert (
        alexa_envelope._compute_message()
        == '<amazon:effect name="whispered"><amazon:emotion name="excited" intensity="medium">Please Sir</amazon:emotion></amazon:effect>'
    )


async def test_scenario_constraint(hass: HomeAssistant) -> None:
    ctx = TestingContext(
        homeassistant=hass,
        scenarios={
            "Alarm": {CONF_DELIVERY: {"chime": {}}},
            "Mostly": {
                CONF_ALIAS: "test001",
                CONF_DELIVERY: {"siren": {}},
                CONF_CONDITIONS: {
                    "condition": "and",
                    "conditions": [
                        {
                            "condition": "template",
                            "value_template": "{{notification_priority not in ['critical']}}",
                        },
                    ],
                },
            },
        },
        deliveries={
            "plain_email": {CONF_TRANSPORT: "dummy", CONF_INCLUSION: "default"},
            "mobile": {CONF_TRANSPORT: "dummy", CONF_INCLUSION: "default"},
            "siren": {CONF_TRANSPORT: "dummy", CONF_INCLUSION: "scenario"},
            "chime": {CONF_TRANSPORT: "dummy", CONF_INCLUSION: "scenario"},
        },
        transport_types=[DummyTransport],
    )

    await ctx.test_initialize()

    uut = Notification(ctx, "testing 123", action_data={ATTR_SCENARIOS_APPLY: ["Alarm"]})
    await uut.initialize()
    assert list(uut.selected_deliveries) == unordered("plain_email", "mobile", "chime", "siren")
    uut = Notification(
        ctx,
        "testing 123",
        action_data={ATTR_SCENARIOS_CONSTRAIN: ["NO_SCENARIO"], ATTR_SCENARIOS_APPLY: ["Alarm"]},
    )
    await uut.initialize()
    assert list(uut.selected_deliveries) == unordered("plain_email", "mobile", "chime")  # siren constrained
    assert uut.constrain_scenario_names == ["NO_SCENARIO"]
    assert list(uut.enabled_scenarios) == ["Alarm"]

    uut = Notification(
        ctx,
        "testing 123",
        action_data={ATTR_SCENARIOS_CONSTRAIN: "NO_SCENARIO"},
    )
    await uut.initialize()
    assert list(uut.selected_deliveries) == unordered("plain_email", "mobile")
    assert uut.constrain_scenario_names == ["NO_SCENARIO"]
    assert uut.enabled_scenarios == {}


async def test_scenario_suppress(hass: HomeAssistant) -> None:

    ctx = TestingContext(
        homeassistant=hass,
        deliveries={
            "plain_email": {CONF_TRANSPORT: "dummy", CONF_INCLUSION: "scenario"},
            "mobile": {CONF_TRANSPORT: "dummy", CONF_INCLUSION: "scenario"},
            "siren": {CONF_TRANSPORT: "dummy", CONF_INCLUSION: "scenario"},
            "chime": {CONF_TRANSPORT: "dummy", CONF_INCLUSION: "scenario"},
        },
        transport_types=[DummyTransport],
        scenarios={
            "Alarm": {CONF_DELIVERY: {"chime": {}}},
            "No_Mobile": {CONF_DELIVERY: {"mobile": {"enabled": False}}},
            "DevNull": {},
            "Mostly": {
                CONF_ALIAS: "test001",
                CONF_DELIVERY: {"siren": {}},
                CONF_CONDITIONS: {
                    "condition": "and",
                    "conditions": [
                        {
                            "condition": "template",
                            "value_template": "{{notification_priority not in ['critical']}}",
                        },
                    ],
                },
            },
        },
    )
    await ctx.test_initialize()

    # Only deliveries for enabled scenarios
    uut = Notification(ctx, "testing 123", action_data={ATTR_SCENARIOS_APPLY: ["Alarm"]})
    await uut.initialize()
    assert uut.applied_scenario_names == ["Alarm"]
    assert uut.selected_scenario_names == ["Mostly"]
    assert list(uut.selected_deliveries) == unordered("chime", "siren")

    # No selected scenarios
    uut = Notification(ctx, "testing 123", action_data={ATTR_PRIORITY: PRIORITY_CRITICAL})
    await uut.initialize()
    assert uut.applied_scenario_names == []
    assert uut.selected_scenario_names == []
    assert list(uut.selected_deliveries) == []

    # Single scenario with no deliveries
    uut = Notification(
        ctx,
        "testing 123",
        action_data={ATTR_SCENARIOS_APPLY: ["DevNull"], ATTR_SCENARIOS_CONSTRAIN: ["DevNull"]},
    )
    await uut.initialize()
    assert uut.applied_scenario_names == ["DevNull"]
    assert list(uut.enabled_scenarios.keys()) == ["DevNull"]
    assert list(uut.selected_deliveries) == []

    # Switch off one delivery
    uut = Notification(
        ctx,
        "testing 123",
        action_data={ATTR_SCENARIOS_APPLY: ["No_Mobile"], ATTR_SCENARIOS_CONSTRAIN: ["No_Mobile"]},
    )


async def test_scenario_selectively_disable_delivery(hass: HomeAssistant) -> None:

    ctx = TestingContext(
        homeassistant=hass,
        deliveries={
            "plain_email": {CONF_TRANSPORT: "dummy", CONF_INCLUSION: "default"},
            "mobile": {CONF_TRANSPORT: "dummy", CONF_INCLUSION: "default"},
            "siren": {CONF_TRANSPORT: "dummy", CONF_INCLUSION: "default"},
            "chime": {CONF_TRANSPORT: "dummy", CONF_INCLUSION: "default"},
        },
        transport_types=[DummyTransport],
        scenarios={"No_Mobile": {CONF_DELIVERY: {"mobile": {"enabled": False}}}},
    )
    await ctx.test_initialize()

    # Switch off one delivery
    uut = Notification(
        ctx,
        "testing 123",
        action_data={ATTR_SCENARIOS_APPLY: ["No_Mobile"], ATTR_SCENARIOS_CONSTRAIN: ["No_Mobile"]},
    )
    await uut.initialize()
    assert uut.applied_scenario_names == ["No_Mobile"]
    assert list(uut.enabled_scenarios.keys()) == ["No_Mobile"]
    assert list(uut.selected_deliveries) == unordered("plain_email", "siren", "chime")


async def test_scenario_selectively_override_delivery(hass: HomeAssistant) -> None:

    ctx = TestingContext(
        homeassistant=hass,
        deliveries={
            "plain_email": {CONF_TRANSPORT: "dummy", CONF_INCLUSION: "default"},
            "sms": {CONF_TRANSPORT: "dummy", CONF_INCLUSION: "default"},
        },
        transport_types=[DummyTransport],
        scenarios={"Spammy": {CONF_DELIVERY: {"plain_email": {"data": {"priority": "low"}}}}},
    )
    await ctx.test_initialize()

    uut = Notification(
        ctx,
        "testing 123",
        target="abc123",
        action_data={ATTR_SCENARIOS_APPLY: ["Spammy"], ATTR_SCENARIOS_CONSTRAIN: ["Spammy"]},
    )
    await uut.initialize()
    await uut.deliver()
    assert uut.applied_scenario_names == ["Spammy"]
    assert len(uut.delivered_envelopes) == 2
    # type:ignore
    emailed: Envelope = uut.deliveries["plain_email"][EnvelopeOutcome.SUCCESS][0]  # type: ignore
    # type:ignore
    texted: Envelope = uut.deliveries["sms"][EnvelopeOutcome.SUCCESS][0]  # type: ignore
    assert emailed.priority == "low"
    assert texted.priority == "medium"


async def test_scenario_override_only_preselected_delivery(hass: HomeAssistant) -> None:

    ctx = TestingContext(
        homeassistant=hass,
        deliveries={
            "plain_email": {CONF_TRANSPORT: "dummy", CONF_INCLUSION: "explicit"},
            "text": {CONF_TRANSPORT: "dummy", CONF_INCLUSION: "default"},
        },
        transport_types=[DummyTransport],
        scenarios={"Spammy": {CONF_DELIVERY: {"plain_email": {"enabled": None, "data": {"priority": "low"}}}}},
    )
    await ctx.test_initialize()

    uut = Notification(
        ctx,
        "testing 123",
        target="abc123",
        action_data={ATTR_SCENARIOS_APPLY: ["Spammy"], ATTR_SCENARIOS_CONSTRAIN: ["Spammy"]},
    )
    await uut.initialize()
    await uut.deliver()
    assert uut.applied_scenario_names == ["Spammy"]
    assert len(uut.delivered_envelopes) == 1
    # type:ignore
    assert uut.deliveries["text"][EnvelopeOutcome.SUCCESS][0].delivery_name == "text"  # type: ignore


@pytest.mark.parametrize(
    ("enabled", "selection", "scenario", "sent"),
    [
        # empty: changed if it's sent anyway, and not otherwise
        ({"enabled": None}, None, None, ["text"]),
        ({"enabled": None}, None, True, ["plain_email", "text"]),
        ({"enabled": None}, None, False, ["text"]),
        ({"enabled": None}, "fixed", True, []),
        # left out or true: switched on, whatever a scenario says
        ({}, None, None, ["plain_email", "text"]),
        ({}, None, False, ["plain_email", "text"]),
        ({"enabled": True}, None, False, ["plain_email", "text"]),
        ({"enabled": False}, None, True, ["text"]),
    ],
)
async def test_enabled_in_call(
    hass: HomeAssistant, enabled: dict[str, Any], selection: str | None, scenario: bool | None, sent: list[str]
) -> None:
    """A delivery named in a call is meant to be used, unless `enabled` is false, or empty to only change it"""
    ctx = TestingContext(
        homeassistant=hass,
        deliveries={
            "plain_email": {CONF_TRANSPORT: "dummy", CONF_INCLUSION: "explicit"},
            "text": {CONF_TRANSPORT: "dummy", CONF_INCLUSION: "default"},
        },
        transport_types=[DummyTransport],
        scenarios={"Situation": {CONF_DELIVERY: {"plain_email": {"enabled": scenario}}}},
    )
    await ctx.test_initialize()
    action_data: dict[str, Any] = {
        ATTR_SCENARIOS_APPLY: ["Situation"],
        "delivery": {"plain_email": {**enabled, "data": {"priority": "low"}}},
    }
    if selection:
        action_data["delivery_selection"] = selection
    uut = Notification(ctx, "testing 123", target="abc123", action_data=action_data)
    await uut.initialize()
    await uut.deliver()
    assert sorted(e.delivery_name for e in uut.delivered_envelopes) == sent
    # its data is used wherever it is sent
    assert all(e.priority == "low" for e in uut.delivered_envelopes if e.delivery_name == "plain_email")


async def test_empty_enabled_in_call_by_transport_name(hass: HomeAssistant) -> None:
    """Every delivery of the transport is changed, where it's sent, and none switched on"""
    ctx = TestingContext(
        homeassistant=hass,
        deliveries={
            "quiet": {CONF_TRANSPORT: "dummy", CONF_INCLUSION: "explicit"},
            "text": {CONF_TRANSPORT: "dummy", CONF_INCLUSION: "default"},
        },
        transport_types=[DummyTransport],
    )
    await ctx.test_initialize()
    action_data = {"delivery": {"dummy": {"enabled": None, "data": {"priority": "low"}}}}
    uut = Notification(ctx, "testing 123", target="abc123", action_data=action_data)
    await uut.initialize()
    await uut.deliver()
    assert [(e.delivery_name, e.priority) for e in uut.delivered_envelopes] == [("text", "low")]


async def test_scenario_supplied_target(hass: HomeAssistant) -> None:

    ctx = TestingContext(
        homeassistant=hass,
        deliveries={
            "plain_email": {CONF_TRANSPORT: "dummy", CONF_INCLUSION: "default"},
            "sms": {CONF_TRANSPORT: "dummy", CONF_INCLUSION: "default"},
        },
        transport_types=[DummyTransport],
        scenarios={"Spammy": {CONF_DELIVERY: {"plain_email": {"target": ["spambox@myhome.org"]}}}},
    )
    await ctx.test_initialize()

    uut = Notification(
        ctx,
        "testing 123",
        target="abc123",
        action_data={ATTR_SCENARIOS_APPLY: ["Spammy"], ATTR_SCENARIOS_CONSTRAIN: ["Spammy"]},
    )
    await uut.initialize()
    await uut.deliver()
    assert uut.applied_scenario_names == ["Spammy"]
    assert len(uut.delivered_envelopes) == 2
    # type:ignore
    emailed: Envelope = uut.deliveries["plain_email"][EnvelopeOutcome.SUCCESS][0]  # type: ignore
    # type:ignore
    texted: Envelope = uut.deliveries["sms"][EnvelopeOutcome.SUCCESS][0]  # type: ignore
    assert "spambox@myhome.org" in emailed.target.email
    assert "spambox@myhome.org" not in texted.target.email


async def test_attributes(hass: HomeAssistant, mock_delivery_registry) -> None:
    hass_api = HomeAssistantAPI(hass)
    mock_delivery_registry.deliveries = {
        "doorbell_chime_alexa": Delivery("doorbell_chime_alexa", {}, Mock()),
        "email": Delivery("email", {}, Mock()),
    }
    uut = Scenario(
        "testing",
        SCENARIO_SCHEMA({
            "media": {"camera_entity_id": "camera.doorbell"},
            "delivery": {"doorbell_chime_alexa": {"data": {"amazon_magic_id": "a77464"}}, "email": {}},
            "conditions": {
                "condition": "and",
                "conditions": [
                    {
                        "condition": "not",
                        "conditions": [
                            {
                                "condition": "state",
                                "enabled": True,
                                "entity_id": "alarm_control_panel.home_alarm_control",
                                "state": "disarmed",
                            }
                        ],
                    },
                    {"condition": "time", "after": "21:30:00", "before": "06:30:00"},
                ],
            },
        }),
        mock_delivery_registry,
        hass_api,
    )
    hass.states.async_set("alarm_control_panel.home_alarm_control", "armed_home")
    assert await uut.validate()
    attrs = uut.attributes()

    assert attrs["delivery"]["doorbell_chime_alexa"].data["amazon_magic_id"] == "a77464"


async def test_secondary_scenario(hass: HomeAssistant, mock_delivery_registry) -> None:
    hass_api = HomeAssistantAPI(hass)
    uut = Scenario(
        "testing",
        SCENARIO_SCHEMA({
            CONF_CONDITIONS: {
                "condition": "template",
                "value_template": '{{"scenario-possible-danger" in applied_scenarios}}',
            }
        }),
        mock_delivery_registry,
        hass_api,
    )
    assert await uut.validate()
    cvars = ConditionVariables(["scenario-no-danger", "sunny"], [], [], PRIORITY_MEDIUM, {})
    assert await uut.validate()

    assert not uut.evaluate(cvars)
    cvars.applied_scenarios.append("scenario-possible-danger")
    assert uut.evaluate(cvars)


async def test_scenario_unknown_var(hass: HomeAssistant, mock_delivery_registry) -> None:
    hass_api = HomeAssistantAPI(hass)
    uut = Scenario(
        "testing",
        SCENARIO_SCHEMA({
            CONF_CONDITIONS: {
                "condition": "template",
                "value_template": '{{weather == "sunny" and "danger" in applied_scenarios}}',
            }
        }),
        mock_delivery_registry,
        hass_api,
    )
    assert not await uut.validate()


async def test_scenario_complex_hass_entities(hass: HomeAssistant, mock_delivery_registry) -> None:
    hass_api = HomeAssistantAPI(hass)
    hass.states.async_set("sensor.issues", "23")
    uut = Scenario(
        "testing",
        SCENARIO_SCHEMA({
            CONF_CONDITIONS: {
                "condition": "or",
                "alias": "test complicated logic",
                "conditions": [
                    {
                        "condition": "and",
                        "conditions": [
                            # impossible AND, for test stability
                            {"condition": "sun", "after": "sunset", "before": "sunrise"},
                            {"condition": "sun", "before": "sunset", "after": "sunrise"},
                        ],
                    },
                    {
                        "condition": "not",
                        "conditions": [{"condition": "state", "entity_id": "sensor.issues", "state": "24"}],
                    },
                ],
            }
        }),
        mock_delivery_registry,
        hass_api,
    )
    assert await uut.validate()
    assert uut.evaluate(ConditionVariables())
    hass.states.async_set("sensor.issues", "24")
    assert not uut.evaluate(ConditionVariables())


async def test_scenario_shortcut_style(hass: HomeAssistant, mock_delivery_registry) -> None:
    hass_api = HomeAssistantAPI(hass)
    uut = Scenario(
        "testing",
        SCENARIO_SCHEMA({CONF_CONDITIONS: "{{ (state_attr('device_tracker.iphone', 'battery_level')|int) > 50 }}"}),
        mock_delivery_registry,
        hass_api,
    )
    hass.states.async_set("device_tracker.iphone", "on", attributes={"battery_level": 12})
    assert await uut.validate()
    assert not uut.evaluate(ConditionVariables())
    hass.states.async_set("device_tracker.iphone", "on", attributes={"battery_level": 60})
    assert uut.evaluate(ConditionVariables())


async def test_trace(hass: HomeAssistant, mock_delivery_registry) -> None:
    hass_api = HomeAssistantAPI(hass)
    uut = Scenario(
        "testing",
        SCENARIO_SCHEMA({
            CONF_CONDITIONS: {"condition": "template", "value_template": "{{'scenario-alert' in applied_scenarios}}"}
        }),
        mock_delivery_registry,
        hass_api,
    )
    assert await uut.validate()
    assert await uut.trace(
        ConditionVariables(["scenario-alert"], [], [], PRIORITY_MEDIUM, {"AT_HOME": [{"name": "bob"}]})
    )
    assert uut.last_trace is not None
    _LOGGER.info("trace: %s", uut.last_trace.as_dict())


async def test_scenario_wildcard_disables_deliveries(hass: HomeAssistant) -> None:
    ctx = TestingContext(
        homeassistant=hass,
        scenarios={
            "Suppress": {
                CONF_DELIVERY: {".*": {"enabled": False}},
                CONF_CONDITIONS: "{{'noisy' in notification_message|lower}}",
            },
        },
        deliveries={
            "plain_email": {CONF_TRANSPORT: "dummy", CONF_INCLUSION: "default"},
            "mobile": {CONF_TRANSPORT: "dummy", CONF_INCLUSION: "default"},
            "siren": {CONF_TRANSPORT: "dummy", CONF_INCLUSION: "default"},
            "chime": {CONF_TRANSPORT: "dummy", CONF_INCLUSION: "default"},
        },
        transport_types=[DummyTransport],
    )

    await ctx.test_initialize()

    uut = Notification(ctx, "testing 123")
    await uut.initialize()
    assert list(uut.enabled_scenarios.keys()) == []
    assert list(uut.selected_deliveries) == unordered("plain_email", "mobile", "chime", "siren")

    uut = Notification(ctx, "noisy message")
    await uut.initialize()
    assert list(uut.enabled_scenarios.keys()) == ["Suppress"]
    assert list(uut.selected_deliveries) == []


async def test_scenario_wildcard_overrides_deliveries(hass: HomeAssistant) -> None:
    ctx = TestingContext(
        homeassistant=hass,
        scenarios={
            "Deprioritize": {
                CONF_DELIVERY: {".*": {"enabled": None, "data": {"priority": "low"}}},
                CONF_CONDITIONS: "{{'noisy' in notification_message|lower}}",
            },
        },
        deliveries={
            "plain_email": {CONF_TRANSPORT: "dummy", CONF_INCLUSION: "default"},
            "mobile": {CONF_TRANSPORT: "dummy", CONF_INCLUSION: "scenario"},
            "siren": {CONF_TRANSPORT: "dummy", CONF_ENABLED: False},
            "chime": {CONF_TRANSPORT: "dummy", CONF_INCLUSION: "default"},
        },
        transport_types={DummyTransport: {"target_required": TargetRequired.OPTIONAL}},
    )

    await ctx.test_initialize()

    scenario: Scenario = ctx.scenario_registry.scenarios["Deprioritize"]
    assert scenario.enabling_deliveries() == []
    assert scenario.disabling_deliveries() == []
    assert scenario.relevant_deliveries() == unordered("plain_email", "chime", "siren", "mobile")

    uut = Notification(ctx, "testing 123")
    await uut.initialize()
    assert list(uut.enabled_scenarios.keys()) == []
    assert list(uut.selected_deliveries) == unordered("plain_email", "chime")

    uut = Notification(ctx, "noisy message")
    await uut.initialize()
    await uut.deliver()
    assert list(uut.enabled_scenarios.keys()) == ["Deprioritize"]
    assert list(uut.selected_deliveries) == unordered("plain_email", "chime")
    for env in uut.delivered_envelopes:
        assert env.priority == "low"


async def test_scenario_wildcard_does_not_force_enable_scenario_selected_delivery(hass: HomeAssistant) -> None:
    # Regression test: a wildcard delivery override with no `enabled` key (as commonly
    # written, e.g. `.*: {data: {...}}`) must not force-select a delivery whose own
    # `selection: scenario` means it should only fire when its own scenario matches.
    ctx = TestingContext(
        homeassistant=hass,
        scenarios={
            "Deprioritize": {
                CONF_DELIVERY: {".*": {"data": {"priority": "low"}}},
                CONF_CONDITIONS: "{{'noisy' in notification_message|lower}}",
            },
        },
        deliveries={
            "plain_email": {CONF_TRANSPORT: "dummy", CONF_INCLUSION: "default"},
            "mobile": {CONF_TRANSPORT: "dummy", CONF_INCLUSION: "scenario"},
            "siren": {CONF_TRANSPORT: "dummy", CONF_ENABLED: False},
            "chime": {CONF_TRANSPORT: "dummy", CONF_INCLUSION: "default"},
        },
        transport_types={DummyTransport: {"target_required": TargetRequired.OPTIONAL}},
    )

    await ctx.test_initialize()

    scenario: Scenario = ctx.scenario_registry.scenarios["Deprioritize"]
    assert scenario.enabling_deliveries() == []
    assert scenario.disabling_deliveries() == []
    assert scenario.relevant_deliveries() == unordered("plain_email", "chime", "siren", "mobile")

    uut = Notification(ctx, "noisy message")
    await uut.initialize()
    await uut.deliver()
    assert list(uut.enabled_scenarios.keys()) == ["Deprioritize"]
    assert list(uut.selected_deliveries) == unordered("plain_email", "chime")
    for env in uut.delivered_envelopes:
        assert env.priority == "low"


async def test_scenario_wildcard_and_literal_apply(hass: HomeAssistant) -> None:
    ctx = TestingContext(
        homeassistant=hass,
        scenarios={
            "Suppress": {
                CONF_DELIVERY: {"plain_email": {"enabled": True}, ".*": {"enabled": False}},
                CONF_CONDITIONS: "{{'noisy' in notification_message|lower}}",
            },
        },
        deliveries={
            "plain_email": {CONF_TRANSPORT: "dummy"},
            "mobile": {CONF_TRANSPORT: "dummy"},
            "siren": {CONF_TRANSPORT: "dummy"},
            "chime": {CONF_TRANSPORT: "dummy"},
        },
        transport_types=[DummyTransport],
    )

    await ctx.test_initialize()

    uut = Notification(ctx, "noisy message")
    await uut.initialize()
    assert list(uut.enabled_scenarios.keys()) == ["Suppress"]
    assert list(uut.selected_deliveries) == ["plain_email"]


async def test_scenario_delivery_as_list(mock_hass_api: HomeAssistantAPI, mock_delivery_registry) -> None:
    # Lines 79-80: delivery specified as a list → each entry enabled by default
    from custom_components.supernotify.const import CONF_DELIVERY

    mock_delivery_registry.deliveries = {
        "chime": Mock(),
        "email": Mock(),
    }
    uut = Scenario("test_list", {CONF_DELIVERY: ["chime", "email"]}, mock_delivery_registry, mock_hass_api)
    assert "chime" in uut._config_delivery
    assert "email" in uut._config_delivery


async def test_scenario_delivery_as_string(mock_hass_api: HomeAssistantAPI, mock_delivery_registry) -> None:
    # Lines 83-84: delivery specified as a single string → that delivery enabled
    from custom_components.supernotify.const import CONF_DELIVERY

    mock_delivery_registry.deliveries = {"chime": Mock()}
    uut = Scenario("test_str", {CONF_DELIVERY: "chime"}, mock_delivery_registry, mock_hass_api)
    assert "chime" in uut._config_delivery


async def test_scenario_delivery_invalid_type(mock_hass_api: HomeAssistantAPI, mock_delivery_registry) -> None:
    # Lines 90-91: delivery data is truthy but not list/str/dict → warning, empty config
    from custom_components.supernotify.const import CONF_DELIVERY

    uut = Scenario("test_invalid", {CONF_DELIVERY: 123}, mock_delivery_registry, mock_hass_api)
    assert uut._config_delivery == {}


async def test_scenario_condition_on_notification_actions(hass: HomeAssistant) -> None:
    # issue #311: send notifications with buttons only to a delivery that can show them
    ctx = TestingContext(
        homeassistant=hass,
        scenarios={
            "needs_buttons": {
                CONF_DELIVERY: {"pushover_push": {"enabled": False}, "mobile": {}},
                CONF_CONDITIONS: "{{ (notification_actions + notification_action_groups) | length > 0 }}",
            },
        },
        deliveries={
            "pushover_push": {CONF_TRANSPORT: "dummy", CONF_INCLUSION: "default"},
            "mobile": {CONF_TRANSPORT: "dummy", CONF_INCLUSION: "explicit"},
        },
        transport_types=[DummyTransport],
    )
    await ctx.test_initialize()

    uut = Notification(ctx, "no buttons")
    await uut.initialize()
    assert list(uut.enabled_scenarios.keys()) == []
    assert list(uut.selected_deliveries) == ["pushover_push"]

    uut = Notification(ctx, "with actions", action_data={"actions": [{"action": "CLOSE_GARAGE", "title": "Close"}]})
    await uut.initialize()
    assert list(uut.enabled_scenarios.keys()) == ["needs_buttons"]
    assert list(uut.selected_deliveries) == ["mobile"]
    assert uut.condition_variables.notification_actions == [{"action": "CLOSE_GARAGE", "title": "Close"}]

    uut = Notification(ctx, "with action groups", action_data={"action_groups": ["garage"]})
    await uut.initialize()
    assert list(uut.enabled_scenarios.keys()) == ["needs_buttons"]
    assert list(uut.selected_deliveries) == ["mobile"]
    assert uut.condition_variables.as_dict()["notification_action_groups"] == ["garage"]


async def test_scenario_action_groups_not_in_condition_variables(hass: HomeAssistant) -> None:
    # a scenario's own action_groups are applied after conditions, and don't leak back into them
    ctx = TestingContext(
        homeassistant=hass,
        scenarios={"garage": {"action_groups": ["garage_doors"]}},
        mobile_actions={
            "lights": [{"action": "LIGHTS_OFF", "title": "Lights off"}],
            "garage_doors": [{"action": "CLOSE_GARAGE", "title": "Close"}],
        },
        deliveries={"pushover_push": {CONF_TRANSPORT: "dummy", CONF_INCLUSION: "default"}},
        transport_types=[DummyTransport],
    )
    await ctx.test_initialize()

    uut = Notification(
        ctx, "with action groups", action_data={"action_groups": ["lights"], ATTR_SCENARIOS_APPLY: ["garage"]}
    )
    await uut.initialize()
    assert uut.action_groups == ["lights", "garage_doors"]
    assert uut.condition_variables.notification_action_groups == ["lights"]
