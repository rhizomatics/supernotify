from __future__ import annotations

import datetime as dt
import pathlib
from typing import TYPE_CHECKING, Any, cast
from unittest.mock import patch

from homeassistant import config as hass_config
from homeassistant.components.notify.const import DOMAIN as NOTIFY_DOMAIN
from homeassistant.const import ATTR_AREA_ID, ATTR_FLOOR_ID, ATTR_LABEL_ID, CONF_PLATFORM, SERVICE_RELOAD
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.service import async_call_from_config
from homeassistant.setup import async_setup_component
from pytest_unordered import unordered

from custom_components.supernotify import DOMAIN
from custom_components.supernotify.model import Target
from custom_components.supernotify.schema import FULL_CONFIG_SCHEMA, EnvelopeOutcome
from tests.components.supernotify.ha_testing import MockConfigEntry

from .hass_setup_lib import assert_clean_notification, assert_json_round_trip, setup_supernotify

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant, ServiceResponse, State
    from homeassistant.util.json import JsonObjectType

    from custom_components.supernotify.engine import SupernotifyEngine

FIXTURE = pathlib.Path(__file__).parent.joinpath("..", "..", "..", "examples", "maximal.yaml")


async def _setup_supernotify(hass: HomeAssistant, config: dict) -> SupernotifyEngine:
    """Set up supernotify from a top-level `supernotify:` YAML config and return the live
    service - the config entry (bootstrapped automatically) is the sole owner of it now, so
    there's no more hass.data["notify_services"][DOMAIN] legacy-platform bucket to read."""
    await setup_supernotify(hass, config)
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    return entry.runtime_data


SIMPLE_CONFIG = {
    "delivery": {
        "testing": {
            "transport": "generic",
            "target": ["notify.testy"],
            "action": "notify.send_message",
            "inclusion": ["default"],
        },
        "plain_email": {"transport": "email"},
        "chime_person": {"transport": "chime", "selection": ["scenario", "fallback"], "data": {"chime_tune": "person"}},
    },
    "archive": {"enabled": True},
    "scenarios": {
        "simple": {"alias": "Not much happens"},
        "somebody": {"delivery": {"chime_person": {}}},
    },
    "recipients": [
        {
            "person": "person.house_owner",
            "email": "test@testing.com",
            "phone_number": "+4497177848484",
            "delivery": {"chime": {"target": "switch.office_bell", "data": {"volume": "whisper"}}},
            "target": {"discord": "@mickey", "telegram": "mickey.mouse", "812Mhz": ["039392", "84834"]},
        }
    ],
    "transports": {
        "chime": {
            "delivery_defaults": {
                "target": ["media_player.lobby", "switch.doorbell"],
                "options": {
                    "chime_aliases": {"person": {"media_player": "bell_02", "switch": {"target": "switch.chime_ding"}}}
                },
            }
        },
        "email": {"enabled": False, "delivery_defaults": {"action": "notify.smtp"}},
    },
}


def test_schema() -> None:
    assert FULL_CONFIG_SCHEMA(SIMPLE_CONFIG)


async def test_transport_setup(hass: HomeAssistant) -> None:
    await _setup_supernotify(hass, SIMPLE_CONFIG)
    assert hass.states.get("switch.supernotify_transport_chime").state == "on"  # type: ignore
    assert hass.states.get("switch.supernotify_transport_generic").state == "on"  # type: ignore
    assert hass.states.get("switch.supernotify_transport_email").state == "off"  # type: ignore
    assert hass.states.get("switch.supernotify_delivery_plain_email").state == "off"  # type: ignore
    assert hass.states.get("switch.supernotify_delivery_testing").state == "on"  # type: ignore
    # the deprecated binary_sensors are never created for a new install
    assert hass.states.get("binary_sensor.supernotify_transport_chime") is None
    assert hass.states.get("binary_sensor.supernotify_delivery_testing") is None


async def test_reload(hass: HomeAssistant) -> None:
    hass.states.async_set("alarm_control_panel.home_alarm_control", "")
    # FIXTURE (maximal.yaml) has "alexa_announce"/"mobile_push"/"alexa_show"/"upstairs_siren"
    # deliveries with no action override, for alexa_devices/mobile_push/media_player/mqtt
    # respectively - each needs its own real discovery signal to register
    MockConfigEntry(domain="alexa_devices", data={}).add_to_hass(hass)
    er.async_get(hass).async_get_or_create("notify", "alexa_devices", "kitchen_echo_unique_id")
    MockConfigEntry(domain="mobile_app", data={}).add_to_hass(hass)
    MockConfigEntry(domain="mqtt", data={}).add_to_hass(hass)
    hass.states.async_set("media_player.kitchen_2", "idle")

    await _setup_supernotify(hass, SIMPLE_CONFIG)

    assert hass.services.has_service(NOTIFY_DOMAIN, DOMAIN)

    with patch.object(hass_config, "YAML_CONFIG_FILE", FIXTURE):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_RELOAD,
            {},
            blocking=True,
        )
        await hass.async_block_till_done()

    # supernotify.reload re-reads the top-level `supernotify:` YAML and reloads the config
    # entry in place - same service name, new delivery/recipient content from FIXTURE.
    assert hass.services.has_service(NOTIFY_DOMAIN, DOMAIN)
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    uut = entry.runtime_data
    # FIXTURE's 3 recipients are imported alongside SIMPLE_CONFIG's, which stays a subentry
    assert len(uut.context.people_registry.people) == 4

    assert "notify_entity" in uut.context.delivery_registry.deliveries
    assert "html_email" in uut.context.delivery_registry.deliveries
    assert "backup_mail" in uut.context.delivery_registry.deliveries
    assert "backup_mail" not in [d.name for d in uut.context.delivery_registry.implicit_deliveries]
    assert "text_message" in uut.context.delivery_registry.deliveries
    assert "alexa_announce" in uut.context.delivery_registry.deliveries
    assert "mobile_push" in uut.context.delivery_registry.deliveries
    assert "alexa_show" in uut.context.delivery_registry.deliveries
    assert "play_chimes" in uut.context.delivery_registry.deliveries
    assert "doorbell_chime_alexa" in uut.context.delivery_registry.deliveries
    assert "sleigh_bells" in uut.context.delivery_registry.deliveries
    assert "upstairs_siren" in uut.context.delivery_registry.deliveries
    assert "my_hw_notifiers" in uut.context.delivery_registry.deliveries
    assert uut.context.delivery_registry.deliveries["my_hw_notifiers"].target == Target({
        ATTR_FLOOR_ID: ["ground"],
        ATTR_LABEL_ID: ["433sounder"],
        ATTR_AREA_ID: ["backyard"],
    })
    assert "expensive_api_call" in uut.context.delivery_registry.deliveries
    assert "expensive_api_call" not in [d.name for d in uut.context.delivery_registry.implicit_deliveries]
    assert "persistent" in uut.context.delivery_registry.deliveries
    assert "persistent" not in [d.name for d in uut.context.delivery_registry.implicit_deliveries]

    # +6 vs explicit deliveries: "chime", "persistent", "notify_entity", "alexa_devices", "mqtt"
    # and "media" are all auto-configured alongside the fixture's own explicitly-named deliveries
    # for those same transports (e.g. "chime" alongside play_chimes/doorbell_chime_alexa/
    # sleigh_bells) - every loadable, viable transport gets its own auto-configured delivery
    # regardless of what else is explicitly configured for it. "mobile_push" doesn't add one of
    # its own on top: its explicit delivery is itself named "mobile_push" (same as the
    # transport), so the auto-config merges into it instead. Nor does "email": SIMPLE_CONFIG's
    # plain_email delivery had the email transport listed already, before FIXTURE, so FIXTURE's
    # `transports: email:`, with the action an auto-configured delivery needs, isn't imported -
    # YAML transports are only imported once, as transports are changed in the integration
    assert list(uut.context.delivery_registry.deliveries.keys()) == unordered([
        "html_email",
        "backup_mail",
        "direct_mail",
        "text_message",
        "sms",
        "alexa_announce",
        "alexa_devices",
        "mobile_push",
        "alexa_show",
        "media",
        "mqtt",
        "play_chimes",
        "doorbell_chime_alexa",
        "sleigh_bells",
        "chime",
        "persistent",
        "expensive_api_call",
        "my_hw_notifiers",
        "alexa_red_alert",
        "upstairs_siren",
        "notify_entity",
    ])

    # has_service() alone can't tell a freshly rewired notify.supernotify from a stale one left
    # over from before the reload (both would report True) - actually call it and confirm the
    # delivery lands on this reloaded engine, not some earlier instance
    await hass.services.async_call(NOTIFY_DOMAIN, DOMAIN, {"message": "post-reload delivery check"}, blocking=True)
    await hass.async_block_till_done()
    assert uut.last_notification is not None
    assert uut.last_notification.message == "post-reload delivery check"


async def test_call_action(hass: HomeAssistant) -> None:
    await _setup_supernotify(hass, SIMPLE_CONFIG)

    await hass.services.async_call(
        NOTIFY_DOMAIN,
        DOMAIN,
        {"title": "my title", "message": "unit test 9484", "data": {"delivery": {"testing": None}}},
        blocking=True,
    )
    notification = await hass.services.async_call(
        "supernotify", "enquire_last_notification", None, blocking=True, return_response=True
    )
    assert_clean_notification(notification)

    assert notification["deliveries"]["testing"][EnvelopeOutcome.SUCCESS][0]["message"] == "unit test 9484"  # type: ignore
    assert notification["priority"] == "medium"  # type: ignore


async def test_empty_config(hass: HomeAssistant) -> None:
    await _setup_supernotify(hass, {})

    assert hass.services.has_service(NOTIFY_DOMAIN, DOMAIN)
    await hass.services.async_call(NOTIFY_DOMAIN, DOMAIN, {"title": "my title", "message": "unit test"}, blocking=True)
    notification: JsonObjectType | None = await hass.services.async_call(
        "supernotify", "enquire_last_notification", None, blocking=True, return_response=True
    )
    await hass.async_block_till_done()
    assert_clean_notification(notification, expected_delivered=0)


async def test_empty_config_delivers_to_notify_entities(hass: HomeAssistant) -> None:
    await _setup_supernotify(hass, {})
    assert await async_setup_component(
        hass, "file", {"file": [{"platform": "notify", "name": "notilog", "filepath": "notify.log"}]}
    )
    await hass.async_block_till_done()

    assert hass.services.has_service(NOTIFY_DOMAIN, DOMAIN)
    await hass.services.async_call(
        NOTIFY_DOMAIN,
        DOMAIN,
        {"title": "my title", "message": "unit test", "target": ["notify.notilog"]},
        blocking=True,
    )
    notification: JsonObjectType | None = await hass.services.async_call(
        "supernotify", "enquire_last_notification", None, blocking=True, return_response=True
    )
    await hass.async_block_till_done()

    assert_clean_notification(notification, expected_deliveries={"notify_entity": 1})

    await hass.services.async_call(NOTIFY_DOMAIN, DOMAIN, {"title": "my title", "message": "unit test"}, blocking=True)
    notification = await hass.services.async_call(
        "supernotify", "enquire_last_notification", None, blocking=True, return_response=True
    )
    await hass.async_block_till_done()
    assert notification is not None
    # type: ignore[assignment,index,call-overload]
    assert_clean_notification(notification, 0)


async def test_exposed_states(hass: HomeAssistant) -> None:
    await _setup_supernotify(hass, SIMPLE_CONFIG)
    states: list[State] = [state for state in hass.states.async_all() if "supernotify" in state.entity_id]

    for state in states:
        if state.attributes:
            assert_json_round_trip(state.attributes, label=state.entity_id)


async def test_exposed_scenario_events(hass: HomeAssistant) -> None:
    await _setup_supernotify(hass, SIMPLE_CONFIG)
    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": "switch.supernotify_scenario_simple"}, blocking=True
    )
    await hass.async_block_till_done()
    response = await hass.services.async_call(
        "supernotify", "enquire_deliveries_by_scenario", None, blocking=True, return_response=True
    )
    await hass.async_block_till_done()
    assert response == {"somebody": {"enabled": ["chime_person"], "disabled": [], "applies": ["chime_person"]}}
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": "switch.supernotify_scenario_simple"}, blocking=True
    )
    await hass.async_block_till_done()
    response = await hass.services.async_call(
        "supernotify", "enquire_deliveries_by_scenario", None, blocking=True, return_response=True
    )
    await hass.async_block_till_done()
    assert response == {
        "simple": {"enabled": [], "disabled": [], "applies": []},
        "somebody": {"enabled": ["chime_person"], "disabled": [], "applies": ["chime_person"]},
    }


async def test_exposed_delivery_events(hass: HomeAssistant) -> None:
    # mobile_push/notify_entity only auto-configure once their prerequisites exist
    MockConfigEntry(domain="mobile_app", data={}).add_to_hass(hass)
    hass.states.async_set("notify.mock_notify_target", "unknown")
    await _setup_supernotify(hass, SIMPLE_CONFIG)
    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": "switch.supernotify_delivery_testing"}, blocking=True
    )
    await hass.async_block_till_done()
    response = await hass.services.async_call(
        "supernotify", "enquire_implicit_deliveries", None, blocking=True, return_response=True
    )
    await hass.async_block_till_done()
    assert response == {"mobile_push": ["mobile_push"], "notify_entity": ["notify_entity"]}
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": "switch.supernotify_delivery_testing"}, blocking=True
    )
    await hass.async_block_till_done()
    response = await hass.services.async_call(
        "supernotify", "enquire_implicit_deliveries", None, blocking=True, return_response=True
    )
    await hass.async_block_till_done()
    assert response == {
        "generic": ["testing"],
        "mobile_push": ["mobile_push"],
        "notify_entity": ["notify_entity"],
    }


async def test_exposed_recipients(hass: HomeAssistant) -> None:
    await _setup_supernotify(hass, SIMPLE_CONFIG)
    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": "switch.supernotify_recipient_house_owner"}, blocking=True
    )
    await hass.async_block_till_done()
    response = await hass.services.async_call(
        "supernotify", "enquire_recipients", None, blocking=True, return_response=True
    )
    await hass.async_block_till_done()
    expected_response: dict[str, Any] = {
        "recipients": [
            {
                "person": "person.house_owner",
                "alias": None,
                "enabled": False,
                "email": "test@testing.com",
                "phone_number": "+4497177848484",
                "user_id": None,
                "mobile_discovery": True,
                "mobile_devices": [],
                "delivery": {
                    "chime": {
                        "target": {"entity_id": ["switch.office_bell"]},
                        "enabled": None,
                        "data": {"volume": "whisper"},
                    }
                },
                "target": {
                    "discord": ["@mickey"],
                    "telegram": ["mickey.mouse"],
                    "812Mhz": ["039392", "84834"],
                    "person_id": ["person.house_owner"],
                    "email": ["test@testing.com"],
                    "phone": ["+4497177848484"],
                },
            }
        ]
    }
    assert response == expected_response
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": "switch.supernotify_recipient_house_owner"}, blocking=True
    )
    await hass.async_block_till_done()
    response = await hass.services.async_call(
        "supernotify", "enquire_recipients", None, blocking=True, return_response=True
    )
    await hass.async_block_till_done()
    expected_response["recipients"][0]["enabled"] = True
    assert response == expected_response


async def test_notify_entity_group_including_recipients(hass: HomeAssistant) -> None:
    """Recipients are exposed as real notify.recipient_<name> entities, so HA's built-in
    Notify Group helper can fan a single notify.send_message call out to several of them."""
    service = await _setup_supernotify(hass, {"recipients": [{"person": "person.alice"}, {"person": "person.bob"}]})

    group_entry = MockConfigEntry(
        domain="group",
        options={"group_type": "notify", "entities": ["notify.recipient_alice", "notify.recipient_bob"]},
        title="Household",
    )
    group_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(group_entry.entry_id)
    await hass.async_block_till_done()

    with patch.object(service, "async_send_message", wraps=service.async_send_message) as spy:
        await hass.services.async_call(
            NOTIFY_DOMAIN,
            "send_message",
            {"entity_id": "notify.household", "message": "unit test", "title": "my title"},
            blocking=True,
        )
        await hass.async_block_till_done()

    targets = sorted(call.kwargs["target"] for call in spy.call_args_list)
    assert targets == ["notify.recipient_alice", "notify.recipient_bob"]
    assert hass.states.get("notify.recipient_alice").state not in (None, "unknown", "unavailable")  # type: ignore[union-attr]
    assert hass.states.get("notify.recipient_bob").state not in (None, "unknown", "unavailable")  # type: ignore[union-attr]


async def test_exposed_transport_events(hass: HomeAssistant) -> None:
    await _setup_supernotify(hass, SIMPLE_CONFIG)
    assert await async_setup_component(hass, "media_player", {"media_player": {CONF_PLATFORM: "test"}})
    assert await async_setup_component(hass, "switch", {"switch": {CONF_PLATFORM: "test"}})
    assert await async_setup_component(hass, "notify", {"notify": [{CONF_PLATFORM: "test"}]})
    await hass.async_block_till_done()

    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": "switch.supernotify_transport_generic"}, blocking=True
    )
    await hass.async_block_till_done()
    await hass.services.async_call(
        NOTIFY_DOMAIN,
        DOMAIN,
        {"title": "my title", "message": "unit test 9001a", "data": {"delivery": ["testing", "chime_person"]}},
        blocking=True,
    )
    notification = await hass.services.async_call(
        "supernotify", "enquire_last_notification", None, blocking=True, return_response=True
    )
    await hass.async_block_till_done()

    # "testing" is explicitly requested here, but its transport is switched off - excluded
    # before selection entirely (see delivery_skip_reason()/select_deliveries()), not counted
    # as skipped
    assert_clean_notification(notification, expected_deliveries={"chime_person": 1}, expected_skipped=0)
    assert notification is not None

    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": "switch.supernotify_transport_generic"}, blocking=True
    )
    await hass.async_block_till_done()
    await hass.services.async_call(
        NOTIFY_DOMAIN,
        DOMAIN,
        {"title": "my title", "message": "unit test 9001b", "data": {"delivery": ["testing", "chime_person"]}},
        blocking=True,
    )
    notification = await hass.services.async_call(
        "supernotify", "enquire_last_notification", None, blocking=True, return_response=True
    )
    await hass.async_block_till_done()
    assert_clean_notification(notification, expected_deliveries={"testing": 1, "chime_person": 1})


async def test_refresh_entities_action(hass: HomeAssistant) -> None:
    """supernotify.refresh_entities writes entity state, so has to run in the event loop -
    as a plain function it was run in a worker thread, and failed."""
    await _setup_supernotify(hass, SIMPLE_CONFIG)

    await hass.services.async_call(DOMAIN, "refresh_entities", None, blocking=True)
    await hass.async_block_till_done()

    assert hass.states.get("sensor.supernotify_notifications").state == "0"  # type: ignore[union-attr]
    assert hass.states.get("switch.supernotify_scenario_simple").state == "on"  # type: ignore[union-attr]


async def test_call_supplemental_actions(hass: HomeAssistant) -> None:
    await _setup_supernotify(hass, SIMPLE_CONFIG)
    response: ServiceResponse = await hass.services.async_call(
        "supernotify", "enquire_last_notification", None, blocking=True, return_response=True
    )
    await hass.async_block_till_done()
    assert response == {}

    response = await hass.services.async_call(
        "supernotify", "enquire_deliveries_by_scenario", None, blocking=True, return_response=True
    )
    await hass.async_block_till_done()
    assert response == {
        "simple": {"enabled": [], "disabled": [], "applies": []},
        "somebody": {"enabled": ["chime_person"], "disabled": [], "applies": ["chime_person"]},
    }

    response = await hass.services.async_call(
        "supernotify", "enquire_active_scenarios", None, blocking=True, return_response=True
    )
    await hass.async_block_till_done()
    assert response == {"scenarios": []}
    assert_json_round_trip(response, label="scenarios")

    response = await hass.services.async_call(
        "supernotify", "enquire_active_scenarios", {"trace": True}, blocking=True, return_response=True
    )
    await hass.async_block_till_done()
    assert response
    assert isinstance(response["scenarios"], list)
    assert "trace" in response
    assert isinstance(response["trace"], tuple)
    assert len(response["trace"]) == 3  # type: ignore
    enabled, disabled, cvars = response["trace"]
    assert isinstance(enabled, list)
    assert isinstance(disabled, list)
    assert isinstance(cvars, dict)
    assert [s["name"] for s in disabled] == ["simple", "somebody"]
    assert enabled == []
    assert cvars["notification_priority"] == "medium"
    assert_json_round_trip(response, label="active_scenarios")

    response = await hass.services.async_call("supernotify", "purge_archive", None, blocking=True, return_response=True)
    await hass.async_block_till_done()
    assert response is not None
    assert "purged" in response
    assert cast("int", response["purged"]) >= 0
    assert_json_round_trip(response, label="purged")


async def test_template_delivery(hass: HomeAssistant) -> None:
    await _setup_supernotify(hass, SIMPLE_CONFIG)
    await async_call_from_config(
        hass,
        {
            "service": "notify.supernotify",
            "data": """{
                        "title": "my title",
                        "message": "unit test {{ 100+5 }}",
                        "data": {
                            "priority": "{% if 3>5 %}low{% else %}high{%endif%}",
                            "delivery": {"email": {"data": {"footer": ""}}}}
                        }""",
        },
        blocking=True,
    )
    notification = await hass.services.async_call(
        "supernotify", "enquire_last_notification", None, blocking=True, return_response=True
    )
    assert_clean_notification(notification, expected_deliveries={"testing": 1})

    assert notification["deliveries"]["testing"][EnvelopeOutcome.SUCCESS][0]["message"] == "unit test 105"  # type: ignore
    assert notification["priority"] == "high"  # type: ignore


async def test_delivery_and_scenario(hass: HomeAssistant) -> None:
    await _setup_supernotify(hass, SIMPLE_CONFIG)
    assert await async_setup_component(hass, "media_player", {"media_player": {CONF_PLATFORM: "test"}})
    assert await async_setup_component(hass, "switch", {"switch": {CONF_PLATFORM: "test"}})
    assert await async_setup_component(hass, "notify", {"notify": [{CONF_PLATFORM: "test"}]})
    await hass.async_block_till_done()
    await hass.services.async_call(
        NOTIFY_DOMAIN,
        DOMAIN,
        {"title": "my title", "message": "unit test 85753", "data": {"apply_scenarios": ["somebody"]}},
        blocking=True,
    )
    notification = await hass.services.async_call(
        "supernotify", "enquire_last_notification", None, blocking=True, return_response=True
    )
    assert_clean_notification(notification, expected_deliveries={"chime_person": 1, "testing": 1})

    delivered_chimes = [
        e
        # type: ignore
        # type: ignore
        for e in notification["deliveries"]["chime_person"][EnvelopeOutcome.SUCCESS]  # type: ignore
        if e and isinstance(e, dict) and e.get("delivery_name", "") == "chime_person"
    ]
    assert len(delivered_chimes) == 1

    # type: ignore
    call_record: Any = delivered_chimes[0]["calls"][0]
    del call_record["elapsed"]
    ts = dt.datetime.fromisoformat(call_record["timestamp"])
    assert ts.tzinfo is not None
    assert dt.datetime.now(tz=dt.UTC).timestamp() - ts.timestamp() < 60
    del call_record["timestamp"]
    assert call_record == {
        "domain": "media_player",
        "action": "play_media",
        "action_data": {"media": {"media_content_type": "sound", "media_content_id": "bell_02"}},
        "target_data": {"entity_id": "media_player.lobby"},
        "debug": False,
    }


async def test_recipients_configured(hass: HomeAssistant) -> None:
    await _setup_supernotify(hass, SIMPLE_CONFIG)
    response: ServiceResponse = await hass.services.async_call(
        "supernotify", "enquire_recipients", None, blocking=True, return_response=True
    )
    await hass.async_block_till_done()
    assert response is not None
    assert "recipients" in response
    assert isinstance(response, dict)
    assert len(response["recipients"]) == 1  # type: ignore
    assert isinstance(response["recipients"], list)

    assert response["recipients"][0] == {
        "person": "person.house_owner",
        "alias": None,
        "enabled": True,
        "email": "test@testing.com",
        "phone_number": "+4497177848484",
        "user_id": None,
        "mobile_discovery": True,
        "mobile_devices": [],
        "delivery": {
            "chime": {
                "target": {"entity_id": ["switch.office_bell"]},
                "data": {"volume": "whisper"},
                "enabled": None,
            }
        },
        "target": {
            "discord": ["@mickey"],
            "telegram": ["mickey.mouse"],
            "812Mhz": ["039392", "84834"],
            "email": ["test@testing.com"],
            "phone": ["+4497177848484"],
            "person_id": ["person.house_owner"],
        },
    }


async def test_enquire_configuration_with_template_condition(hass: HomeAssistant) -> None:
    """A delivery with a template condition holds a Template after validation, which the service
    response could not serialize ("Unable to serialize to JSON", HTTP 500) - #241."""
    from homeassistant.helpers.json import json_bytes

    config: dict[str, Any] = {
        "delivery": {
            "testing": {
                "transport": "generic",
                "target": ["notify.testy"],
                "action": "notify.send_message",
                "inclusion": ["default"],
                "conditions": {
                    "condition": "and",
                    "conditions": [{"condition": "template", "value_template": "{{ 1 + 1 == 2 }}"}],
                },
            }
        },
    }
    await _setup_supernotify(hass, config)
    response = await hass.services.async_call(
        "supernotify", "enquire_configuration", None, blocking=True, return_response=True
    )
    assert response is not None
    # what the WebSocket and REST API do with a service response
    serialized = json_bytes(response).decode()
    assert "{{ 1 + 1 == 2 }}" in serialized
