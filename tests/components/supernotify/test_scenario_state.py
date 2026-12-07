"""Tests for scenario state exposure (fix: scenarios were stuck at STATE_UNKNOWN).

Covers the classification logic of `ScenarioRegistry._scenario_state`:
  * a scenario with no conditions at all (manual / apply_scenarios only) -> UNKNOWN
  * a scenario whose conditions reference no HA entity (e.g. a pure now()/date
    template, or one keyed off notification_priority) -> evaluated for real,
    same as any other scenario - see _scenario_state()'s own docstring for why a
    priority/message/title-only condition still isn't meaningfully dynamic here
  * a scenario whose conditions reference entities (stateful / hybrid)
    -> ON/OFF from a neutral evaluation

File path in the package: tests/components/supernotify/test_scenario_state.py
The method is called unbound with a mock `self` so the test needs no running HA;
the refresh wiring (timer + state-change tracking) is an integration concern.

This logic used to live on `SuperNotificationService` in notify.py; it has since moved
to `ScenarioRegistry` in scenario.py.
"""

from __future__ import annotations

import datetime as dt
from typing import TYPE_CHECKING
from unittest.mock import MagicMock, Mock

from homeassistant.const import CONF_ALIAS, CONF_CONDITIONS, STATE_OFF, STATE_ON, STATE_UNKNOWN
from homeassistant.util import dt as dt_util

from custom_components.supernotify.const import SCENARIO_STATE_REFRESH_DEFAULT
from custom_components.supernotify.hass_api import HomeAssistantAPI
from custom_components.supernotify.people import PeopleRegistry
from custom_components.supernotify.scenario import ScenarioRegistry
from custom_components.supernotify.schema import SCENARIO_SCHEMA
from tests.components.supernotify.ha_testing import async_fire_time_changed

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant


def _evaluate_state(conditions_config, cond_entities, evaluate_result: bool) -> str:
    """Call ScenarioRegistry._scenario_state with a mock self/scenario."""
    me = MagicMock()
    me._scenario_cond_entities = {"s": set(cond_entities)}
    me._people_registry.determine_occupancy.return_value = {}

    scenario = MagicMock()
    scenario.name = "s"
    scenario.conditions_config = conditions_config
    scenario.evaluate.return_value = evaluate_result

    return ScenarioRegistry._scenario_state(me, scenario)


def test_manual_scenario_without_conditions_is_unknown() -> None:
    """A scenario with no conditions (e.g. emergency, applied explicitly) has no
    evaluable state -> UNKNOWN."""
    assert _evaluate_state(None, set(), True) == STATE_UNKNOWN
    assert _evaluate_state([], set(), True) == STATE_UNKNOWN


def test_entityless_conditions_are_evaluated_for_real() -> None:
    """A scenario whose conditions reference no HA entity - e.g. a pure now()/date
    template like `{{ (10, 31) == (now().month, now().day) }}` - still gets a real
    ON/OFF from evaluate(), not a permanent UNKNOWN: async_extract_entities() finding
    nothing doesn't mean the condition has nothing to evaluate, and the periodic sweep
    exists specifically to keep exactly this kind of scenario current."""
    assert _evaluate_state([{"condition": "template"}], set(), True) == STATE_ON
    assert _evaluate_state([{"condition": "template"}], set(), False) == STATE_OFF


def test_stateful_scenario_reflects_evaluation() -> None:
    """A scenario with entity-backed conditions exposes ON/OFF from the neutral
    evaluation (current occupancy, medium priority)."""
    ents = {"input_boolean.notifier_dnd"}
    assert _evaluate_state([{"condition": "state"}], ents, True) == STATE_ON
    assert _evaluate_state([{"condition": "state"}], ents, False) == STATE_OFF


def test_stateful_uses_neutral_condition_variables() -> None:
    """When no cvars are passed, the state is computed from a freshly built
    neutral ConditionVariables (occupancy queried, medium priority)."""
    me = MagicMock()
    me._scenario_cond_entities = {"s": {"alarm_control_panel.home_alarm"}}
    me._people_registry.determine_occupancy.return_value = {}

    scenario = MagicMock()
    scenario.name = "s"
    scenario.conditions_config = [{"condition": "state"}]
    scenario.evaluate.return_value = True

    assert ScenarioRegistry._scenario_state(me, scenario) == STATE_ON
    # occupancy was queried to build the neutral evaluation context
    me._people_registry.determine_occupancy.assert_called_once()
    scenario.evaluate.assert_called_once()


def _registry_with_scenarios(
    names_to_entities: dict[str, set[str]], expose: dict[str, bool] | None = None
) -> MagicMock:
    """A mock ScenarioRegistry wired with scenarios, the entity index, and a registered
    binary_sensor entity mock per scenario (as binary_sensor.py's async_setup_entry would)."""
    expose = expose or {}
    me = MagicMock()
    me._scenario_cond_entities = dict(names_to_entities)
    me.scenario_control = {}
    scenarios = {}
    for name in names_to_entities:
        scenario = MagicMock()
        scenario.name = name
        scenario.conditions_config = [{"condition": "state"}]
        scenario.evaluate.return_value = True
        scenario.expose_state = expose.get(name, True)
        scenario.attributes.return_value = {}
        scenarios[name] = scenario
    me.scenarios = scenarios
    me._entities = {name: MagicMock() for name in names_to_entities}
    me._people_registry.determine_occupancy.return_value = {}
    me._scenario_by_entity = ScenarioRegistry._index_scenarios_by_entity(me)
    return me


def test_entity_index_maps_entities_to_dependent_scenarios() -> None:
    me = _registry_with_scenarios({
        "dnd": {"input_boolean.dnd"},
        "night": {"input_boolean.dnd", "sun.sun"},
        "away": {"person.lorenzo"},
    })
    assert me._scenario_by_entity["input_boolean.dnd"] == {"dnd", "night"}
    assert me._scenario_by_entity["sun.sun"] == {"night"}
    assert me._scenario_by_entity["person.lorenzo"] == {"away"}


def test_entity_index_skips_scenarios_opted_out() -> None:
    """A scenario with expose_state: false is never woken by an entity change."""
    me = _registry_with_scenarios(
        {"dnd": {"input_boolean.dnd"}, "heavy": {"input_boolean.dnd"}}, expose={"heavy": False}
    )
    assert me._scenario_by_entity["input_boolean.dnd"] == {"dnd"}


def _refreshed(me: MagicMock) -> set[str]:
    """Names of scenarios whose binary_sensor entity was told to refresh."""
    return {name for name, entity in me._entities.items() if entity.async_write_ha_state.called}


def test_state_change_refreshes_only_dependent_scenarios() -> None:
    """The point of the entity index: one sensor changing must not re-evaluate every scenario,
    which is what makes the cost proportional to the change rather than to the config size."""
    me = _registry_with_scenarios({
        "dnd": {"input_boolean.dnd"},
        "night": {"input_boolean.dnd", "sun.sun"},
        "away": {"person.lorenzo"},
    })
    me.scenario_state_enabled = True
    event = MagicMock()
    event.data = {"entity_id": "person.lorenzo"}
    ScenarioRegistry.async_refresh_scenario_states(me, event)
    assert _refreshed(me) == {"away"}


def test_state_change_for_unrelated_entity_does_nothing() -> None:
    me = _registry_with_scenarios({"dnd": {"input_boolean.dnd"}})
    me.scenario_state_enabled = True
    event = MagicMock()
    event.data = {"entity_id": "light.kitchen"}
    ScenarioRegistry.async_refresh_scenario_states(me, event)
    assert _refreshed(me) == set()


def test_periodic_sweep_refreshes_everything() -> None:
    """The timer has no entity, so it evaluates the whole registry - the safety net for time
    windows and templates whose dependencies could not be extracted."""
    me = _registry_with_scenarios({"dnd": {"input_boolean.dnd"}, "away": {"person.lorenzo"}})
    me.scenario_state_enabled = True
    ScenarioRegistry.async_refresh_scenario_states(me)
    assert _refreshed(me) == {"dnd", "away"}


def test_refresh_is_a_no_op_when_disabled() -> None:
    me = _registry_with_scenarios({"dnd": {"input_boolean.dnd"}})
    me.scenario_state_enabled = False
    ScenarioRegistry.async_refresh_scenario_states(me)
    assert _refreshed(me) == set()


async def test_entityless_template_scenario_evaluates_end_to_end(hass: HomeAssistant) -> None:
    """Regression test for a real report: a scenario conditioned on a bare template that
    references no HA entity (e.g. a date/now() check like the user's `halloween`/`birthdays`
    scenarios) must expose a genuine ON/OFF, not get stuck showing 'unavailable' in the UI
    forever because _scenario_state() treated 'no extracted entity' as 'never evaluate'.

    Uses the real Scenario/ScenarioRegistry/condition machinery (not a mocked evaluate()) for
    end-to-end confidence, with a wall-clock-independent template so the test itself is stable.
    """
    hass_api = HomeAssistantAPI(hass)
    people_registry = PeopleRegistry([], hass_api)
    delivery_registry = Mock()
    delivery_registry.deliveries = {}

    registry = ScenarioRegistry(
        {
            "always_on": SCENARIO_SCHEMA({CONF_ALIAS: "always on", CONF_CONDITIONS: "{{ 1 == 1 }}"}),
            "always_off": SCENARIO_SCHEMA({CONF_ALIAS: "always off", CONF_CONDITIONS: "{{ 1 == 2 }}"}),
        },
        {"refresh": True},
        people_registry,
    )
    await registry.initialize(delivery_registry, {}, hass_api)

    assert registry._scenario_state(registry.scenarios["always_on"]) == STATE_ON
    assert registry._scenario_state(registry.scenarios["always_off"]) == STATE_OFF


def test_scenario_opted_out_of_state_stays_unknown() -> None:
    me = MagicMock()
    me._scenario_cond_entities = {"s": {"input_boolean.dnd"}}
    scenario = MagicMock()
    scenario.name = "s"
    scenario.conditions_config = [{"condition": "state"}]
    scenario.evaluate.return_value = True
    scenario.expose_state = False
    assert ScenarioRegistry._scenario_state(me, scenario) == STATE_UNKNOWN


async def test_condition_entity_change_is_the_cause_of_scenario_state_change(hass: HomeAssistant) -> None:
    """A scenario turning on or off is attributed, in the logbook and history, to whatever
    changed the entity its conditions depend on."""
    from homeassistant.core import Context

    from .test_switch import _config, _setup

    await _setup(hass, _config())
    cause = Context()

    hass.states.async_set("binary_sensor.dnd_test", "off", context=cause)
    await hass.async_block_till_done()

    state = hass.states.get("binary_sensor.supernotify_scenario_sera")
    assert state is not None
    assert state.state == STATE_OFF
    assert state.context.id == cause.id


async def test_scenario_state_is_unknown_unless_refresh_switched_on(hass: HomeAssistant) -> None:
    """With nothing to keep it current, a scenario's state would stay as evaluated at startup,
    so it is unknown rather than a value that looks live and isn't (#240)."""
    from .test_switch import _config, _setup

    config = _config()
    del config["scenario_control"]
    engine = await _setup(hass, config)
    assert not engine.context.scenario_registry.scenario_state_enabled

    state = hass.states.get("binary_sensor.supernotify_scenario_sera")
    assert state is not None
    assert state.state == STATE_UNKNOWN

    hass.states.async_set("binary_sensor.dnd_test", "off")
    async_fire_time_changed(hass, dt_util.utcnow() + dt.timedelta(seconds=SCENARIO_STATE_REFRESH_DEFAULT + 1))
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.supernotify_scenario_sera").state == STATE_UNKNOWN


async def test_scenario_state_is_swept_and_follows_condition_entities(hass: HomeAssistant) -> None:
    """Once switched on, every scenario binary_sensor is re-published each refresh interval, and
    straight away when an entity its conditions depend on changes (#240)."""
    from .test_switch import _config, _setup

    await _setup(hass, _config())
    state = hass.states.get("binary_sensor.supernotify_scenario_sera")
    assert state is not None
    assert state.state == STATE_ON
    # the state object is updated in place when only reported again, so take the time now
    reported_at_startup = state.last_reported

    async_fire_time_changed(hass, dt_util.utcnow() + dt.timedelta(seconds=SCENARIO_STATE_REFRESH_DEFAULT + 1))
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.supernotify_scenario_sera").last_reported > reported_at_startup

    hass.states.async_set("binary_sensor.dnd_test", "off")
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.supernotify_scenario_sera").state == STATE_OFF
