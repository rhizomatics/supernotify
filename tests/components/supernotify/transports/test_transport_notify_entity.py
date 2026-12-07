from homeassistant.components.notify.const import ATTR_MESSAGE, ATTR_TITLE
from homeassistant.const import ATTR_ENTITY_ID, CONF_ACTION, CONF_NAME, CONF_OPTIONS
from homeassistant.core import HomeAssistant
from pytest_unordered import unordered

from custom_components.supernotify.const import (
    CONF_DATA,
    CONF_DELIVERY,
    CONF_INCLUSION,
    CONF_TRANSPORT,
    INCLUSION_DEFAULT,
    TRANSPORT_GENERIC,
    TRANSPORT_NOTIFY_ENTITY,
)
from custom_components.supernotify.delivery import Delivery
from custom_components.supernotify.envelope import Envelope
from custom_components.supernotify.model import Target
from custom_components.supernotify.notification import Notification
from custom_components.supernotify.options import OPTION_TARGET_CATEGORIES, OPTION_TARGET_SELECT
from custom_components.supernotify.schema import EnvelopeOutcome
from custom_components.supernotify.transports.generic import GenericTransport
from custom_components.supernotify.transports.mobile_push import MobilePushTransport
from custom_components.supernotify.transports.notify_entity import NotifyEntityTransport
from tests.components.supernotify.doubles_lib import service_call
from tests.components.supernotify.hass_setup_lib import MockGroup, TestingContext
from tests.components.supernotify.transports.schema_usage import SchemaCase, assert_schema_usage, sizes


async def test_deliver(mock_hass, unmocked_config) -> None:  # type: ignore
    context = unmocked_config
    delivery_config = {
        "ping": {
            CONF_TRANSPORT: TRANSPORT_NOTIFY_ENTITY,
            CONF_NAME: "teleport",
        }
    }
    uut = NotifyEntityTransport(context)
    await uut.initialize()
    context.configure_for_tests([uut])
    await context.initialize()
    await uut.deliver(
        Envelope(
            Delivery("ping", delivery_config["ping"], uut),
            Notification(
                context,
                message="hello there",
                title="testing",
                action_data={CONF_DELIVERY: {"teleport": {CONF_DATA: {"cuteness": "not_on_this_transport"}}}},
            ),
            target=Target(["notify.pong", "weird_generic_a"]),
        )
    )
    context.hass_api.call_service.assert_called_with(
        "notify",
        "send_message",
        service_data={ATTR_MESSAGE: "hello there", ATTR_TITLE: "testing"},
        target={ATTR_ENTITY_ID: ["notify.pong"]},
        debug=False,
        context=None,
    )


async def test_deliver_no_targets(mock_hass, unmocked_config) -> None:  # type: ignore
    context = unmocked_config
    delivery_config = {
        "ping": {
            CONF_TRANSPORT: TRANSPORT_NOTIFY_ENTITY,
            CONF_NAME: "teleport",
        }
    }
    uut = NotifyEntityTransport(context)
    await uut.initialize()
    context.configure_for_tests([uut])
    await context.initialize()

    assert not await uut.deliver(
        Envelope(
            Delivery("ping", delivery_config["ping"], uut),
            Notification(context, message="hello there"),
            target=Target([]),
        )
    )


async def test_selects_group_targets() -> None:
    # mass-market case: no delivery configured at all, just the auto-standard "notify_entity"
    # delivery every install gets for free once it has any notify.* entity
    context = TestingContext(
        transport_types=[NotifyEntityTransport],
        entities={"group.phones": MockGroup(["notify.phone_1", "switch.not_a_notifier", "notify.phone_2"])},
    )
    await context.test_initialize()

    notification = Notification(
        context, message="hello there", title="testing", target=["group.phones", "notify.phone_2"]
    )
    await notification.initialize()
    await notification.deliver()

    assert len(notification.delivered_envelopes) == 1
    assert notification.delivered_envelopes[0].target.entity_ids == unordered("notify.phone_1", "notify.phone_2")
    context.hass.services.async_call.assert_has_calls([  # type: ignore[attr-defined]
        service_call(
            "notify",
            "send_message",
            service_data={ATTR_MESSAGE: "hello there", ATTR_TITLE: "testing"},
            target={ATTR_ENTITY_ID: unordered("notify.phone_1", "notify.phone_2")},
        )
    ])
    assert context.hass.services.async_call.call_count == 1  # type: ignore[attr-defined]


async def test_doesnt_double_deliver() -> None:
    context = TestingContext(
        viable_transport_types=[GenericTransport, MobilePushTransport, NotifyEntityTransport],
        deliveries={
            "custom": {
                CONF_TRANSPORT: TRANSPORT_GENERIC,
                CONF_ACTION: "notify.custom",
                CONF_OPTIONS: {OPTION_TARGET_CATEGORIES: [ATTR_ENTITY_ID], OPTION_TARGET_SELECT: [r".*(2|3)"]},
                CONF_INCLUSION: [INCLUSION_DEFAULT],
            }
        },
    )

    await context.test_initialize()

    notification = Notification(
        context,
        message="only once please",
        target=["notify.entity_1", "notify.entity_2", "notify.entity_3"],
    )
    await notification.initialize()
    await notification.deliver()
    # mobile_push isn't selected at all - the target has no mobile_app_id for it to claim
    assert list(notification.selected_deliveries) == unordered("custom", "notify_entity")

    assert notification.deliveries.keys() == unordered("custom", "notify_entity")

    custom_envelope = notification.deliveries["custom"][EnvelopeOutcome.SUCCESS][0]  # type: ignore
    assert custom_envelope.delivery_name == "custom"  # type: ignore
    assert custom_envelope.target.entity_ids == ["notify.entity_2", "notify.entity_3"]  # type: ignore

    assert len(notification.deliveries["notify_entity"][EnvelopeOutcome.SUCCESS]) == 1
    assert notification.deliveries["notify_entity"][EnvelopeOutcome.SUCCESS][0].delivery_name == "notify_entity"  # type: ignore
    assert notification.deliveries["notify_entity"][EnvelopeOutcome.SUCCESS][0].target.entity_ids == ["notify.entity_1"]  # type: ignore


@sizes
async def test_schema_usage(hass: HomeAssistant, maximal: bool) -> None:
    case = SchemaCase(
        NotifyEntityTransport,
        ["notify.pixel_phone"],
        {"notify.send_message"},
    )
    await assert_schema_usage(hass, case, maximal)
