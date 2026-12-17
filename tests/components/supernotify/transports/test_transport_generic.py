# ty: ignore[import-not-found]
from unittest.mock import ANY, Mock, call

from homeassistant.components.notify.const import ATTR_DATA, ATTR_MESSAGE, ATTR_TARGET, ATTR_TITLE

try:
    from homeassistant.components.ntfy.notify import SERVICE_PUBLISH_SCHEMA  # type: ignore[unresolved-import,attr-defined]  # ty: ignore
except ImportError:
    from homeassistant.components.ntfy.services import SERVICE_PUBLISH_SCHEMA  # type: ignore[no-redef,unresolved-import]
from dataclasses import replace

import pytest

try:
    from homeassistant.components.script import SCRIPT_TURN_ONOFF_SCHEMA  # type: ignore[attr-defined,unused-ignore] # ty: ignore[missing-module-member]
except ImportError:  # moved to services in 2026.11
    from homeassistant.components.script.services import (  # type: ignore[import-not-found,no-redef,unused-ignore]
        SCRIPT_TURN_ONOFF_SCHEMA,
    )
from homeassistant.components.siren import TURN_ON_SCHEMA
from homeassistant.const import CONF_ACTION
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.service import async_call_from_config
from homeassistant.setup import async_setup_component

from custom_components.supernotify import DOMAIN
from custom_components.supernotify.const import (
    CONF_DATA,
    CONF_DELIVERY,
    CONF_INCLUSION,
    CONF_OPTIONS,
    CONF_TRANSPORT,
    INCLUSION_DEFAULT,
    TRANSPORT_GENERIC,
)
from custom_components.supernotify.delivery import Delivery
from custom_components.supernotify.engine import SupernotifyEngine
from custom_components.supernotify.envelope import Envelope
from custom_components.supernotify.model import DataFilter, SuppressionReason, Target
from custom_components.supernotify.notification import Notification
from custom_components.supernotify.options import (
    OPTION_DATA_KEYS_EXCLUDE_RE,
    OPTION_DATA_KEYS_INCLUDE_RE,
    OPTION_DATA_KEYS_SELECT,
    OPTION_TARGET_CATEGORIES,
    SELECT_EXCLUDE,
    SELECT_INCLUDE,
)
from custom_components.supernotify.schema import EnvelopeOutcome
from custom_components.supernotify.transports.generic import OPTION_GENERIC_DOMAIN_STYLE, GenericTransport
from tests.components.supernotify.hass_setup_lib import TestingContext
from tests.components.supernotify.transports.schema_usage import (
    SchemaCase,
    assert_schema_usage,
    downstream_schema,
    sizes,
)


async def test_deliver() -> None:
    context = TestingContext(
        deliveries={
            "teleport": {
                CONF_TRANSPORT: TRANSPORT_GENERIC,
                CONF_ACTION: "notify.teleportation",
                CONF_OPTIONS: {OPTION_TARGET_CATEGORIES: ["_UNKNOWN_"]},
            }
        }
    )

    uut = GenericTransport(context)
    await context.test_initialize(transport_instances=[uut])
    await uut.initialize()

    await uut.deliver(
        Envelope(
            Delivery("teleport", context.delivery_config("teleport"), uut),
            Notification(
                context,
                message="hello there",
                title="testing",
                action_data={CONF_DELIVERY: {"teleport": {CONF_DATA: {"cuteness": "very"}}}},
            ),
            target=Target(["weird_generic_1", "weird_generic_2"]),
        )
    )
    context.hass.services.async_call.assert_has_calls([  # type: ignore
        call(
            "notify",
            "teleportation",
            service_data={
                ATTR_MESSAGE: "hello there",
                ATTR_TITLE: "testing",
                ATTR_DATA: {"cuteness": "very"},
                ATTR_TARGET: ["weird_generic_1", "weird_generic_2"],
            },
            blocking=False,
            context=None,
            target=None,
            return_response=False,
        )
    ])


async def test_not_notify_deliver() -> None:
    context = TestingContext(deliveries={"broker": {CONF_TRANSPORT: TRANSPORT_GENERIC, CONF_ACTION: "mqtt.publish"}})

    uut = GenericTransport(context)
    await context.test_initialize(transport_instances=[uut])
    await uut.initialize()

    await uut.deliver(
        Envelope(
            Delivery("broker", context.delivery_config("broker"), uut),
            Notification(
                context,
                message="hello there",
                title="testing",
                action_data={CONF_DELIVERY: {"broker": {CONF_DATA: {"topic": "testing/123", "payload": "boo"}}}},
            ),
            target=Target(["weird_generic_1", "weird_generic_2"]),
        )
    )
    context.hass.services.async_call.assert_called_with(  # type: ignore
        "mqtt",
        "publish",
        service_data={"topic": "testing/123", "payload": "boo"},
        blocking=False,
        context=None,
        target=None,
        return_response=False,
    )


async def test_e2e_update_input_text(hass) -> None:
    config = {
        "delivery": {"motd": {"transport": "generic", "action": "input_text.set_value"}},
    }
    assert await async_setup_component(hass, "input_text", {"input_text": {"motd": {}}})
    assert await async_setup_component(hass, DOMAIN, {DOMAIN: config})
    hass.states.async_set("sensor.inside_temperature", "15")
    hass.states.async_set("sensor.outside_temperature", "20")
    await hass.async_block_till_done()

    await async_call_from_config(
        hass,
        {
            "service": "notify.supernotify",
            "data": """{
                "message": "Outside is {{states('sensor.outside_temperature')}}C",
                "data": {"delivery": "motd"},
                "target": "input_text.motd"
            }""",
        },
        blocking=True,
    )
    notification = await hass.services.async_call(
        "supernotify", "enquire_last_notification", None, blocking=True, return_response=True
    )
    assert notification is not None
    generic_calls = notification["deliveries"]["motd"][EnvelopeOutcome.SUCCESS][0]["calls"]
    assert len(generic_calls) == 1
    assert generic_calls[0]["domain"] == "input_text"
    assert generic_calls[0]["action"] == "set_value"
    assert generic_calls[0]["action_data"] == {"value": "Outside is 20C"}
    assert generic_calls[0]["target_data"] == {"entity_id": ["input_text.motd"]}


async def test_update_fixed_message(mock_hass) -> None:
    uut = SupernotifyEngine(
        mock_hass,
        deliveries={
            "noticeboard": {
                CONF_TRANSPORT: TRANSPORT_GENERIC,
                CONF_ACTION: "text.set_value",
                CONF_DATA: {"message": "Alert Level 3"},
                CONF_INCLUSION: [INCLUSION_DEFAULT],
            }
        },
    )
    await uut.initialize()
    await uut.async_send_message(message="ignore this")

    uut.context.hass_api._hass.services.async_call.assert_called_once_with(  # type:ignore [union-attr]
        "text",
        "set_value",
        service_data={"message": "Alert Level 3"},
        blocking=False,
        target=None,
        context=ANY,
        return_response=False,
    )


async def test_update_equiv_domain(mock_hass) -> None:
    uut = SupernotifyEngine(
        mock_hass,
        deliveries={
            "noticeboard": {
                CONF_TRANSPORT: TRANSPORT_GENERIC,
                CONF_ACTION: "text.set_value",
                CONF_OPTIONS: {OPTION_GENERIC_DOMAIN_STYLE: "input_text"},
                CONF_INCLUSION: [INCLUSION_DEFAULT],
            }
        },
    )
    await uut.initialize()
    await uut.async_send_message(message="Alert Level 2", target="text.esp_display")

    uut.context.hass_api._hass.services.async_call.assert_called_once_with(  # type:ignore [union-attr]
        "text",
        "set_value",
        service_data={"value": "Alert Level 2"},
        blocking=False,
        target={"entity_id": ["text.esp_display"]},
        context=ANY,
        return_response=False,
    )


def test_prune_fields():
    uut = GenericTransport(Mock())
    sample = {"foo": 123, "bar": 789, "enabled": True}
    conf = {CONF_OPTIONS: {OPTION_DATA_KEYS_INCLUDE_RE: ["f.*"], OPTION_DATA_KEYS_EXCLUDE_RE: ["enabled", ".*oo"]}}
    delivery = Delivery("", conf, uut)
    rules = delivery.options.get(OPTION_DATA_KEYS_SELECT)

    def f(data, config):
        return DataFilter(config).apply(data, prune_empty=True)

    assert f(sample, rules) == {}
    assert f({"fee": 123, "foo": 789}, rules) == {"fee": 123}
    assert f(sample, "f.*") == {"foo": 123}
    assert f(sample, {SELECT_EXCLUDE: ["enabled"]}) == {"foo": 123, "bar": 789}
    assert f({}, {SELECT_INCLUDE: ["f.*"], SELECT_EXCLUDE: ["enabled"]}) == {}

    nested_sample = {
        "message": "hello",
        "title": "Test",
        "data": {"attachment": {"url": "x"}, "push": {"all": True}, "actions": []},
    }

    # sub-filter via non-reserved key: include only 'attachment' within data
    assert f(nested_sample, {"data": {SELECT_INCLUDE: ["attachment"]}}) == {
        "message": "hello",
        "title": "Test",
        "data": {"attachment": {"url": "x"}},
    }

    # top-level include as dict + nested sub-filter
    assert f(nested_sample, {SELECT_INCLUDE: {"message": None, "data": {"push": None}}}) == {
        "message": "hello",
        "data": {"push": {"all": True}},
    }

    # exclude tree: null = exclude key, dict = keep key but recurse
    assert f(nested_sample, {SELECT_EXCLUDE: {"data": {"actions": None, "push": None}}}) == {
        "message": "hello",
        "title": "Test",
        "data": {"attachment": {"url": "x"}},
    }

    # exclude tree combined with top-level include list
    assert f(
        nested_sample,
        {SELECT_INCLUDE: ["message", "data"], SELECT_EXCLUDE: {"data": {"actions": None, "push": None}}},
    ) == {"message": "hello", "data": {"attachment": {"url": "x"}}}

    # multi-level exclude tree; empty sub-mappings are pruned
    deep_sample = {"data": {"media": {"url": "x", "type": "image"}, "push": {}, "actions": []}}
    assert f(deep_sample, {SELECT_EXCLUDE: {"data": {"actions": None, "media": {"url": None}}}}) == {
        "data": {"media": {"type": "image"}}
    }


async def test_slack_notify() -> None:
    ctx = TestingContext(
        deliveries="""
            slack:
                transport: generic
                action: notify.my_slack_service
                options:
                    target_categories: slack
            """,
        recipients="""
            - person: person.my_user
              delivery:
                slack:
                    target:
                        slack: A20H2AN55DX
    """,
        services={"notify": ["my_slack_service"]},
        transport_types=[GenericTransport],
    )

    await ctx.test_initialize()
    uut = Notification(
        ctx, message="test message", action_data={"delivery": {"slack": {"enabled": True}}}, target="person.my_user"
    )
    await uut.initialize()
    await uut.deliver()

    uut.context.hass_api._hass.services.async_call.assert_called_once_with(  # type:ignore [union-attr]
        "notify",
        "my_slack_service",
        service_data={"message": "test message", "target": "A20H2AN55DX"},
        blocking=False,
        target=None,
        context=None,
        return_response=False,
    )


async def test_ntfy_publish() -> None:
    ctx = TestingContext(
        deliveries="""
            ntfy:
                transport: generic
                action: ntfy.publish
                target:
                    - notify.topic_1
                    - notify.topic_2
                    - joe@mctest.org
                    - mary@mctest.org
            """,
        services={"ntfy": [{"action": "publish", "schema": SERVICE_PUBLISH_SCHEMA}]},
        transport_types=[GenericTransport],
    )

    await ctx.test_initialize()
    uut = Notification(
        ctx,
        message="test message",
        action_data={
            "delivery": {"ntfy": {"enabled": True}},
            "data": {"priority": 3, "tags": ["a", "b"], "nonsense": False},
        },
    )
    await uut.initialize()
    await uut.deliver()

    uut.context.hass_api._hass.services.async_call.assert_has_calls(  # type:ignore [union-attr]
        [
            call(
                "ntfy",
                "publish",
                service_data={"message": "test message", "tags": ["a", "b"], "email": "joe@mctest.org"},
                blocking=False,
                target={"entity_id": ["notify.topic_1", "notify.topic_2"]},
                context=None,
                return_response=False,
            ),
            call(
                "ntfy",
                "publish",
                service_data={"message": "test message", "tags": ["a", "b"], "email": "mary@mctest.org"},
                blocking=False,
                target={"entity_id": ["notify.topic_1", "notify.topic_2"]},
                context=None,
                return_response=False,
            ),
        ],
        any_order=True,
    )
    assert uut.context.hass_api._hass.services.async_call.call_count == 2  # type:ignore [union-attr]


async def test_raw() -> None:
    ctx = TestingContext(
        deliveries="""
            disco:
                transport: generic
                action: light.turn_on
                options:
                    raw: true
                target:
                    - light.disco_1
            """,
        services={"light": ["turn_on"]},
        transport_types=[GenericTransport],
    )

    await ctx.test_initialize()
    uut = Notification(ctx, message="test message", action_data={"delivery": "disco", "data": {"strobe_period": 10}})
    await uut.initialize()
    await uut.deliver()

    uut.context.hass_api._hass.services.async_call.assert_called_once_with(  # type:ignore [union-attr]
        "light",
        "turn_on",
        service_data={"message": "test message", "strobe_period": 10, "target": "light.disco_1"},
        blocking=False,
        target=None,
        context=None,
        return_response=False,
    )


async def test_script_turn_on() -> None:
    ctx = TestingContext(
        deliveries="""
            customize:
                transport: generic
                action: script.turn_on
                target: script.dazzle
            """,
        services={"script": [{"action": "turn_on", "schema": SCRIPT_TURN_ONOFF_SCHEMA}]},
        transport_types=[GenericTransport],
    )

    await ctx.test_initialize()
    uut = Notification(
        ctx, message="test message", action_data={"delivery": "customize", "data": {"strobe_period": 10}}
    )
    await uut.initialize()
    await uut.deliver()

    uut.context.hass_api._hass.services.async_call.assert_called_once_with(  # type:ignore [union-attr]
        "script",
        "turn_on",
        service_data={"variables": {"message": "test message", "strobe_period": 10}},
        blocking=False,
        target={"entity_id": ["script.dazzle"]},
        context=None,
        return_response=False,
    )


def test_validate_action_invalid() -> None:
    from unittest.mock import Mock

    uut = GenericTransport(Mock())
    assert uut.validate_action(None) is False
    assert uut.validate_action("no_dot") is False
    assert uut.validate_action("valid.action") is True


async def test_notify_send_message() -> None:
    ctx = TestingContext(
        deliveries="""
            notifier:
                transport: generic
                action: notify.send_message
                target:
                    - notify.my_entity
            """,
        services={"notify": ["send_message"]},
        transport_types=[GenericTransport],
    )

    await ctx.test_initialize()
    uut = Notification(ctx, message="test message", action_data={"delivery": "notifier"})
    await uut.initialize()
    await uut.deliver()

    uut.context.hass_api._hass.services.async_call.assert_called_once_with(  # type:ignore [union-attr]
        "notify",
        "send_message",
        service_data={"message": "test message"},
        blocking=False,
        target={"entity_id": ["notify.my_entity"]},
        context=None,
        return_response=False,
    )


async def test_input_text_with_value() -> None:
    ctx = TestingContext(
        deliveries="""
            display:
                transport: generic
                action: input_text.set_value
                target: input_text.motd
            """,
        services={"input_text": ["set_value"]},
        transport_types=[GenericTransport],
    )

    await ctx.test_initialize()
    uut = Notification(ctx, message="ignored", action_data={"delivery": "display", "data": {"value": "explicit value"}})
    await uut.initialize()
    await uut.deliver()

    uut.context.hass_api._hass.services.async_call.assert_called_once_with(  # type:ignore [union-attr]
        "input_text",
        "set_value",
        service_data={"value": "explicit value"},
        blocking=False,
        target={"entity_id": ["input_text.motd"]},
        context=None,
        return_response=False,
    )


async def test_switch_delivery() -> None:
    ctx = TestingContext(
        deliveries="""
            lights_off:
                transport: generic
                action: switch.turn_off
                target: switch.porch
            """,
        services={"switch": ["turn_off"]},
        transport_types=[GenericTransport],
    )

    await ctx.test_initialize()
    uut = Notification(ctx, message="test", action_data={"delivery": "lights_off"})
    await uut.initialize()
    await uut.deliver()

    uut.context.hass_api._hass.services.async_call.assert_called_once_with(  # type:ignore [union-attr]
        "switch",
        "turn_off",
        service_data={},
        blocking=False,
        target={"entity_id": ["switch.porch"]},
        context=None,
        return_response=False,
    )


async def test_mqtt_without_payload() -> None:
    ctx = TestingContext(
        deliveries="""
            broker:
                transport: generic
                action: mqtt.publish
                data:
                    topic: test/topic
            """,
        services={"mqtt": ["publish"]},
        transport_types=[GenericTransport],
    )

    await ctx.test_initialize()
    uut = Notification(ctx, message="hello mqtt", action_data={"delivery": "broker"})
    await uut.initialize()
    await uut.deliver()

    uut.context.hass_api._hass.services.async_call.assert_called_once_with(  # type:ignore [union-attr]
        "mqtt",
        "publish",
        service_data={"topic": "test/topic", "payload": "hello mqtt"},
        blocking=False,
        target=None,
        context=None,
        return_response=False,
    )


async def test_tts_delivery() -> None:
    ctx = TestingContext(
        deliveries="""
            tts_announce:
                transport: generic
                action: tts.speak
                target:
                    - tts.piper
                    - media_player.kitchen
            """,
        services={"tts": ["speak"]},
        transport_types=[GenericTransport],
    )

    await ctx.test_initialize()
    uut = Notification(ctx, message="hello tts", action_data={"delivery": "tts_announce"})
    await uut.initialize()
    await uut.deliver()

    uut.context.hass_api._hass.services.async_call.assert_called_once_with(  # type:ignore [union-attr]
        "tts",
        "speak",
        service_data={"message": "hello tts", "media_player_entity_id": "media_player.kitchen"},
        blocking=False,
        target={"entity_id": ["tts.piper"]},
        context=None,
        return_response=False,
    )


async def test_siren_delivery() -> None:
    ctx = TestingContext(
        deliveries="""
            alarm:
                transport: generic
                action: siren.turn_on
                target: siren.front_door
            """,
        services={"siren": [{"action": "turn_on", "schema": cv.make_entity_service_schema(TURN_ON_SCHEMA)}]},
        transport_types=[GenericTransport],
    )

    await ctx.test_initialize()
    uut = Notification(
        ctx,
        message="test",
        action_data={"delivery": "alarm", "data": {"tone": "fire", "extra": 123, "image": "piccie.jpg"}},
    )
    await uut.initialize()
    await uut.deliver()

    uut.context.hass_api._hass.services.async_call.assert_called_once_with(  # type:ignore [union-attr]
        "siren",
        "turn_on",
        service_data={"tone": "fire"},
        blocking=False,
        target={"entity_id": ["siren.front_door"]},
        context=None,
        return_response=False,
    )


async def test_rest_command_delivery() -> None:
    ctx = TestingContext(
        deliveries="""
            webhook:
                transport: generic
                action: rest_command.my_api
            """,
        services={"rest_command": ["my_api"]},
        transport_types=[GenericTransport],
    )

    await ctx.test_initialize()
    uut = Notification(ctx, message="test", action_data={"delivery": "webhook", "data": {"param": "value"}})
    await uut.initialize()
    await uut.deliver()

    uut.context.hass_api._hass.services.async_call.assert_called_once_with(  # type:ignore [union-attr]
        "rest_command",
        "my_api",
        service_data={"param": "value"},
        blocking=False,
        target=None,
        context=None,
        return_response=False,
    )


async def test_script_direct_call() -> None:
    ctx = TestingContext(
        deliveries="""
            run:
                transport: generic
                action: script.my_script
            """,
        services={"script": ["my_script"]},
        transport_types=[GenericTransport],
    )

    await ctx.test_initialize()
    uut = Notification(ctx, message="test message", action_data={"delivery": "run"})
    await uut.initialize()
    await uut.deliver()

    uut.context.hass_api._hass.services.async_call.assert_called_once_with(  # type:ignore [union-attr]
        "script",
        "my_script",
        service_data={"message": "test message"},
        blocking=False,
        target=None,
        context=None,
        return_response=False,
    )


async def test_ntfy_with_priority() -> None:
    ctx = TestingContext(
        deliveries="""
            ntfy:
                transport: generic
                action: ntfy.publish
                target: notify.topic_1
            """,
        services={"ntfy": ["publish"]},
        transport_types=[GenericTransport],
    )

    await ctx.test_initialize()
    uut = Notification(
        ctx,
        message="test message",
        action_data={
            "delivery": "ntfy",
            "data": {
                "priority": "high",
                "media": {"snapshot_url": "http://img.url"},
                "actions": [{"action_url": "http://click.url"}],
            },
        },
    )
    await uut.initialize()
    await uut.deliver()

    uut.context.hass_api._hass.services.async_call.assert_called_with(  # type:ignore [union-attr]
        "ntfy",
        "publish",
        service_data={
            "message": "test message",
            "priority": 4,
            "attach": "http://img.url",
            "click": "http://click.url",
        },
        blocking=False,
        context=None,
        target={"entity_id": ["notify.topic_1"]},
        return_response=False,
    )


async def test_ntfy_single_email_single_entity() -> None:
    ctx = TestingContext(
        deliveries="""
            ntfy:
                transport: generic
                action: ntfy.publish
                target:
                    - notify.topic_1
                    - joe@test.org
            """,
        services={"ntfy": ["publish"]},
        transport_types=[GenericTransport],
    )

    await ctx.test_initialize()
    uut = Notification(ctx, message="test message", action_data={"delivery": {"ntfy": {"enabled": True}}})
    await uut.initialize()
    await uut.deliver()

    uut.context.hass_api._hass.services.async_call.assert_called_with(  # type:ignore [union-attr]
        "ntfy",
        "publish",
        service_data={"message": "test message", "email": "joe@test.org", "priority": 3},
        blocking=False,
        target={"entity_id": ["notify.topic_1"]},
        context=None,
        return_response=False,
    )


async def test_ntfy_with_phone() -> None:
    ctx = TestingContext(
        deliveries="""
            ntfy:
                transport: generic
                action: ntfy.publish
            """,
        recipients="""
            - person: person.bob
              phone_number: "+447979123456"
        """,
        services={"ntfy": ["publish"]},
        transport_types=[GenericTransport],
    )

    await ctx.test_initialize()
    uut = Notification(
        ctx,
        message="test message",
        action_data={"delivery": {"ntfy": {"enabled": True}}},
        target=["person.bob", "notify.topic_1"],
    )
    await uut.initialize()
    await uut.deliver()

    uut.context.hass_api._hass.services.async_call.assert_called_with(  # type:ignore [union-attr]
        "ntfy",
        "publish",
        service_data={"message": "test message", "call": "+447979123456", "priority": 3},
        blocking=False,
        target={"entity_id": ["notify.topic_1"]},
        context=None,
        return_response=False,
    )


async def test_notify_events() -> None:
    ctx = TestingContext(
        deliveries="""
            events:
                transport: generic
                action: notify.eventer
                options:
                    handle_as_domain: notify_events
            """,
        services={"notify": [{"action": "eventer"}]},
        transport_types=[GenericTransport],
    )

    await ctx.test_initialize()
    uut = Notification(
        ctx,
        message="test message",
        title="Test Event!",
        action_data={
            "delivery": "events",
            "data": {
                "priority": "high",
                "level": "warning",
                "token": "1234abcd",
                "media": {"snapshot_url": "http://test"},
            },
        },
    )
    await uut.initialize()
    await uut.deliver()

    uut.context.hass_api._hass.services.async_call.assert_called_with(  # type:ignore [union-attr]
        "notify",
        "eventer",
        service_data={
            "message": "test message",
            "data": {
                "title": "Test Event!",
                "priority": "high",
                "level": "warning",
                "token": "1234abcd",
                "images": [{"url": "http://test"}],
            },
        },
        blocking=False,
        target=None,
        context=None,
        return_response=False,
    )


SCHEMA_CASES: dict[str, SchemaCase] = {
    "notify_entity": SchemaCase(GenericTransport, ["notify.pixel_phone"], {"notify.send_message"}),
    "notify_legacy": SchemaCase(
        GenericTransport, ["+447979123456"], {"notify.custom"}, maximal_data={"sender": "Home"}
    ),
    "input_text": SchemaCase(
        GenericTransport, ["input_text.last_alert"], {"input_text.set_value"}, maximal_data={"value": "Porch"}
    ),
    "switch": SchemaCase(GenericTransport, ["switch.buzzer"], {"switch.turn_on"}),
    "mqtt": SchemaCase(
        GenericTransport,
        expected={"mqtt.publish"},
        data={"topic": "alerts/porch"},
        maximal_data={"payload": "on", "qos": 1, "retain": True},
    ),
    "tts": SchemaCase(
        GenericTransport,
        ["tts.home_assistant_cloud", "media_player.kitchen_speakers"],
        {"tts.speak"},
        maximal_data={"language": "en-GB", "cache": False},
    ),
    "ntfy": SchemaCase(
        GenericTransport,
        ["notify.ntfy_alerts", "tester@example.org"],
        {"ntfy.publish"},
        maximal_data={
            "tags": ["warning"],
            "markdown": True,
            "sequence_id": "porch-1",
            "icon": "https://my.home/static/icon.png",
            "click": "https://my.home/cameras/porch",
        },
    ),
    "siren": SchemaCase(
        GenericTransport,
        ["siren.lobby"],
        {"siren.turn_on"},
        maximal_data={"tone": "alarm", "duration": 10, "volume_level": 0.8},
    ),
    "light": SchemaCase(
        GenericTransport,
        ["light.hall"],
        {"light.turn_on"},
        maximal_data={"brightness_pct": 100, "flash": "long", "color_name": "red"},
    ),
    "script": SchemaCase(
        GenericTransport, ["script.alert_call"], {"script.turn_on"}, maximal_data={"variables": {"zone": "porch"}}
    ),
    "rest_command": SchemaCase(GenericTransport, expected={"rest_command.alert"}, maximal_data={"zone": "porch"}),
}


async def assert_generic_schema_usage(hass: HomeAssistant, case: SchemaCase, maximal: bool) -> None:
    (action,) = case.expected
    domain, service = action.split(".", 1)
    # the action is registered with its schema, as Generic prunes the data using that
    registered = {"action": service, "schema": await downstream_schema(hass, domain, service)}
    case = replace(case, delivery={"action": action}, context={"services": {domain: [registered]}})
    await assert_schema_usage(hass, case, maximal)


@sizes
@pytest.mark.parametrize("case", SCHEMA_CASES.values(), ids=SCHEMA_CASES.keys())
async def test_schema_usage(hass: HomeAssistant, case: SchemaCase, maximal: bool) -> None:
    await assert_generic_schema_usage(hass, case, maximal)


def test_validate_action_warns_ntfy_deprecated(caplog: pytest.LogCaptureFixture) -> None:
    from unittest.mock import Mock

    uut = GenericTransport(Mock())
    assert uut.validate_action("ntfy.publish")
    assert "Deprecated use of ntfy.publish" in caplog.text


async def generic_envelope(
    deliveries: str, target: list[str], data: dict | None = None, services: dict | None = None
) -> tuple[GenericTransport, Envelope]:
    ctx = TestingContext(deliveries=deliveries, services=services or {}, transport_types=[GenericTransport])
    await ctx.test_initialize()
    uut = ctx.transport(TRANSPORT_GENERIC)
    assert isinstance(uut, GenericTransport)
    envelope = Envelope(
        Delivery("uut", ctx.delivery_config("uut"), uut),
        Notification(ctx, message="hello there"),
        target=Target(target),
        data=data,
    )
    return uut, envelope


async def test_equiv_domain_keeps_targets_of_handled_domain() -> None:
    """Regression: handle_as_domain dropped entities of the handled-as domain, so the call went out with none"""
    uut, envelope = await generic_envelope(
        """
        uut:
            transport: generic
            action: flashywashy.flash_me_now
            options:
                handle_as_domain: light
        """,
        ["light.kitchen", "flashywashy.porch"],
        data={"flash": "short"},
        services={"flashywashy": ["flash_me_now"]},
    )
    assert await uut.deliver(envelope)
    uut.hass_api._hass.services.async_call.assert_called_once_with(  # type:ignore [union-attr]
        "flashywashy",
        "flash_me_now",
        service_data={"flash": "short"},
        blocking=False,
        target={"entity_id": ["flashywashy.porch", "light.kitchen"]},
        context=None,
        return_response=False,
    )


@pytest.mark.parametrize(
    "action",
    ["switch.turn_on", "light.turn_on", "siren.turn_on", "input_text.set_value", "notify.send_message", "tts.speak"],
)
async def test_no_matching_entities_skipped(action: str) -> None:
    """Regression: an entity-targeted call with no matching entities was made anyway, doing nothing, as a success"""
    domain, service = action.split(".")
    uut, envelope = await generic_envelope(
        f"""
        uut:
            transport: generic
            action: {action}
        """,
        ["joe@test.org"],
        services={domain: [service]},
    )
    assert await uut.deliver(envelope) is False
    assert envelope.skipped == 1
    assert envelope.skip_reason == SuppressionReason.NO_TARGET
    uut.hass_api._hass.services.async_call.assert_not_called()  # type:ignore [union-attr]


async def test_tts_legacy_say_targets_media_players() -> None:
    uut, envelope = await generic_envelope(
        """
        uut:
            transport: generic
            action: tts.cloud_say
        """,
        ["media_player.kitchen"],
        services={"tts": ["cloud_say"]},
    )
    assert await uut.deliver(envelope)
    uut.hass_api._hass.services.async_call.assert_called_once_with(  # type:ignore [union-attr]
        "tts",
        "cloud_say",
        service_data={"message": "hello there"},
        blocking=False,
        target={"entity_id": ["media_player.kitchen"]},
        context=None,
        return_response=False,
    )


async def test_tts_speak_multiple_media_players() -> None:
    uut, envelope = await generic_envelope(
        """
        uut:
            transport: generic
            action: tts.speak
        """,
        ["tts.piper", "media_player.kitchen", "media_player.hall"],
        services={"tts": ["speak"]},
    )
    assert await uut.deliver(envelope)
    assert uut.hass_api._hass.services.async_call.call_args.kwargs["service_data"] == {  # type:ignore [union-attr]
        "message": "hello there",
        "media_player_entity_id": ["media_player.kitchen", "media_player.hall"],
    }


async def test_ntfy_data_keys_select_applies_to_email() -> None:
    """Regression: data_keys_select was applied only after the per-email calls were already built"""
    uut, envelope = await generic_envelope(
        """
        uut:
            transport: generic
            action: ntfy.publish
            options:
                data_keys_select:
                    exclude: [tags]
        """,
        ["notify.topic", "joe@test.org"],
        data={"tags": ["x"]},
        services={"ntfy": ["publish"]},
    )
    assert await uut.deliver(envelope)
    uut.hass_api._hass.services.async_call.assert_called_once_with(  # type:ignore [union-attr]
        "ntfy",
        "publish",
        service_data={"message": "hello there", "priority": 3, "email": "joe@test.org"},
        blocking=False,
        target={"entity_id": ["notify.topic"]},
        context=None,
        return_response=False,
    )


async def test_ntfy_without_topic_skipped() -> None:
    """Regression: ntfy.publish was called without a topic entity, which it requires"""
    uut, envelope = await generic_envelope(
        """
        uut:
            transport: generic
            action: ntfy.publish
        """,
        ["joe@test.org"],
        services={"ntfy": ["publish"]},
    )
    assert await uut.deliver(envelope) is False
    assert envelope.skip_reason == SuppressionReason.NO_TARGET
    uut.hass_api._hass.services.async_call.assert_not_called()  # type:ignore [union-attr]


@pytest.mark.parametrize(
    ("action", "data"),
    [("mqtt.publish", {"topic": "alerts"}), ("script.turn_on", {"variables": {"zone": "porch"}})],
)
async def test_envelope_data_not_changed(action: str, data: dict) -> None:
    """Regression: mqtt added `payload`, and script removed `variables`, from the envelope's own data"""
    domain, service = action.split(".")
    uut, envelope = await generic_envelope(
        f"""
        uut:
            transport: generic
            action: {action}
        """,
        ["script.dazzle"],
        data=data,
        services={domain: [service]},
    )
    before = dict(envelope.data)
    assert await uut.deliver(envelope)
    assert envelope.data == before


def test_validate_action_needs_domain_and_service() -> None:
    uut = GenericTransport(Mock())
    assert uut.validate_action("notify.") is False
    assert uut.validate_action(".foo") is False


@pytest.mark.parametrize(
    ("action", "transport"),
    [
        ("ntfy.publish", "ntfy"),
        ("mqtt.publish", "mqtt"),
        ("tts.speak", "tts"),
        ("tts.cloud_say", "tts"),
    ],
)
def test_validate_action_raises_deprecation_repair(action: str, transport: str) -> None:
    uut = GenericTransport(Mock())
    assert uut.validate_action(action)
    uut.hass_api.raise_issue.assert_called_once_with(  # type:ignore [attr-defined]
        f"generic_{action.replace('.', '_')}_deprecated",
        issue_key="generic_action_deprecated",
        issue_map={"action": action, "transport": transport},
        learn_more_url=f"https://supernotify.rhizomatics.org.uk/transports/{transport}/",
    )


@pytest.mark.parametrize("action", ["notify.custom_chat", "input_text.set_value", "mqtt.dump"])
def test_validate_action_no_repair_where_not_deprecated(action: str) -> None:
    uut = GenericTransport(Mock())
    assert uut.validate_action(action)
    uut.hass_api.raise_issue.assert_not_called()  # type:ignore [attr-defined]


def test_standard_delivery_only_with_transport_action() -> None:
    uut = GenericTransport(Mock())
    assert uut.build_standard_deliveries(Mock()) == {}
    uut.delivery_defaults.action = "notify.custom"
    assert uut.build_standard_deliveries(Mock()) == {"generic": {}}


async def test_notify_events_passes_data_and_native_priority() -> None:
    uut, envelope = await generic_envelope(
        """
        uut:
            transport: generic
            action: notify.eventer
            options:
                handle_as_domain: notify_events
        """,
        [],
        data={"data": {"source": "porch"}},
        services={"notify": ["eventer"]},
    )
    envelope.priority = "highest"
    assert await uut.deliver(envelope)
    assert uut.hass_api._hass.services.async_call.call_args.kwargs["service_data"] == {  # type:ignore [union-attr]
        "message": "hello there",
        "data": {"source": "porch", "priority": "highest"},
    }
