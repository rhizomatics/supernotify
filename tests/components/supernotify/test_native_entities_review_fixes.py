"""Tests for the native scenario/recipient entities and counter sensors.

Covers the scenario and recipient switches (which own enabling and disabling), the now read-only
scenario and recipient binary_sensors and their one-off deprecation repair, restorable notification counters, config entry ownership of delivery and transport switches, and two
regressions found by the multi-agent review of this work: determine_occupancy() recomputed once
per scenario in a batch refresh instead of once for the batch, and a misleading CONNECTIVITY
device class on the recipient binary_sensor.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import MagicMock

from homeassistant.const import STATE_OFF, STATE_ON
from homeassistant.core import Context, State
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component

from custom_components.supernotify import DOMAIN
from custom_components.supernotify.engine import SupernotifyEngine
from custom_components.supernotify.repairs import RECIPIENT_BINARY_SENSOR_DEPRECATED_ISSUE_ID
from custom_components.supernotify.scenario import ScenarioRegistry
from tests.components.supernotify.ha_testing import mock_restore_cache_with_extra_data

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant


async def _setup_supernotify(hass: HomeAssistant, config: dict) -> SupernotifyEngine:
    """Same helper as test_config_yaml.py: bootstrap supernotify from a top-level
    `supernotify:` YAML config and return the live service."""
    if hass.states.get("binary_sensor.dnd_test") is None:
        # a scenario condition on a missing entity fails validation and the scenario is dropped
        hass.states.async_set("binary_sensor.dnd_test", "off")
    assert await async_setup_component(hass, DOMAIN, {DOMAIN: config})
    await hass.async_block_till_done()
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    return entry.runtime_data


def _stateful_scenario_config(condition_state: str) -> dict:
    """A scenario gated on a real entity - unlike the transient/manual scenarios used
    elsewhere in the test suite, this is the shape that actually exercises the boot/toggle
    mechanism the review found buggy (see module docstring)."""
    return {
        "delivery": {
            "testing": {"transport": "generic", "target": ["testy.testy"], "action": "notify.send_message"},
        },
        "scenarios": {
            "sera": {
                "alias": "Evening mode",
                "conditions": {"condition": "state", "entity_id": "binary_sensor.dnd_test", "state": condition_state},
                "delivery": {"testing": {}},
            },
        },
        "recipients": [],
        "scenario_control": {"refresh": True},
    }


def _preexisting_binary_sensors(hass: HomeAssistant, *unique_ids: str) -> None:
    """Register binary_sensors as an existing install already has them - enabled, from before
    they were deprecated - since a brand new install creates them disabled"""
    registry = er.async_get(hass)
    for unique_id in unique_ids:
        registry.async_get_or_create("binary_sensor", DOMAIN, unique_id, suggested_object_id=f"supernotify_{unique_id}")


# --- Scenario: binary_sensor reports conditions, switch controls enabled --------------------


async def test_scenario_binary_sensor_reflects_false_condition_and_scenario_stays_enabled(hass: HomeAssistant) -> None:
    hass.states.async_set("binary_sensor.dnd_test", "off")
    engine = await _setup_supernotify(hass, _stateful_scenario_config("on"))
    assert engine.context.scenario_registry.scenarios["sera"].enabled is True
    state = hass.states.get("binary_sensor.supernotify_scenario_sera")
    assert state is not None
    assert state.state == STATE_OFF


async def test_scenario_binary_sensor_reflects_true_condition_and_scenario_stays_enabled(hass: HomeAssistant) -> None:
    hass.states.async_set("binary_sensor.dnd_test", "on")
    engine = await _setup_supernotify(hass, _stateful_scenario_config("on"))
    assert engine.context.scenario_registry.scenarios["sera"].enabled is True
    state = hass.states.get("binary_sensor.supernotify_scenario_sera")
    assert state is not None
    assert state.state == STATE_ON


def _scenarios_with_and_without_state() -> dict:
    config = _stateful_scenario_config("on")
    config["scenarios"]["manual"] = {"delivery": {"testing": {}}}
    config["scenarios"]["quiet"] = {
        "expose_state": False,
        "conditions": config["scenarios"]["sera"]["conditions"],
        "delivery": {"testing": {}},
    }
    return config


async def test_scenario_binary_sensor_is_published_unless_opted_out(hass: HomeAssistant) -> None:
    await _setup_supernotify(hass, _scenarios_with_and_without_state())
    registry = er.async_get(hass)

    # opted out, so no entity
    assert registry.async_get("binary_sensor.supernotify_scenario_quiet") is None
    assert hass.states.get("binary_sensor.supernotify_scenario_quiet") is None
    # a scenario with no conditions gets a manual one, off until something sets it
    manual = hass.states.get("binary_sensor.supernotify_scenario_manual")
    assert manual is not None
    assert manual.state == STATE_OFF
    assert manual.name == "Supernotify Scenario Manual manual"
    assert hass.states.get("binary_sensor.supernotify_scenario_sera").state in (STATE_ON, STATE_OFF)  # type: ignore[union-attr]
    # while every scenario keeps its switch
    for name in ("manual", "quiet", "sera"):
        assert hass.states.get(f"switch.supernotify_scenario_{name}").state == STATE_ON  # type: ignore[union-attr]


async def test_stale_binary_sensor_for_an_opted_out_scenario_is_removed(hass: HomeAssistant) -> None:
    _preexisting_binary_sensors(hass, "scenario_manual", "scenario_quiet")
    hass.states.async_set("binary_sensor.supernotify_scenario_quiet", "unknown")
    await _setup_supernotify(hass, _scenarios_with_and_without_state())

    assert er.async_get(hass).async_get("binary_sensor.supernotify_scenario_quiet") is None
    assert hass.states.get("binary_sensor.supernotify_scenario_quiet") is None
    # one without conditions is kept, along with its history
    assert er.async_get(hass).async_get("binary_sensor.supernotify_scenario_manual") is not None
    assert hass.states.get("binary_sensor.supernotify_scenario_manual") is not None


async def test_manual_scenario_is_controlled_by_its_binary_sensor(hass: HomeAssistant) -> None:
    engine = await _setup_supernotify(hass, _scenarios_with_and_without_state())
    scenario = engine.context.scenario_registry.scenarios["manual"]
    assert scenario.evaluate(MagicMock()) is False
    assert "manual" not in await engine.enquire_active_scenarios()

    # an external script or automation writes the state, and the scenario applies
    hass.states.async_set("binary_sensor.supernotify_scenario_manual", STATE_ON)
    await hass.async_block_till_done()
    assert scenario.manual_active is True
    assert scenario.evaluate(MagicMock()) is True
    assert await scenario.trace(MagicMock()) is True
    assert "manual" in await engine.enquire_active_scenarios()
    state = hass.states.get("binary_sensor.supernotify_scenario_manual")
    assert state.state == STATE_ON  # type: ignore[union-attr]
    # the entity's own attributes put back over the plain state write
    assert state.attributes["name"] == "manual"  # type: ignore[union-attr]

    hass.states.async_set("binary_sensor.supernotify_scenario_manual", STATE_OFF)
    await hass.async_block_till_done()
    assert scenario.manual_active is False
    assert scenario.evaluate(MagicMock()) is False


async def test_manual_scenario_attribute_rewrite_keeps_the_writers_context(hass: HomeAssistant) -> None:
    await _setup_supernotify(hass, _scenarios_with_and_without_state())
    writer = Context(user_id="abc123")

    hass.states.async_set("binary_sensor.supernotify_scenario_manual", STATE_ON, context=writer)
    await hass.async_block_till_done()

    state = hass.states.get("binary_sensor.supernotify_scenario_manual")
    assert state.attributes["name"] == "manual"  # type: ignore[union-attr]
    assert state.context.id == writer.id  # type: ignore[union-attr]


async def test_manual_scenario_ignores_unusable_states_and_disabled_scenarios(hass: HomeAssistant) -> None:
    engine = await _setup_supernotify(hass, _scenarios_with_and_without_state())
    scenario = engine.context.scenario_registry.scenarios["manual"]
    hass.states.async_set("binary_sensor.supernotify_scenario_manual", STATE_ON)
    await hass.async_block_till_done()

    hass.states.async_set("binary_sensor.supernotify_scenario_manual", "unavailable")
    hass.states.async_remove("binary_sensor.supernotify_scenario_manual")
    await hass.async_block_till_done()
    assert scenario.manual_active is True

    # disabling the scenario stops it applying without losing the manual state
    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": "switch.supernotify_scenario_manual"}, blocking=True
    )
    await hass.async_block_till_done()
    assert scenario.manual_active is True
    assert scenario.evaluate(MagicMock()) is False
    assert await scenario.trace(MagicMock()) is False
    assert hass.states.get("binary_sensor.supernotify_scenario_manual").state == STATE_ON  # type: ignore[union-attr]


async def test_manual_scenario_state_is_restored(hass: HomeAssistant) -> None:
    mock_restore_cache_with_extra_data(hass, [(State("binary_sensor.supernotify_scenario_manual", STATE_ON), {})])
    engine = await _setup_supernotify(hass, _scenarios_with_and_without_state())

    assert engine.context.scenario_registry.scenarios["manual"].manual_active is True
    assert hass.states.get("binary_sensor.supernotify_scenario_manual").state == STATE_ON  # type: ignore[union-attr]


async def test_scenario_survives_config_entry_reload(hass: HomeAssistant) -> None:
    hass.states.async_set("binary_sensor.dnd_test", "off")
    await _setup_supernotify(hass, _stateful_scenario_config("on"))
    entry = hass.config_entries.async_entries(DOMAIN)[0]

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    entry = hass.config_entries.async_entries(DOMAIN)[0]
    assert entry.runtime_data.context.scenario_registry.scenarios["sera"].enabled is True
    assert hass.states.get("switch.supernotify_scenario_sera").state == STATE_ON  # type: ignore[union-attr]


async def test_scenario_switch_enables_and_disables_scenario(hass: HomeAssistant) -> None:
    hass.states.async_set("binary_sensor.dnd_test", "on")
    engine = await _setup_supernotify(hass, _stateful_scenario_config("on"))
    scenario = engine.context.scenario_registry.scenarios["sera"]
    switch = hass.states.get("switch.supernotify_scenario_sera")
    assert switch is not None
    assert switch.state == STATE_ON

    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": "switch.supernotify_scenario_sera"}, blocking=True
    )
    await hass.async_block_till_done()
    assert scenario.enabled is False
    assert hass.states.get("switch.supernotify_scenario_sera").state == STATE_OFF  # type: ignore[union-attr]
    # a disabled scenario's conditions can't apply, and the binary_sensor follows straight away
    assert hass.states.get("binary_sensor.supernotify_scenario_sera").state == STATE_OFF  # type: ignore[union-attr]

    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": "switch.supernotify_scenario_sera"}, blocking=True
    )
    await hass.async_block_till_done()
    assert scenario.enabled is True
    assert hass.states.get("switch.supernotify_scenario_sera").state == STATE_ON  # type: ignore[union-attr]
    assert hass.states.get("binary_sensor.supernotify_scenario_sera").state == STATE_ON  # type: ignore[union-attr]


async def test_scenario_switch_exposes_scenario_attributes(hass: HomeAssistant) -> None:
    await _setup_supernotify(hass, _stateful_scenario_config("on"))
    switch = hass.states.get("switch.supernotify_scenario_sera")
    assert switch is not None
    assert switch.attributes["enabled"] is True
    assert switch.attributes["name"] == "sera"
    assert (
        switch.attributes["delivery"]
        == hass.states.get("binary_sensor.supernotify_scenario_sera").attributes["delivery"]
    )  # type: ignore[union-attr]

    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": "switch.supernotify_scenario_sera"}, blocking=True
    )
    assert hass.states.get("switch.supernotify_scenario_sera").attributes["enabled"] is False  # type: ignore[union-attr]


async def test_writing_scenario_binary_sensor_state_no_longer_controls_scenario(hass: HomeAssistant) -> None:
    hass.states.async_set("binary_sensor.dnd_test", "on")
    engine = await _setup_supernotify(hass, _stateful_scenario_config("on"))
    scenario = engine.context.scenario_registry.scenarios["sera"]

    hass.states.async_set("binary_sensor.supernotify_scenario_sera", STATE_OFF)
    await hass.async_block_till_done()

    assert scenario.enabled is True
    assert hass.states.get("switch.supernotify_scenario_sera").state == STATE_ON  # type: ignore[union-attr]


async def test_scenario_entities_have_config_entry_device_and_names(hass: HomeAssistant) -> None:
    await _setup_supernotify(hass, _stateful_scenario_config("on"))
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    registry = er.async_get(hass)

    for entity_id in ("switch.supernotify_scenario_sera", "binary_sensor.supernotify_scenario_sera"):
        reg_entry = registry.async_get(entity_id)
        assert reg_entry is not None
        assert reg_entry.config_entry_id == entry.entry_id
        assert reg_entry.device_id is not None
        assert reg_entry.unique_id == "scenario_sera"

    binary = hass.states.get("binary_sensor.supernotify_scenario_sera")
    assert binary is not None
    assert binary.name == "Supernotify Scenario Condition Evening mode"
    assert hass.states.get("switch.supernotify_scenario_sera").name == "Supernotify Scenario Evening mode"  # type: ignore[union-attr]


async def test_scenario_binary_sensor_is_published_on_a_new_install(hass: HomeAssistant) -> None:
    await _setup_supernotify(hass, _stateful_scenario_config("on"))
    entry = hass.config_entries.async_entries(DOMAIN)[0]

    reg_entry = er.async_get(hass).async_get("binary_sensor.supernotify_scenario_sera")
    assert reg_entry is not None
    assert reg_entry.disabled_by is None
    assert reg_entry.config_entry_id == entry.entry_id
    assert hass.states.get("binary_sensor.supernotify_scenario_sera") is not None


async def test_scenario_binary_sensor_never_raises_the_deprecation_repair(hass: HomeAssistant) -> None:
    _preexisting_binary_sensors(hass, "scenario_sera")
    await _setup_supernotify(hass, _stateful_scenario_config("on"))
    assert hass.states.get("binary_sensor.supernotify_scenario_sera") is not None
    assert ir.async_get(hass).async_get_issue(DOMAIN, RECIPIENT_BINARY_SENSOR_DEPRECATED_ISSUE_ID) is None


# --- Recipient: binary_sensor reports enabled, switch controls it ------------------------------


def _recipient_config() -> dict:
    config = _stateful_scenario_config("on")
    config["scenarios"] = {}
    config["recipients"] = [{"person": "person.joe", "alias": "Joe Bloggs"}]
    return config


async def test_recipient_switch_enables_and_disables_recipient(hass: HomeAssistant) -> None:
    _preexisting_binary_sensors(hass, "recipient_joe")
    hass.states.async_set("person.joe", "home")
    engine = await _setup_supernotify(hass, _recipient_config())
    recipient = engine.context.people_registry.people["person.joe"]
    assert recipient.enabled is True
    assert hass.states.get("switch.supernotify_recipient_joe").state == STATE_ON  # type: ignore[union-attr]
    assert hass.states.get("binary_sensor.supernotify_recipient_joe").state == STATE_ON  # type: ignore[union-attr]

    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": "switch.supernotify_recipient_joe"}, blocking=True
    )
    await hass.async_block_till_done()
    assert recipient.enabled is False
    assert hass.states.get("switch.supernotify_recipient_joe").state == STATE_OFF  # type: ignore[union-attr]
    # the deprecated binary_sensor mirrors enabled
    assert hass.states.get("binary_sensor.supernotify_recipient_joe").state == STATE_OFF  # type: ignore[union-attr]

    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": "switch.supernotify_recipient_joe"}, blocking=True
    )
    await hass.async_block_till_done()
    assert recipient.enabled is True
    assert hass.states.get("binary_sensor.supernotify_recipient_joe").state == STATE_ON  # type: ignore[union-attr]


async def test_recipient_switch_exposes_recipient_attributes(hass: HomeAssistant) -> None:
    hass.states.async_set("person.joe", "home")
    await _setup_supernotify(hass, _recipient_config())
    switch = hass.states.get("switch.supernotify_recipient_joe")
    assert switch is not None
    assert switch.attributes["entity_id"] == "person.joe"
    assert switch.attributes["enabled"] is True
    assert switch.attributes["mobile_discovery"] is True

    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": "switch.supernotify_recipient_joe"}, blocking=True
    )
    assert hass.states.get("switch.supernotify_recipient_joe").attributes["enabled"] is False  # type: ignore[union-attr]


async def test_writing_recipient_binary_sensor_state_no_longer_controls_recipient(hass: HomeAssistant) -> None:
    hass.states.async_set("person.joe", "home")
    engine = await _setup_supernotify(hass, _recipient_config())
    recipient = engine.context.people_registry.people["person.joe"]

    hass.states.async_set("binary_sensor.supernotify_recipient_joe", STATE_OFF)
    await hass.async_block_till_done()

    assert recipient.enabled is True
    assert hass.states.get("switch.supernotify_recipient_joe").state == STATE_ON  # type: ignore[union-attr]


async def test_recipient_entities_have_config_entry_device_and_names(hass: HomeAssistant) -> None:
    _preexisting_binary_sensors(hass, "recipient_joe")
    hass.states.async_set("person.joe", "home")
    await _setup_supernotify(hass, _recipient_config())
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    registry = er.async_get(hass)

    for entity_id in ("switch.supernotify_recipient_joe", "binary_sensor.supernotify_recipient_joe"):
        reg_entry = registry.async_get(entity_id)
        assert reg_entry is not None
        assert reg_entry.config_entry_id == entry.entry_id
        assert reg_entry.unique_id == "recipient_joe"
    # the switch is in the recipient's subentry with no device, the deprecated binary_sensor
    # stays on the Supernotify device
    assert registry.async_get("switch.supernotify_recipient_joe").device_id is None  # type: ignore[union-attr]
    assert registry.async_get("binary_sensor.supernotify_recipient_joe").device_id is not None  # type: ignore[union-attr]

    assert hass.states.get("switch.supernotify_recipient_joe").name == "Recipient Joe Bloggs Enabled"  # type: ignore[union-attr]
    assert hass.states.get("binary_sensor.supernotify_recipient_joe").name == "Supernotify Recipient Joe Bloggs"  # type: ignore[union-attr]


async def test_recipient_binary_sensor_is_not_published_on_a_new_install(hass: HomeAssistant) -> None:
    hass.states.async_set("person.joe", "home")
    await _setup_supernotify(hass, _recipient_config())

    assert er.async_get(hass).async_get("binary_sensor.supernotify_recipient_joe") is None
    assert hass.states.get("binary_sensor.supernotify_recipient_joe") is None
    # the switch that replaces it is unaffected
    assert hass.states.get("switch.supernotify_recipient_joe").state == STATE_ON  # type: ignore[union-attr]
    assert ir.async_get(hass).async_get_issue(DOMAIN, RECIPIENT_BINARY_SENSOR_DEPRECATED_ISSUE_ID) is None


async def test_recipient_binary_sensor_deprecation_repair_is_raised_once(hass: HomeAssistant) -> None:
    _preexisting_binary_sensors(hass, "recipient_joe")
    hass.states.async_set("person.joe", "home")
    await _setup_supernotify(hass, _recipient_config())
    issues = ir.async_get(hass)
    issue = issues.async_get_issue(DOMAIN, RECIPIENT_BINARY_SENSOR_DEPRECATED_ISSUE_ID)
    assert issue is not None
    assert issue.is_fixable is False
    assert issue.is_persistent is True

    # once dismissed, it must not come back when the entry is set up again
    ir.async_ignore_issue(hass, DOMAIN, RECIPIENT_BINARY_SENSOR_DEPRECATED_ISSUE_ID, True)
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    issue = issues.async_get_issue(DOMAIN, RECIPIENT_BINARY_SENSOR_DEPRECATED_ISSUE_ID)
    assert issue is not None
    assert issue.dismissed_version is not None


async def test_existing_install_keeps_its_recipient_binary_sensor_enabled(hass: HomeAssistant) -> None:
    _preexisting_binary_sensors(hass, "recipient_joe")
    hass.states.async_set("person.joe", "home")
    await _setup_supernotify(hass, _recipient_config())
    reg_entry = er.async_get(hass).async_get("binary_sensor.supernotify_recipient_joe")
    assert reg_entry is not None
    assert reg_entry.disabled_by is None
    assert hass.states.get("binary_sensor.supernotify_recipient_joe") is not None


async def test_recipient_binary_sensor_is_not_added_for_a_recipient_new_to_an_existing_install(
    hass: HomeAssistant,
) -> None:
    _preexisting_binary_sensors(hass, "recipient_joe")
    hass.states.async_set("person.joe", "home")
    hass.states.async_set("person.bob", "home")
    config = _recipient_config()
    config["recipients"].append({"person": "person.bob"})
    await _setup_supernotify(hass, config)

    assert hass.states.get("binary_sensor.supernotify_recipient_joe") is not None
    assert er.async_get(hass).async_get("binary_sensor.supernotify_recipient_bob") is None
    assert hass.states.get("switch.supernotify_recipient_bob") is not None


async def test_no_repair_if_the_user_disabled_the_recipient_binary_sensor(hass: HomeAssistant) -> None:
    _preexisting_binary_sensors(hass, "recipient_joe")
    er.async_get(hass).async_update_entity(
        "binary_sensor.supernotify_recipient_joe", disabled_by=er.RegistryEntryDisabler.USER
    )
    hass.states.async_set("person.joe", "home")
    await _setup_supernotify(hass, _recipient_config())
    assert ir.async_get(hass).async_get_issue(DOMAIN, RECIPIENT_BINARY_SENSOR_DEPRECATED_ISSUE_ID) is None


# --- Counters --------------------------------------------------------------------------------


async def test_counters_are_the_only_home_of_the_counts(hass: HomeAssistant) -> None:
    engine = await _setup_supernotify(hass, _stateful_scenario_config("on"))
    assert hass.states.get("sensor.supernotify_notifications").state == "0"  # type: ignore[union-attr]
    assert hass.states.get("sensor.supernotify_failures").state == "0"  # type: ignore[union-attr]

    engine.notifications_sensor.increment()
    engine.failures_sensor.increment()
    engine.failures_sensor.increment()
    await hass.async_block_till_done()

    assert engine.sent == 1
    assert engine.failures == 2
    assert hass.states.get("sensor.supernotify_notifications").state == "1"  # type: ignore[union-attr]
    assert hass.states.get("sensor.supernotify_failures").state == "2"  # type: ignore[union-attr]


async def test_counters_restore_their_last_value(hass: HomeAssistant) -> None:
    mock_restore_cache_with_extra_data(
        hass,
        [
            (State("sensor.supernotify_notifications", "7"), {"native_value": 7, "native_unit_of_measurement": None}),
            (State("sensor.supernotify_failures", "3"), {"native_value": 3, "native_unit_of_measurement": None}),
        ],
    )
    engine = await _setup_supernotify(hass, _stateful_scenario_config("on"))

    assert engine.sent == 7
    assert engine.failures == 3
    assert hass.states.get("sensor.supernotify_notifications").state == "7"  # type: ignore[union-attr]

    engine.notifications_sensor.increment()
    assert engine.sent == 8


async def test_counter_sensors_are_on_the_supernotify_device(hass: HomeAssistant) -> None:
    await _setup_supernotify(hass, _stateful_scenario_config("on"))
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    reg_entry = er.async_get(hass).async_get("sensor.supernotify_notifications")
    assert reg_entry is not None
    assert reg_entry.config_entry_id == entry.entry_id
    assert reg_entry.device_id is not None


# --- Delivery and transport entities -----------------------------------------------------------


async def test_delivery_entities_belong_to_the_config_entry(hass: HomeAssistant) -> None:
    await _setup_supernotify(hass, _stateful_scenario_config("on"))
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    for entity_id in ("switch.supernotify_delivery_testing", "switch.supernotify_transport_generic"):
        reg_entry = er.async_get(hass).async_get(entity_id)
        assert reg_entry is not None
        assert reg_entry.config_entry_id == entry.entry_id
    # the transport's switch and its delivery's are both on the transport's service device, in its subentry
    transport = next(s for s in entry.subentries.values() if s.unique_id == "generic")
    for entity_id in ("switch.supernotify_delivery_testing", "switch.supernotify_transport_generic"):
        reg_entry = er.async_get(hass).async_get(entity_id)
        assert reg_entry is not None
        assert reg_entry.config_subentry_id == transport.subentry_id
        device = dr.async_get(hass).async_get(reg_entry.device_id)  # type: ignore[arg-type]
        assert device is not None
        assert device.name == "Generic"
        assert device.entry_type == dr.DeviceEntryType.SERVICE


# --- Medium bug: occupancy recomputed once per scenario in a batch refresh -----------------


def test_batch_refresh_computes_occupancy_once_for_the_whole_batch() -> None:
    """determine_occupancy() must be called once for the whole refresh, not once per scenario
    in it - the regression the review flagged as a design smell that scales badly."""
    registry = MagicMock()
    registry.scenario_control = {}
    registry._people_registry.determine_occupancy.return_value = {}
    registry._batch_cvars = None
    registry._scenario_by_entity = {}
    scenarios = {}
    entities = {}
    for name in ("dnd", "night", "away"):
        scenario = MagicMock()
        scenario.name = name
        scenarios[name] = scenario
        entities[name] = MagicMock()
    registry.scenarios = scenarios
    registry._entities = entities

    ScenarioRegistry.async_refresh_scenario_states(registry)

    registry._people_registry.determine_occupancy.assert_called_once()
    for entity in entities.values():
        entity.async_write_ha_state.assert_called_once()


def test_batch_cvars_reset_to_none_after_refresh() -> None:
    """_batch_cvars must not leak past the refresh - a later on-demand scenario_is_on() call
    (e.g. a single entity being read outside of a batch) must compute its own occupancy."""
    registry = MagicMock()
    registry.scenario_control = {}
    registry._people_registry.determine_occupancy.return_value = {}
    registry._batch_cvars = None
    registry._scenario_by_entity = {}
    registry.scenarios = {}
    registry._entities = {}

    ScenarioRegistry.async_refresh_scenario_states(registry)

    assert registry._batch_cvars is None


def test_scenario_is_on_uses_the_shared_batch_cvars_when_set() -> None:
    """scenario_is_on() must thread self._batch_cvars through to _scenario_state instead of
    letting it compute its own occupancy - the whole point of the batch snapshot.

    Uses a real (if bare) ScenarioRegistry instance rather than a MagicMock `self`: scenario_is_on
    calls self._scenario_state() internally, and on a MagicMock that inner call would hit an
    auto-generated mock method instead of the real one under test."""
    registry = ScenarioRegistry.__new__(ScenarioRegistry)
    registry._scenario_cond_entities = {"s": {"input_boolean.dnd"}}
    registry.scenario_control = {"refresh": True}
    sentinel_cvars = MagicMock()
    registry._batch_cvars = sentinel_cvars
    scenario = MagicMock()
    scenario.name = "s"
    scenario.conditions_config = [{"condition": "state"}]
    scenario.evaluate.return_value = True
    scenario.expose_state = True
    scenario.is_manual = False

    registry.scenario_is_on(scenario)

    scenario.evaluate.assert_called_once_with(sentinel_cvars)


# --- Minor: recipient binary_sensor device_class ---------------------------------------------


def test_recipient_binary_sensor_has_no_misleading_device_class() -> None:
    """CONNECTIVITY (a previous version of this class) means online/offline device
    reachability, not "enabled for delivery" - a disabled recipient must not show up as
    "Disconnected" in the dashboard.

    Checks the class's own __dict__ rather than getattr(): BinarySensorEntity (the base
    class) declares _attr_device_class as a property, so a plain getattr() would find that
    inherited property object instead of telling "not set here" from "set to None"."""
    from custom_components.supernotify.binary_sensor import SupernotifyRecipientBinarySensor

    assert "_attr_device_class" not in SupernotifyRecipientBinarySensor.__dict__


async def test_housekeeping_option_removes_deprecated_entities(hass: HomeAssistant) -> None:
    """Only offered while an install still has deprecated binary_sensors, and switched off,
    removes them, with their repairs, for good"""
    _preexisting_binary_sensors(hass, "recipient_joe", "delivery_testing")
    hass.states.async_set("person.joe", "home")
    await _setup_supernotify(hass, _recipient_config())
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    registry = er.async_get(hass)
    assert registry.async_get("binary_sensor.supernotify_recipient_joe") is not None
    issues = ir.async_get(hass)
    assert issues.async_get_issue(DOMAIN, "recipient_binary_sensor_deprecated") is not None

    flow = await hass.config_entries.options.async_init(entry.entry_id)
    form = await hass.config_entries.options.async_configure(flow["flow_id"], {"next_step_id": "housekeeping"})
    assert "deprecated_entities" in form["data_schema"].schema
    result = await hass.config_entries.options.async_configure(
        form["flow_id"], {"housekeeping_time": "00:00:01", "media_storage_days": 7, "deprecated_entities": False}
    )
    assert result["type"] == FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()

    for entity_id in ("binary_sensor.supernotify_recipient_joe", "binary_sensor.supernotify_delivery_testing"):
        assert registry.async_get(entity_id) is None
        assert hass.states.get(entity_id) is None
    assert issues.async_get_issue(DOMAIN, "recipient_binary_sensor_deprecated") is None
    assert issues.async_get_issue(DOMAIN, "delivery_transport_binary_sensor_deprecated") is None

    # with none left, it's no longer offered
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    form = await hass.config_entries.options.async_configure(flow["flow_id"], {"next_step_id": "housekeeping"})
    assert "deprecated_entities" not in form["data_schema"].schema
