from __future__ import annotations

import logging
import re
from collections.abc import Generator
from typing import TYPE_CHECKING, Any

from homeassistant.const import CONF_ENABLED, STATE_OFF, STATE_ON, STATE_UNKNOWN
from homeassistant.core import (
    Context,
    HomeAssistant,
    callback,
)
from homeassistant.helpers import condition
from homeassistant.helpers import issue_registry as ir

from custom_components.supernotify.people import PeopleRegistry

from .const import (
    ATTR_MEDIA,
    CONF_EXPOSE_STATE,
    CONF_NOTIFY_ENTITY,
    CONF_REFRESH,
    CONF_REFRESH_INTERVAL,
    PRIORITY_MEDIUM,
    SCENARIO_STATE_REFRESH_DEFAULT,
)
from .model import DeliveryCustomization

if TYPE_CHECKING:
    from homeassistant.helpers.typing import ConfigType

    from .binary_sensor import SupernotifyScenarioBinarySensor
    from .delivery import Delivery, DeliveryRegistry
    from .hass_api import HomeAssistantAPI
    from .schema import ConditionsFunc

from contextlib import contextmanager

# type: ignore[attr-defined,unused-ignore]
from homeassistant.components.trace import async_store_trace
from homeassistant.components.trace.models import ActionTrace
from homeassistant.const import ATTR_FRIENDLY_NAME, ATTR_NAME, CONF_ALIAS, CONF_CONDITIONS

from .compat import vol
from .const import ATTR_ENABLED, CONF_ACTION_GROUP_NAMES, CONF_DELIVERY, CONF_MEDIA
from .model import ConditionVariables

_LOGGER = logging.getLogger(__name__)


class ScenarioRegistry:
    def __init__(
        self, scenario_configs: ConfigType, scenario_control: ConfigType | None, people_registry: PeopleRegistry
    ) -> None:
        self._config: ConfigType = scenario_configs or {}
        self.scenarios: dict[str, Scenario] = {}
        self.scenario_control = scenario_control or {}
        self._people_registry: PeopleRegistry = people_registry
        # Populated by binary_sensor.py's async_setup_entry once the platform is loaded (after
        # initialize() below) - see register_entity/unregister_entity. Empty (and harmless to
        # look up against) before then, e.g. in tests that build ScenarioRegistry directly
        # without a config entry.
        self._entities: dict[str, SupernotifyScenarioBinarySensor] = {}
        # Shared occupancy/ConditionVariables snapshot for the scenario currently being batch
        # refreshed - set for the duration of async_refresh_scenario_states()'s loop, read by
        # scenario_is_on() so determine_occupancy() runs once per refresh instead of once per
        # scenario. None outside of a batch refresh (each scenario_is_on() call then computes
        # its own, e.g. a single entity being read on demand).
        self._batch_cvars: ConditionVariables | None = None

    async def initialize(
        self,
        delivery_registry: DeliveryRegistry,
        mobile_actions: ConfigType,
        hass_api: HomeAssistantAPI,
    ) -> None:

        for scenario_name, scenario_definition in self._config.items():
            scenario = Scenario(scenario_name, scenario_definition, delivery_registry, hass_api)
            if await scenario.validate(valid_action_group_names=list(mobile_actions)):
                self.scenarios[scenario_name] = scenario
            else:
                _LOGGER.warning("SUPERNOTIFY Scenario %s failed to validate, ignoring", scenario.name)
        self._hass_api: HomeAssistantAPI = hass_api
        self._scenario_cond_entities = self._collect_scenario_condition_entities()
        self._scenario_by_entity = self._index_scenarios_by_entity()

        # Keep the scenario binary_sensors' state current: react to their condition entities
        # (immediate, and only for the scenarios that depend on the entity that changed), plus
        # a periodic sweep for conditions no entity change announces - time windows, sun, and
        # templates whose dependencies could not be extracted.
        # Evaluating conditions costs whatever the conditions cost, so the whole mechanism is
        # switchable: `scenario_control: {enabled: false}` subscribes to nothing and starts no
        # timer, and `refresh_interval: 0` keeps the reactive path without the sweep.
        if self.scenario_state_enabled:
            scenario_watch: set[str] = set(self._scenario_by_entity)
            if scenario_watch:
                hass_api.subscribe_state(sorted(scenario_watch), self.async_refresh_scenario_states)
            if self.scenario_state_interval:
                hass_api.subscribe_interval(self.scenario_state_interval, self.async_refresh_scenario_states)
        else:
            _LOGGER.info("SUPERNOTIFY Scenario state refresh is off, scenario binary_sensors will be unknown")

    def register_entity(self, name: str, entity: SupernotifyScenarioBinarySensor) -> None:
        """Called by SupernotifyScenarioBinarySensor.async_added_to_hass()."""
        self._entities[name] = entity

    def unregister_entity(self, name: str) -> None:
        """Called by SupernotifyScenarioBinarySensor.async_will_remove_from_hass()."""
        self._entities.pop(name, None)

    @callback
    def async_refresh_entity(self, name: str, context: Context | None = None) -> None:
        """Re-publish one scenario's binary_sensor now, whether or not periodic refresh is on,
        attributing any change of state to `context` if given"""
        entity = self._entities.get(name)
        if entity is not None:
            if context is not None:
                entity.async_set_context(context)
            entity.async_write_ha_state()

    def scenario_has_state(self, scenario: Scenario) -> bool:
        """Whether a scenario has any state to report - anything that hasn't opted out with
        expose_state. That is the evaluated state of its conditions if it has any, otherwise
        a manual state that something outside Supernotify sets, see Scenario.manual_active."""
        return scenario.expose_state

    def scenario_is_on(self, scenario: Scenario) -> bool | None:
        """`is_on` for SupernotifyScenarioBinarySensor - None maps to STATE_UNKNOWN."""
        if scenario.is_manual:
            return scenario.manual_active
        state = self._scenario_state(scenario, self._batch_cvars)
        if state == STATE_UNKNOWN:
            return None
        return state == STATE_ON

    def _collect_scenario_condition_entities(self) -> dict[str, set[str]]:
        """Entities referenced by each scenario's conditions.

        A scenario whose conditions reference no Home Assistant entity depends
        only on the per-notification variables (notification_priority /
        applied_scenarios). Such a scenario is 'transient': it has no meaningful
        state between notifications, so it is left as STATE_UNKNOWN. Extraction is
        best-effort (templates are opaque); the periodic refresh is the safety net.
        """
        mapping: dict[str, set[str]] = {}
        for name, scenario in self.scenarios.items():
            ents: set[str] = set()
            for cond in scenario.conditions_config or []:
                try:
                    ents |= condition.async_extract_entities(cond)
                except Exception:
                    _LOGGER.debug("SUPERNOTIFY could not extract entities for scenario %s", name)
            mapping[name] = ents
        return mapping

    @property
    def scenario_state_enabled(self) -> bool:
        return bool(self.scenario_control.get(CONF_REFRESH, False))

    @property
    def scenario_state_interval(self) -> int:
        return int(self.scenario_control.get(CONF_REFRESH_INTERVAL, SCENARIO_STATE_REFRESH_DEFAULT))

    def _index_scenarios_by_entity(self) -> dict[str, set[str]]:
        """Reverse of _collect_scenario_condition_entities: entity -> scenarios depending on it.

        Used to re-evaluate only the scenarios a state change can actually affect, instead of
        the whole registry on every event.
        """
        index: dict[str, set[str]] = {}
        for name, entities in self._scenario_cond_entities.items():
            scenario = self.scenarios.get(name)
            if scenario is not None and not scenario.expose_state:
                continue
            for entity_id in entities:
                index.setdefault(entity_id, set()).add(name)
        return index

    def _scenario_state(self, scenario: Scenario, cvars: ConditionVariables | None = None) -> str:
        """State to expose for a scenario binary_sensor.

        - refresh not switched on in `scenario_control` -> STATE_UNKNOWN, since nothing
          would keep an evaluated state current and it would stay as it was at startup;
        - no conditions at all (manual/emergency-only scenario) -> STATE_UNKNOWN
          (state is undefined outside of a notification);
        - otherwise ON/OFF from a neutral evaluation (current occupancy, medium
          priority), the same basis as enquire_active_scenarios() - including a
          scenario whose conditions reference no HA entity (e.g. a pure now()/date
          template): those are exactly what the periodic sweep in initialize() exists
          to keep current, so they get evaluated for real rather than stuck at UNKNOWN.
          A condition keyed off notification_priority/applied_scenarios/message/title
          instead will always evaluate the same way here, since those are neutral
          placeholders rather than real values - a known, accepted limitation rather
          than something this method tries to detect and suppress.
        """
        if not self.scenario_state_enabled or not scenario.expose_state:
            return STATE_UNKNOWN
        if not scenario.conditions_config:
            return STATE_UNKNOWN
        if cvars is None:
            occupiers = self._people_registry.determine_occupancy()
            cvars = ConditionVariables([], [], [], PRIORITY_MEDIUM, occupiers, None, None)
        return STATE_ON if scenario.evaluate(cvars) else STATE_OFF

    @callback
    def async_refresh_scenario_states(self, *args: Any) -> None:
        """Ask each affected scenario's binary_sensor entity to re-read and re-publish its state.

        Triggered by the 1-minute timer (time/date scenarios and any dependency
        not captured by entity extraction) and by state changes of the scenarios'
        condition entities (immediate reactivity). The entity's own `is_on`
        property (via scenario_is_on() above) does the actual (pure, in-memory)
        evaluation on read; this only decides which entities need to refresh, and
        is a no-op for a scenario with no entity registered yet (e.g. before the
        binary_sensor platform has finished loading).
        """
        if not self.scenario_state_enabled:
            return
        names: set[str] | None = None
        context: Context | None = None
        if args:
            event = args[0]
            entity_id = getattr(event, "data", {}).get("entity_id") if hasattr(event, "data") else None
            if entity_id is not None:
                names = self._scenario_by_entity.get(entity_id, set())
                if not names:
                    return
                # so a scenario turning on or off is attributed, in the logbook and history, to
                # whatever changed the condition entity - the periodic sweep has no such cause
                context = getattr(event, "context", None)

        # Computed once for the whole batch (see _batch_cvars/scenario_is_on) rather than once
        # per scenario below - determine_occupancy() is only dict lookups, not real I/O, but
        # doing it once per refresh instead of once per scenario is the correct scale for a
        # mechanism meant to run on every relevant state change and every periodic sweep.
        occupiers = self._people_registry.determine_occupancy()
        self._batch_cvars = ConditionVariables([], [], [], PRIORITY_MEDIUM, occupiers, None, None)
        refreshed: int = 0
        try:
            for name in self.scenarios if names is None else names:
                entity = self._entities.get(name)
                if entity is not None:
                    if context is not None:
                        entity.async_set_context(context)
                    entity.async_write_ha_state()
                    refreshed += 1
        finally:
            self._batch_cvars = None
        _LOGGER.debug("SUPERNOTIFY Refreshed state of %s scenario binary_sensors", refreshed)


class Scenario:
    def __init__(
        self,
        name: str,
        scenario_definition: dict[str, Any],
        delivery_registry: DeliveryRegistry,
        hass_api: HomeAssistantAPI,
    ) -> None:
        self.hass_api: HomeAssistantAPI = hass_api
        self.delivery_registry = delivery_registry
        self.enabled: bool = scenario_definition.get(CONF_ENABLED, True)
        # as configured, which enabled can be overridden from at runtime by the scenario switch
        self.config_enabled: bool = self.enabled
        self.expose_state: bool = scenario_definition.get(CONF_EXPOSE_STATE, True)
        self.name: str = name
        self.alias: str | None = scenario_definition.get(CONF_ALIAS)
        self.notify_entity: str | None = scenario_definition.get(CONF_NOTIFY_ENTITY)
        # set once its notify entity is made, see exposed_notify_entities() in notify.py
        self.notify_entity_id: str | None = None
        self.conditions: ConditionsFunc | None = None
        self.conditions_config: list[ConfigType] | None = scenario_definition.get(CONF_CONDITIONS)
        # With no conditions to evaluate, whether the scenario applies is set from outside, by
        # the state of its binary_sensor - see SupernotifyScenarioManualBinarySensor
        self.manual_active: bool = False
        # a mapping for the notification's own image, or a list of images added after the notification's
        self.media: dict[str, Any] | list[dict[str, Any]] | None = scenario_definition.get(CONF_MEDIA)
        self.action_groups: list[str] = scenario_definition.get(CONF_ACTION_GROUP_NAMES, [])
        self._config_delivery: dict[str, DeliveryCustomization]
        self.delivery_overrides: dict[str, DeliveryCustomization] = {}
        self._delivery_selector: dict[str, str] = {}
        self.last_trace: ActionTrace | None = None
        self.startup_issue_count: int = 0

        delivery_data = scenario_definition.get(CONF_DELIVERY)
        if isinstance(delivery_data, list):
            # a bare list of deliveries implies enabling
            _LOGGER.debug("SUPERNOTIFY Scenario %s delivery default enabled for list %s", self.name, delivery_data)
            self._config_delivery = {k: DeliveryCustomization(config=None, default_enabled=True) for k in delivery_data}
        elif isinstance(delivery_data, str) and delivery_data:
            # a bare list of deliveries implies enabled delivery
            _LOGGER.debug("SUPERNOTIFY Scenario %s delivery default enabled for single %s", self.name, delivery_data)
            self._config_delivery = {delivery_data: DeliveryCustomization(config=None, default_enabled=True)}
        elif isinstance(delivery_data, dict):
            # whereas a dict may be used to tune or restrict
            _LOGGER.debug("SUPERNOTIFY Scenario %s delivery selection %s", self.name, delivery_data)
            self._config_delivery = {}
            for k, v in delivery_data.items():
                # a wildcard/regex pattern with no explicit enabled: only apply as an
                # override to deliveries already selected elsewhere, don't force-enable
                # every delivery it happens to match (e.g. selection: scenario deliveries)
                self._config_delivery[k] = DeliveryCustomization(
                    config=v, default_enabled=True if k in delivery_registry.deliveries else None
                )
        elif delivery_data:
            _LOGGER.warning("SUPERNOTIFY Unable to interpret scenario %s delivery data %s", self.name, delivery_data)
            self._config_delivery = {}
        else:
            _LOGGER.warning("SUPERNOTIFY No delivery definitions for scenario %s", self.name)
            self._config_delivery = {}

    @property
    def is_manual(self) -> bool:
        """A scenario with no conditions, which only applies when its manual state is on"""
        return not self.conditions_config

    def unload_conditions(self) -> None:
        if self.conditions is not None:
            self.conditions.async_unload()
            self.conditions = None

    async def validate(self, valid_action_group_names: list[str] | None = None) -> bool:
        """Validate Home Assistant conditiion definition at initiation"""
        if self.conditions_config:
            error: str | None = None
            try:
                # note: basic template syntax within conditions already validated by voluptuous checks
                self.unload_conditions()
                self.conditions = await self.hass_api.build_conditions(
                    self.conditions_config, strict=True, validate=True, name=self.name
                )
            except vol.Invalid as vi:
                _LOGGER.error(
                    f"SUPERNOTIFY Condition definition for scenario {self.name} fails Home Assistant schema check {vi}"
                )
                error = str(vi)
            except Exception as e:
                _LOGGER.error(
                    "SUPERNOTIFY Disabling scenario %s with error validating %s: %s",
                    self.name,
                    self.conditions_config,
                    e,
                )
                error = str(e)
            if error is not None:
                self.startup_issue_count += 1
                self.hass_api.raise_issue(
                    f"scenario_{self.name}_condition",
                    is_fixable=False,
                    issue_key="scenario_condition",
                    issue_map={"scenario": self.name, "error": error},
                    severity=ir.IssueSeverity.ERROR,
                    learn_more_url="https://supernotify.rhizomatics.org.uk/configuration/scenarios/",
                )

        for name_or_pattern, config in self._config_delivery.items():
            matched: bool = False
            delivery: Delivery | None = self.delivery_registry.deliveries.get(name_or_pattern)
            if delivery:
                self.delivery_overrides[delivery.name] = config
                self._delivery_selector[delivery.name] = name_or_pattern
                matched = True
            else:
                # look for a wildcard match instead
                for delivery_name in self.delivery_registry.deliveries:
                    if re.fullmatch(name_or_pattern, delivery_name):
                        if self._delivery_selector.get(delivery_name) == delivery_name:
                            _LOGGER.debug(
                                f"SUPERNOTIFY Scenario {self.name} ignoring '{name_or_pattern}' shadowing explicit delivery {delivery_name}"
                            )
                        else:
                            _LOGGER.debug(
                                f"SUPERNOTIFY Scenario {self.name} delivery '{name_or_pattern}' matched {delivery_name}"
                            )
                            self.delivery_overrides[delivery_name] = config
                            self._delivery_selector[delivery_name] = name_or_pattern
                            matched = True
            if not matched:
                _LOGGER.error(f"SUPERNOTIFY Scenario {self.name} has delivery {name_or_pattern} not found")
                self.startup_issue_count += 1
                self.hass_api.raise_issue(
                    f"scenario_{self.name}_delivery_{name_or_pattern.replace('.', 'DOT').replace('*', 'STAR')}",
                    is_fixable=False,
                    issue_key="scenario_delivery",
                    issue_map={
                        "scenario": self.name,
                        "delivery": name_or_pattern,
                        "deliveries": ", ".join(self.delivery_registry.deliveries),
                    },
                    severity=ir.IssueSeverity.WARNING,
                    learn_more_url="https://supernotify.rhizomatics.org.uk/configuration/scenarios/",
                )

        if self.enabling_deliveries():
            # deliberate as often as not, so info not warning - but easily mistaken for an override only
            _LOGGER.info(
                "SUPERNOTIFY Scenario %s switches on %s for every notification while it applies,"
                " leave `enabled:` empty to only change a delivery when already selected",
                self.name,
                ", ".join(self.enabling_deliveries()),
            )

        if valid_action_group_names is not None:
            invalid_action_groups: list[str] = []
            for action_group_name in self.action_groups:
                if action_group_name not in valid_action_group_names:
                    _LOGGER.error(
                        f"SUPERNOTIFY Unknown action group {action_group_name} removed from scenario {self.name}"
                    )
                    invalid_action_groups.append(action_group_name)
                    self.startup_issue_count += 1
                    self.hass_api.raise_issue(
                        f"scenario_{self.name}_action_group_{action_group_name}",
                        is_fixable=False,
                        issue_key="scenario_action_group",
                        issue_map={
                            "scenario": self.name,
                            "action_group": action_group_name,
                            "action_groups": ", ".join(valid_action_group_names),
                        },
                        severity=ir.IssueSeverity.WARNING,
                        learn_more_url="https://supernotify.rhizomatics.org.uk/configuration/scenarios/",
                    )
            for action_group_name in invalid_action_groups:
                self.action_groups.remove(action_group_name)

        return self.startup_issue_count == 0

    def enabling_deliveries(self) -> list[str]:
        # default_enabled (see __init__/DeliveryCustomization) already resolves whether an
        # omitted `enabled` key should count as enabling: True for a directly-named delivery
        # (matching the list/string delivery config forms), None for a wildcard/regex match
        # so it doesn't force-select every delivery it happens to match. An explicit
        # `enabled: None` (e.g. just to carry a priority override) is left as None too, not
        # upgraded to the default - only a real `enabled: true` should land here.
        return [del_name for del_name, del_config in self.delivery_overrides.items() if del_config.enabled is True]

    def relevant_deliveries(self) -> list[str]:
        return [
            del_name
            for del_name, del_config in self.delivery_overrides.items()
            if del_config.enabled or del_config.enabled is None
        ]

    def disabling_deliveries(self) -> list[str]:
        return [del_name for del_name, del_config in self.delivery_overrides.items() if del_config.enabled is False]

    def delivery_customization(self, delivery_name: str) -> DeliveryCustomization | None:
        return self.delivery_overrides.get(delivery_name)

    def attributes(self, include_condition: bool = True, include_trace: bool = False) -> dict[str, Any]:
        """Return scenario attributes"""
        attrs = {
            ATTR_NAME: self.name,
            ATTR_ENABLED: self.enabled,
            ATTR_MEDIA: self.media,
            "action_groups": self.action_groups,
            "delivery": self.delivery_overrides,
        }
        if self.alias:
            attrs[ATTR_FRIENDLY_NAME] = self.alias
        if include_condition:
            attrs["conditions"] = self.conditions_config
        if include_trace and self.last_trace:
            attrs["trace"] = self.last_trace.as_extended_dict()
        return attrs

    def delivery_config(self, delivery_name: str) -> DeliveryCustomization | None:
        return self.delivery_overrides.get(delivery_name)

    def contents(self, minimal: bool = False, **_kwargs: Any) -> dict[str, Any]:
        """Archive friendly view of scenario"""
        return self.attributes(include_condition=False, include_trace=not minimal)

    def evaluate(self, condition_variables: ConditionVariables) -> bool:
        """Evaluate scenario conditions"""
        result: bool | None = False
        if self.enabled and self.is_manual:
            return self.manual_active
        if self.enabled and self.conditions:
            try:
                result = self.hass_api.evaluate_conditions(self.conditions, condition_variables)
                if result is None:
                    _LOGGER.warning(f"SUPERNOTIFY Scenario {self.name} condition empty result")
            except Exception as e:
                _LOGGER.error(
                    "SUPERNOTIFY Scenario %s condition eval failed: %s, vars: %s",
                    self.name,
                    e,
                    condition_variables.as_dict() if condition_variables else {},
                )
        return result if result is not None else False

    async def trace(self, condition_variables: ConditionVariables) -> bool:
        """Trace scenario condition execution"""
        result: bool | None = False
        trace: ActionTrace | None = None
        if self.enabled and self.is_manual:
            return self.manual_active
        if self.enabled and self.conditions:
            result, trace = await self.hass_api.trace_conditions(
                self.conditions, condition_variables, trace_name=f"scenario_{self.name}"
            )
            if trace:
                self.last_trace = trace
        return result if result is not None else False


@contextmanager
def trace_action(
    hass: HomeAssistant,
    item_id: str,
    config: dict[str, Any],
    context: Context | None = None,
    stored_traces: int = 5,
) -> Generator[ActionTrace]:
    """Trace execution of a scenario."""
    trace = ActionTrace(item_id, config, None, context or Context())
    async_store_trace(hass, trace, stored_traces)

    try:
        yield trace
    except Exception as ex:
        if item_id:
            trace.set_error(ex)
        raise
    finally:
        if item_id:
            trace.finished()
