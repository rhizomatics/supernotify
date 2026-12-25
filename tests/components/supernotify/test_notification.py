import logging
import tempfile
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, Mock, patch

import pytest
import voluptuous as vol
from homeassistant.const import CONF_ACTION, CONF_EMAIL, CONF_ENABLED, CONF_TARGET
from homeassistant.core import Context as HAContext
from homeassistant.core import HomeAssistant
from homeassistant.util.ulid import ulid_to_bytes
from pytest_asyncio import fixture
from pytest_unordered import unordered

from custom_components.supernotify.const import (
    ATTR_DELIVERY_SELECTION,
    ATTR_MEDIA_CAMERA_ENTITY_ID,
    ATTR_MEDIA_SNAPSHOT_URL,
    ATTR_PRIORITY,
    ATTR_SCENARIOS_APPLY,
    CONF_DATA,
    CONF_DELIVERY,
    CONF_INCLUSION,
    CONF_MEDIA,
    CONF_MOBILE_APP_ID,
    CONF_MOBILE_DEVICES,
    CONF_OCCUPANCY,
    CONF_OPTIONS,
    CONF_PERSON,
    CONF_PHONE_NUMBER,
    CONF_SELECTION_RANK,
    CONF_TARGET_REQUIRED,
    CONF_TARGET_USAGE,
    CONF_TRANSPORT,
    DELIVERY_SELECTION_EXPLICIT,
    DELIVERY_SELECTION_FIXED,
    DELIVERY_SELECTION_IMPLICIT,
    INCLUSION_DEFAULT,
    TRANSPORT_GENERIC,
    TRANSPORT_SMS,
)
from custom_components.supernotify.delivery import Delivery
from custom_components.supernotify.engine import TRANSPORTS as ALL_TRANSPORT_TYPES
from custom_components.supernotify.envelope import Envelope
from custom_components.supernotify.media_grab import snap_notification_image
from custom_components.supernotify.model import SuppressionReason, Target
from custom_components.supernotify.notification import Notification
from custom_components.supernotify.options import OPTION_TARGET_CATEGORIES
from custom_components.supernotify.people import RecipientNotifyEntity
from custom_components.supernotify.schema import DeliveryOutcome, EnvelopeOutcome, SelectionRank
from custom_components.supernotify.transports.email import EmailTransport
from custom_components.supernotify.transports.generic import GenericTransport
from custom_components.supernotify.transports.mobile_push import MobilePushTransport
from custom_components.supernotify.transports.notify_entity import NotifyEntityTransport
from custom_components.supernotify.transports.sms import SMSTransport
from tests.components.supernotify.hass_setup_lib import TestingContext, first_envelope

DELIVERIES = """
chime:
    transport: chime
    inclusion:
    - default
"""
TRANSPORTS = """
notify_entity:
    enabled: false
mqtt:
    enabled: false
matrix:
    enabled: false
"""
RECIPIENTS = """
    - person: person.joe_mcphee
      email: joe.mcphee@home.mail.net
      phone_number: "+3294924848"
      mobile_devices:
        - mobile_app_id: mobile_app_joe_nokia
    - person: person.jabilee_sokata
      email: jab@sokata.family.net
"""
MOCK_SERVICES: dict[str, list[str] | list[dict[str, Any]]] = {
    "notify": [{"action": "mobile_app_joe_nokia"}, {"action": "send", "module": "homeassistant.components.smtp.notify"}]
}


async def test_simple_create() -> None:
    ctx = TestingContext(
        recipients=RECIPIENTS,
        viable_transport_types=[MobilePushTransport, EmailTransport, NotifyEntityTransport],
        services=MOCK_SERVICES,
    )
    await ctx.test_initialize()
    # a recipient's own notify.* entity isn't set up by TestingContext (that's only wired up
    # by the real notify platform) - fake one on so notify_entity's fallback category has
    # something to match too, alongside joe_mcphee's email/phone/mobile_app_id
    ctx.people_registry.people["person.joe_mcphee"].notify_entity_id = "notify.joe_mcphee"

    uut = Notification(ctx, "testing 123")
    await uut.initialize()
    assert uut.enabled_scenarios == {}
    assert uut.applied_scenario_names == []
    assert uut._target is None
    assert uut.priority == "medium"
    assert uut.delivery_overrides == {}
    assert uut.delivery_selection == DELIVERY_SELECTION_IMPLICIT
    assert list(uut.selected_deliveries) == unordered(["email", "mobile_push", "notify_entity"])


async def test_id_is_a_ulid_in_creation_order() -> None:
    """A ULID, like HA's context ids, so ids are unique without stored state and sort by time,
    to the millisecond - within one millisecond the order is random (RFC 0009)"""
    ctx = TestingContext()
    await ctx.test_initialize()
    ids: list[str] = [Notification(ctx, f"testing {n}").id for n in range(3)]
    for notification_id in ids:
        assert len(notification_id) == 26
        assert ulid_to_bytes(notification_id)
    # the first 10 characters are the millisecond timestamp
    timestamps: list[str] = [notification_id[:10] for notification_id in ids]
    assert timestamps == sorted(timestamps)
    assert len(set(ids)) == 3


async def test_legacy_default_prefixed_delivery_name_resolves_to_current() -> None:
    """Backward compatibility: an old automation referencing 'delivery: DEFAULT_notify_entity'
    (the pre-rename auto-configured name) still resolves to the current 'notify_entity'."""
    ctx = TestingContext()
    await ctx.test_initialize()
    assert "notify_entity" in ctx.delivery_registry.deliveries

    uut = Notification(ctx, "testing 123", action_data={CONF_DELIVERY: "DEFAULT_notify_entity"})
    await uut.initialize()
    assert list(uut.selected_deliveries) == ["notify_entity"]


async def test_explicit_delivery() -> None:
    ctx = TestingContext(
        deliveries=DELIVERIES,
        transports=TRANSPORTS,
        recipients=RECIPIENTS,
        transport_types=ALL_TRANSPORT_TYPES,
        services=MOCK_SERVICES,
    )
    await ctx.test_initialize()

    # string forces explicit selection
    uut = Notification(
        ctx,
        "testing 123",
        action_data={CONF_DELIVERY: "mobile_push"},
    )
    await uut.initialize()
    assert uut.delivery_selection == DELIVERY_SELECTION_EXPLICIT
    assert list(uut.selected_deliveries) == ["mobile_push"]

    # list forces explicit selection
    uut = Notification(
        ctx,
        "testing 123",
        action_data={CONF_DELIVERY: ["mobile_push", "chime"]},
    )
    await uut.initialize()
    assert uut.delivery_selection == DELIVERY_SELECTION_EXPLICIT
    assert list(uut.selected_deliveries) == unordered(["mobile_push", "chime"])

    # dict doesn't force explicit selection
    uut = Notification(
        ctx,
        "testing 123",
        action_data={CONF_DELIVERY: {"mobile_push": {CONF_DATA: {"foo": "bar"}}}},
    )
    await uut.initialize()
    assert uut.delivery_selection == DELIVERY_SELECTION_IMPLICIT
    assert list(uut.selected_deliveries) == unordered(["mobile_push", "email", "chime"])


async def test_channel_specific_message() -> None:
    ctx = TestingContext(
        deliveries=DELIVERIES,
        transports=TRANSPORTS,
        recipients=RECIPIENTS,
        viable_transport_types=[MobilePushTransport, EmailTransport, NotifyEntityTransport],
        services=MOCK_SERVICES,
    )
    await ctx.test_initialize()

    uut = Notification(
        ctx,
        "testing 123",
        action_data={CONF_DELIVERY: {"mobile_push": {CONF_DATA: {"message": "buzz", "title": "HASS"}}}},
    )
    await uut.initialize()
    await uut.deliver()
    mobile_envelope = next(e for e in uut.delivered_envelopes if e.delivery_name == "mobile_push")
    email_envelope = next(e for e in uut.delivered_envelopes if e.delivery_name == "email")

    assert mobile_envelope.message == "buzz"
    assert mobile_envelope.title == "HASS"

    assert email_envelope.message == "testing 123"
    assert email_envelope.title is None


async def test_channel_transport_override() -> None:
    ctx = TestingContext(
        deliveries=DELIVERIES,
        transports=TRANSPORTS,
        recipients=RECIPIENTS,
        viable_transport_types=[MobilePushTransport, EmailTransport, NotifyEntityTransport],
        services=MOCK_SERVICES,
    )
    await ctx.test_initialize()

    uut = Notification(
        ctx,
        "testing 123",
        action_data={CONF_DELIVERY: {"mobile_push": {CONF_DATA: {"message": "buzz", "title": "HASS"}}}},
    )
    await uut.initialize()
    await uut.deliver()
    mobile_envelope = next(e for e in uut.delivered_envelopes if e.delivery_name == "mobile_push")
    email_envelope = next(e for e in uut.delivered_envelopes if e.delivery_name == "email")

    assert mobile_envelope.message == "buzz"
    assert mobile_envelope.title == "HASS"

    assert email_envelope.message == "testing 123"
    assert email_envelope.title is None


async def test_unassigned_targets_reported_in_archive() -> None:
    """A target value with a recognisable shape (phone) that no configured delivery

    declares (plain_email wants email, mobile wants mobile_app_id, chime wants entities/
    device_id) never lands in any envelope - it should show up as `unassigned_targets`
    in the archived contents, grouped by category, distinct from `uncategorized_targets`
    (which is for values with no recognisable shape at all).
    """
    ctx = TestingContext(
        deliveries=DELIVERIES,
        transports=TRANSPORTS,
        recipients=RECIPIENTS,
    )
    await ctx.test_initialize()

    uut = Notification(ctx, "testing 123", target=["+3294924848"])
    await uut.initialize()
    await uut.deliver()

    assert uut.contents()["unassigned_targets"] == {"phone": ["+3294924848"]}


async def test_requested_target_and_unreached_recipient_in_archive() -> None:
    """The target asked for is archived, and a recipient in it that no delivery reached, as
    when their only delivery isn't selected, is listed in `unassigned_targets`"""
    ctx = TestingContext(
        deliveries=DELIVERIES,
        transports=TRANSPORTS,
        recipients=RECIPIENTS,
        viable_transport_types=[MobilePushTransport],
        services=MOCK_SERVICES,
    )
    await ctx.test_initialize()

    uut = Notification(ctx, "testing 123", target=["person.jabilee_sokata", "person.joe_mcphee"])
    await uut.initialize()
    await uut.deliver()

    contents = uut.contents()
    assert contents["target"] == {"person_id": ["person.jabilee_sokata", "person.joe_mcphee"]}
    # joe is reached by his mobile app, jabilee only has an e-mail address, with no e-mail delivery
    assert contents["unassigned_targets"] == {"person_id": ["person.jabilee_sokata"]}


async def test_delivery_skipped_without_envelope_gives_its_reason() -> None:
    """A delivery skipped before any envelope, like one with no target, gives its reason for
    the engine's "No deliveries made" log, rather than leaving it blank"""
    ctx = TestingContext(
        deliveries=DELIVERIES,
        transports=TRANSPORTS,
        recipients=RECIPIENTS,
        viable_transport_types=[MobilePushTransport],
        services=MOCK_SERVICES,
    )
    await ctx.test_initialize()

    # jabilee has no mobile app, only an e-mail address, and mobile_push is asked for, as a scenario might
    uut = Notification(ctx, "testing 123", target=["person.jabilee_sokata"], action_data={"delivery": ["mobile_push"]})
    await uut.initialize()
    await uut.deliver()

    assert uut.delivered == 0
    assert SuppressionReason.NO_TARGET in uut._skip_reasons


NOTHING_SELECTED_DELIVERIES = """
chat:
    transport: generic
    action: notify.chat
    target_required: never
    inclusion: [scenario]
"""
NOTHING_SELECTED_SCENARIOS = """
xmas:
    conditions: "{{ true }}"
    delivery:
        chat:
            enabled:
            data:
                tune: jingle
"""


async def test_nothing_selected_gives_its_reason() -> None:
    """Every delivery only selected by a scenario or by name, and the one active scenario only
    changes a delivery, so nothing is selected - the reason is given, rather than left blank"""
    ctx = TestingContext(
        deliveries=NOTHING_SELECTED_DELIVERIES,
        scenarios=NOTHING_SELECTED_SCENARIOS,
        transport_types=[GenericTransport],
        services={"notify": ["chat"]},
    )
    await ctx.test_initialize()

    uut = Notification(ctx, "Alarm now Disarmed", action_data={ATTR_SCENARIOS_APPLY: ["autoarm-disarmed"]})
    await uut.initialize()
    await uut.deliver()

    assert uut.delivered == 0
    assert uut.outcome() == DeliveryOutcome.NO_DELIVERY
    assert uut._skip_reasons == [SuppressionReason.NO_DELIVERY_SELECTED]
    expected = "no delivery is selected by default; the call named none; active scenarios (xmas) switched none on"
    assert uut.no_delivery_reason == expected
    assert uut.contents()["no_delivery_reason"] == expected


async def test_nothing_selected_still_falls_back() -> None:
    ctx = TestingContext(
        deliveries=NOTHING_SELECTED_DELIVERIES
        + """
backup:
    transport: generic
    action: notify.backup
    target_required: never
    inclusion: [fallback]
""",
        scenarios=NOTHING_SELECTED_SCENARIOS,
        transport_types=[GenericTransport],
        services={"notify": ["chat", "backup"]},
    )
    await ctx.test_initialize()

    uut = Notification(ctx, "Alarm now Disarmed")
    await uut.initialize()
    await uut.deliver()

    assert uut.fallback == 1
    assert list(uut.deliveries) == ["backup"]


async def test_reason_when_selected_deliveries_all_switched_off() -> None:
    ctx = TestingContext(
        deliveries=NOTHING_SELECTED_DELIVERIES,
        transport_types=[GenericTransport],
        services={"notify": ["chat"]},
    )
    await ctx.test_initialize()

    uut = Notification(ctx, "testing", action_data={CONF_DELIVERY: {"chat": {CONF_ENABLED: False}}})
    await uut.initialize()

    assert (
        uut.no_delivery_reason
        == "no delivery is selected by default; the call named none it could use; no scenario was active"
    )

    ctx.delivery_registry.deliveries["chat"].transport.enabled = False
    uut = Notification(ctx, "testing", action_data={CONF_DELIVERY: "chat"})
    await uut.initialize()

    assert uut.no_delivery_reason is not None
    assert uut.no_delivery_reason.startswith("every delivery switched on was switched off")


async def test_no_reason_when_a_delivery_is_selected() -> None:
    ctx = TestingContext(
        deliveries=NOTHING_SELECTED_DELIVERIES,
        transport_types=[GenericTransport],
        services={"notify": ["chat"]},
    )
    await ctx.test_initialize()

    uut = Notification(ctx, "testing", action_data={CONF_DELIVERY: "chat"})
    await uut.initialize()

    assert list(uut.selected_deliveries) == ["chat"]
    assert uut.no_delivery_reason is None
    assert SuppressionReason.NO_DELIVERY_SELECTED not in uut._skip_reasons
    assert "no_delivery_reason" not in uut.contents()


async def test_call_transport_records_delivery_exception() -> None:
    ctx = TestingContext(deliveries=DELIVERIES, transports=TRANSPORTS, transport_types=ALL_TRANSPORT_TYPES)
    await ctx.test_initialize()

    uut = Notification(ctx, "testing 123", action_data={CONF_DELIVERY: "mobile_push"})
    await uut.initialize()
    delivery = ctx.delivery("mobile_push")

    with patch.object(delivery, "evaluate_conditions", side_effect=RuntimeError("boom")):
        await uut.deliver()

    assert "mobile_push" in uut.delivery_exceptions
    assert "boom" in uut.delivery_exceptions["mobile_push"][0]
    assert uut.outcome() == DeliveryOutcome.ERROR


async def test_custom_priority() -> None:
    ctx = TestingContext(deliveries=DELIVERIES, transports=TRANSPORTS, transport_types=ALL_TRANSPORT_TYPES)
    await ctx.test_initialize()

    uut = Notification(ctx, "testing 123", action_data={ATTR_PRIORITY: "most_urgent"})
    await uut.initialize()
    assert uut.priority == "most_urgent"


async def test_bad_priority() -> None:
    ctx = TestingContext(deliveries=DELIVERIES, transports=TRANSPORTS, transport_types=ALL_TRANSPORT_TYPES)
    await ctx.test_initialize()

    with pytest.raises(vol.Invalid):
        Notification(ctx, "testing 123", action_data={ATTR_PRIORITY: {"pri": 9, "desc": "most_urgent"}})


async def test_scenario_delivery_no_change() -> None:
    ctx = TestingContext(
        deliveries=DELIVERIES,
        transports=TRANSPORTS,
        recipients=RECIPIENTS,
        scenarios={"mockery": {}},
        transport_types=ALL_TRANSPORT_TYPES,
        services=MOCK_SERVICES,
    )
    await ctx.test_initialize()

    uut = Notification(ctx, "testing 123", action_data={ATTR_SCENARIOS_APPLY: "mockery"})
    await uut.initialize()
    assert list(uut.selected_deliveries) == unordered("email", "mobile_push", "chime")


async def test_scenario_delivery_disable() -> None:
    ctx = TestingContext(
        deliveries=DELIVERIES,
        transports=TRANSPORTS,
        recipients=RECIPIENTS,
        scenarios={"mockery": {"delivery": {"chime": {"enabled": False}}}},
        services=MOCK_SERVICES,
    )
    await ctx.test_initialize()

    uut = Notification(ctx, "testing 123", action_data={ATTR_SCENARIOS_APPLY: "mockery"})
    await uut.initialize()
    assert list(uut.selected_deliveries) == unordered("email", "mobile_push")


async def test_scenario_delivery_enable() -> None:
    ctx = TestingContext(
        deliveries=DELIVERIES,
        transports=TRANSPORTS,
        recipients=RECIPIENTS,
        scenarios={"mockery": {"delivery": {"chime": {"enabled": True}}}},
        transport_types=ALL_TRANSPORT_TYPES,
        services=MOCK_SERVICES,
    )
    await ctx.test_initialize()
    ctx.delivery_registry.deliveries["chime"].enabled = False

    uut = Notification(ctx, "testing 123", action_data={ATTR_SCENARIOS_APPLY: "mockery"})
    await uut.initialize()
    assert list(uut.selected_deliveries) == unordered("email", "mobile_push", "chime")


async def test_scenario_cannot_enable_delivery_with_disabled_transport() -> None:
    """A scenario can re-enable a delivery that's disabled at the delivery level (see
    test_scenario_delivery_enable above), but it must not be able to bring back a delivery
    whose entire transport is disabled - that's excluded before any envelope is built, rather
    than being selected and only skipped once delivery is attempted."""
    ctx = TestingContext(
        deliveries=DELIVERIES,
        transports=TRANSPORTS,
        recipients=RECIPIENTS,
        scenarios={"mockery": {"delivery": {"chime": {"enabled": True}}}},
        transport_types=ALL_TRANSPORT_TYPES,
        services=MOCK_SERVICES,
    )
    await ctx.test_initialize()
    ctx.delivery_registry.transports["chime"].enabled = False

    uut = Notification(ctx, "testing 123", action_data={ATTR_SCENARIOS_APPLY: "mockery"})
    await uut.initialize()
    assert list(uut.selected_deliveries) == unordered("email", "mobile_push")
    assert uut.debug_trace.delivery_provenance["chime"]["disabled_by"] == ["transport:chime"]

    await uut.deliver()
    assert uut.delivered > 0
    assert uut.missed == 0
    assert uut.outcome() == DeliveryOutcome.SUCCESS


async def test_implicit_delivery_with_no_target_is_not_partial() -> None:
    """An implicit (auto-included, never explicitly asked for by call/scenario/recipient)
    delivery that ends up with nothing to target shouldn't drag the notification's outcome
    down to partial_delivery - it was never actually asked for."""
    ctx = TestingContext(
        services={"custom": ["tweak"]},
        viable_transport_types=[GenericTransport],
        deliveries={
            "reachable": {
                CONF_ACTION: "custom.tweak",
                CONF_TARGET: ["custom.light"],
                CONF_TRANSPORT: "generic",
                CONF_INCLUSION: [INCLUSION_DEFAULT],
            },
            "unreachable": {
                CONF_ACTION: "custom.tweak",
                CONF_TRANSPORT: "generic",
                CONF_TARGET_REQUIRED: "always",
                CONF_INCLUSION: [INCLUSION_DEFAULT],
            },
        },
    )
    await ctx.test_initialize()
    uut = Notification(ctx, "testing 123")
    await uut.initialize()
    assert list(uut.selected_deliveries) == unordered("reachable", "unreachable")

    await uut.deliver()
    assert uut.delivered == 1
    assert uut.skipped == 1
    assert uut.missed == 0
    assert uut.outcome() == DeliveryOutcome.SUCCESS


async def test_explicit_delivery_with_no_target_is_still_partial() -> None:
    """Unlike an implicit delivery (see test_implicit_delivery_with_no_target_is_not_partial
    above), one explicitly asked for by a scenario that then has nothing to target is a real
    partial failure, and should still count as skipped."""
    ctx = TestingContext(
        services={"custom": ["tweak"]},
        viable_transport_types=[GenericTransport],
        deliveries={
            "reachable": {
                CONF_ACTION: "custom.tweak",
                CONF_TARGET: ["custom.light"],
                CONF_TRANSPORT: "generic",
                CONF_INCLUSION: [INCLUSION_DEFAULT],
            },
            "unreachable": {
                CONF_ACTION: "custom.tweak",
                CONF_TRANSPORT: "generic",
                CONF_TARGET_REQUIRED: "always",
            },
        },
        scenarios={"mockery": {"delivery": {"unreachable": {}}}},
    )
    await ctx.test_initialize()
    uut = Notification(ctx, "testing 123", action_data={ATTR_SCENARIOS_APPLY: "mockery"})
    await uut.initialize()
    assert list(uut.selected_deliveries) == unordered("reachable", "unreachable")

    await uut.deliver()
    assert uut.delivered == 1
    assert uut.skipped == 1
    assert uut.missed == 1
    assert uut.outcome() == DeliveryOutcome.PARTIAL_DELIVERY


async def test_occupancy_gates_delivery_with_fixed_target(hass: HomeAssistant) -> None:
    """A delivery with its own fixed target (e.g. a list of Alexa entity IDs, like `announce`
    here) has no recipients for occupancy to narrow - occupancy_permits_delivery(), wired into
    delivery_skip_reason(), is what actually decides whether it goes out at all. A rule-based
    skip like this is never a "miss", explicitly selected or not."""
    from homeassistant.components import person

    ctx = TestingContext(
        homeassistant=hass,
        components={"person": {}},
        services={"custom": ["tweak"]},
        viable_transport_types=[GenericTransport],
        deliveries={
            "announce": {
                CONF_ACTION: "custom.tweak",
                CONF_TARGET: ["custom.speaker"],
                CONF_TRANSPORT: "generic",
                CONF_OCCUPANCY: "any_in",
            }
        },
        recipients=[{CONF_PERSON: "person.joe_mctest"}],
    )
    await ctx.test_initialize()
    await person.async_create_person(hass, "Joe McTest")
    await hass.async_block_till_done()
    hass.states.async_set("person.joe_mctest", "not_home")

    uut = Notification(ctx, "testing 123", action_data={CONF_DELIVERY: "announce"})
    await uut.initialize()
    await uut.deliver()

    assert uut.delivered == 0
    assert uut.missed == 0
    assert uut.deliveries["announce"][EnvelopeOutcome.SKIPPED]["suppression_reason"] == str(SuppressionReason.OCCUPANCY)  # type: ignore

    hass.states.async_set("person.joe_mctest", "home")
    uut2 = Notification(ctx, "testing 123 again", action_data={CONF_DELIVERY: "announce"})
    await uut2.initialize()
    await uut2.deliver()

    assert uut2.delivered == 1


async def test_occupancy_only_in_behaves_like_any_in_for_delivery_gate(hass: HomeAssistant) -> None:
    """only_in narrows *which* recipients within a delivery, but a fixed-target delivery has
    none to narrow - so as a gate for whether the delivery fires at all, only_in and any_in
    are the same test (see test_occupancy_permits_delivery in test_people.py)."""
    from homeassistant.components import person

    ctx = TestingContext(
        homeassistant=hass,
        components={"person": {}},
        services={"custom": ["tweak"]},
        viable_transport_types=[GenericTransport],
        deliveries={
            "announce": {
                CONF_ACTION: "custom.tweak",
                CONF_TARGET: ["custom.speaker"],
                CONF_TRANSPORT: "generic",
                CONF_OCCUPANCY: "only_in",
            }
        },
        recipients=[{CONF_PERSON: "person.joe_mctest"}],
    )
    await ctx.test_initialize()
    await person.async_create_person(hass, "Joe McTest")
    await hass.async_block_till_done()
    hass.states.async_set("person.joe_mctest", "not_home")

    uut = Notification(ctx, "testing 123", action_data={CONF_DELIVERY: "announce"})
    await uut.initialize()
    await uut.deliver()

    assert uut.delivered == 0
    assert uut.deliveries["announce"][EnvelopeOutcome.SKIPPED]["suppression_reason"] == str(SuppressionReason.OCCUPANCY)  # type: ignore


async def test_fixed_delivery_selection_bypasses_occupancy_gate(hass: HomeAssistant) -> None:
    """delivery_selection: fixed is an explicit, no-rules-applied request for exactly this
    delivery - the same bypass priority/delivery_condition already get."""
    from homeassistant.components import person

    ctx = TestingContext(
        homeassistant=hass,
        components={"person": {}},
        services={"custom": ["tweak"]},
        viable_transport_types=[GenericTransport],
        deliveries={
            "announce": {
                CONF_ACTION: "custom.tweak",
                CONF_TARGET: ["custom.speaker"],
                CONF_TRANSPORT: "generic",
                CONF_OCCUPANCY: "any_in",
            }
        },
        recipients=[{CONF_PERSON: "person.joe_mctest"}],
    )
    await ctx.test_initialize()
    await person.async_create_person(hass, "Joe McTest")
    await hass.async_block_till_done()
    hass.states.async_set("person.joe_mctest", "not_home")

    uut = Notification(
        ctx, "testing 123", action_data={CONF_DELIVERY: "announce", ATTR_DELIVERY_SELECTION: DELIVERY_SELECTION_FIXED}
    )
    await uut.initialize()
    await uut.deliver()

    assert uut.delivered == 1


async def test_explicit_list_of_deliveries() -> None:
    ctx = TestingContext(deliveries=DELIVERIES, transports=TRANSPORTS, transport_types=ALL_TRANSPORT_TYPES)
    await ctx.test_initialize()
    uut = Notification(ctx, "testing 123", action_data={CONF_DELIVERY: "mobile_push"})
    await uut.initialize()
    assert list(uut.selected_deliveries) == ["mobile_push"]


async def test_action_data_disable_delivery() -> None:
    ctx = TestingContext(
        deliveries=DELIVERIES,
        transports=TRANSPORTS,
        recipients=RECIPIENTS,
        scenarios={"mockery": {}},
        transport_types=ALL_TRANSPORT_TYPES,
        services=MOCK_SERVICES,
    )
    await ctx.test_initialize()

    uut = Notification(
        ctx,
        "testing 123",
        action_data={"delivery": {"mobile_push": {"enabled": False}}, ATTR_SCENARIOS_APPLY: "mockery"},
    )
    await uut.initialize()
    assert list(uut.selected_deliveries) == unordered("email", "chime")


async def test_generate_targets_from_entities() -> None:
    ctx = TestingContext(
        deliveries={
            "chatty": {
                CONF_ACTION: "custom.tweak",
                CONF_TARGET: ["custom.light_1", "custom.switch_2"],
                CONF_TRANSPORT: "generic",
            }
        }
    )
    await ctx.test_initialize()
    delivery = ctx.delivery("chatty")

    uut = Notification(ctx, "testing 123")

    recipients: list[Target] = uut.generate_targets(delivery)
    assert recipients[0].entity_ids == ["custom.light_1", "custom.switch_2"]


async def test_generate_targets_from_recipients() -> None:
    ctx = TestingContext(
        recipients=[
            {
                CONF_PERSON: "person.new_home_owner",
                CONF_TARGET: ["@foo", "@bar"],
                CONF_DELIVERY: {"chatty": {CONF_TARGET: ["@fee", "@fum"]}},
            }
        ],
        deliveries={
            "chatty": {
                CONF_ACTION: "custom.tweak",
                CONF_TARGET: {"entity_id": ["custom.light_1"], "person_id": ["person.new_home_owner"]},
                CONF_TARGET_USAGE: "merge_delivery",
                CONF_TRANSPORT: "generic",
                CONF_OPTIONS: {OPTION_TARGET_CATEGORIES: ["entity_id", "_UNKNOWN_"]},
            }
        },
    )
    await ctx.test_initialize()
    delivery = ctx.delivery("chatty")

    uut = Notification(ctx, "testing 123")

    recipients: list[Target] = uut.generate_targets(delivery)
    assert recipients[0].entity_ids == ["custom.light_1"]
    assert recipients[0].custom_ids("_UNKNOWN_") == ["@foo", "@bar", "@fee", "@fum"]


async def test_empty_target_list_leaves_only_the_delivery_target() -> None:
    """An explicitly empty target list switches off the default recipients, not the delivery's own target"""
    ctx = TestingContext(
        recipients=[{CONF_PERSON: "person.new_home_owner", CONF_TARGET: ["@foo", "@bar"]}],
        deliveries={
            "chatty": {
                CONF_ACTION: "custom.tweak",
                CONF_TARGET: {"entity_id": ["custom.light_1"]},
                CONF_TRANSPORT: "generic",
                CONF_OPTIONS: {OPTION_TARGET_CATEGORIES: ["entity_id", "_UNKNOWN_"]},
            }
        },
    )
    await ctx.test_initialize()
    delivery = ctx.delivery("chatty")

    by_default: list[Target] = Notification(ctx, "testing 123").generate_targets(delivery)
    assert by_default[0].entity_ids == ["custom.light_1"]
    assert by_default[0].custom_ids("_UNKNOWN_") == ["@foo", "@bar"]

    uut = Notification(ctx, "testing 123", target=[])
    assert uut.all_recipients() == []
    with_none: list[Target] = uut.generate_targets(delivery)
    assert with_none[0].entity_ids == ["custom.light_1"]
    assert with_none[0].custom_ids("_UNKNOWN_") == []


async def test_select_recipient_deliveries() -> None:
    ctx = TestingContext(
        recipients=[
            {
                CONF_PERSON: "person.new_home_owner",
                CONF_EMAIL: "owner@mctest.org",
                CONF_MOBILE_DEVICES: [{CONF_MOBILE_APP_ID: "mobile_app_joephone"}],
                CONF_DELIVERY: {"chatty": {CONF_ENABLED: True}},
            },
            {
                CONF_PERSON: "person.kid_no_3",
                CONF_EMAIL: "kid3@mctest.org",
                CONF_MOBILE_DEVICES: [{CONF_MOBILE_APP_ID: "mobile_app_kidphone"}],
            },
        ],
        deliveries={"chatty": {CONF_TRANSPORT: "email", CONF_ACTION: "notify.smtp", CONF_INCLUSION: ["explicit"]}},
        services={"notify": ["smtp", "mobile_app_kidphone", "mobile_app_joephone"]},
    )
    await ctx.test_initialize()

    uut = Notification(ctx, "testing 123")
    await uut.initialize()
    await uut.deliver()
    assert first_envelope(uut, "mobile_push").target.mobile_app_ids == ["mobile_app_joephone", "mobile_app_kidphone"]
    assert first_envelope(uut, "chatty").target.email == ["owner@mctest.org"]  # type: ignore


async def test_explicit_recipients_only_restricts_people_targets() -> None:
    ctx = TestingContext(
        recipients=[
            {CONF_PERSON: "person.bob", CONF_EMAIL: "bob@test.com"},
            {CONF_PERSON: "person.jane", CONF_EMAIL: "jane@test.com"},
        ],
        deliveries={
            "chatty": {
                CONF_ACTION: "notify.slackity",
                CONF_TARGET: ["chan1", "chan2"],
                CONF_TARGET_USAGE: "merge_always",
                CONF_TRANSPORT: "generic",
                CONF_OPTIONS: {OPTION_TARGET_CATEGORIES: ["entity_id", "_UNKNOWN_"]},
            },
            "mail": {CONF_ACTION: "notify.smtp", CONF_TRANSPORT: "email"},
        },
    )
    await ctx.test_initialize()
    delivery = ctx.delivery("chatty")
    generic = ctx.transport(TRANSPORT_GENERIC)

    uut = Notification(ctx, "testing 123")

    recipients: list[Target] = uut.generate_targets(delivery)
    assert recipients[0].custom_ids("_UNKNOWN_") == ["chan1", "chan2"]
    bundles = uut.generate_envelopes(delivery, recipients)
    assert bundles == [
        Envelope(Delivery("chatty", ctx.delivery_config("chatty"), generic), uut, target=Target(["chan1", "chan2"]))
    ]
    email = EmailTransport(ctx)
    await email.initialize()
    delivery = ctx.delivery("mail")
    recipients = uut.generate_targets(delivery)
    assert recipients[0].email == ["bob@test.com", "jane@test.com"]
    bundles = uut.generate_envelopes(delivery, recipients)
    assert bundles == [
        Envelope(
            Delivery("mail", ctx.delivery_config("mail"), email),
            uut,
            target=Target({"email": ["bob@test.com", "jane@test.com"], "person_id": ["person.bob", "person.jane"]}),
        )
    ]


async def test_build_targets_for_simple_case() -> None:
    ctx = TestingContext()
    await ctx.test_initialize()
    generic = ctx.transport(TRANSPORT_GENERIC, force=True)
    delivery = Delivery("simple", {}, generic)

    uut = Notification(ctx, "testing 123")
    recipients: list[Target] = uut.generate_targets(delivery)
    bundles = uut.generate_envelopes(delivery, recipients)
    assert bundles == [Envelope(Delivery("simple", {}, generic), uut)]


async def test_dict_of_delivery_tuning_does_not_restrict_deliveries() -> None:
    ctx = TestingContext(
        deliveries=DELIVERIES,
        transports=TRANSPORTS,
        recipients=RECIPIENTS,
        transport_types=ALL_TRANSPORT_TYPES,
        services=MOCK_SERVICES,
    )
    await ctx.test_initialize()

    uut = Notification(ctx, "testing 123", action_data={CONF_DELIVERY: {"mobile_push": {}}})
    await uut.initialize()
    assert list(uut.selected_deliveries) == unordered("email", "mobile_push", "chime")


async def test_snapshot_url() -> None:
    ctx = TestingContext(deliveries=DELIVERIES, transports=TRANSPORTS, transport_types=ALL_TRANSPORT_TYPES)
    await ctx.test_initialize()
    uut = Notification(
        ctx,
        "testing 123",
        action_data={CONF_MEDIA: {ATTR_MEDIA_SNAPSHOT_URL: "/my_local_image"}},
    )
    await uut.initialize()
    original_image_path: Path = Path(tempfile.gettempdir()) / "image_a.jpg"
    with patch(
        "custom_components.supernotify.media_grab.snapshot_from_url", return_value=original_image_path
    ) as mock_snapshot:
        retrieved = await snap_notification_image(uut, uut.context)
        assert retrieved == original_image_path
        assert mock_snapshot.called
        mock_snapshot.reset_mock()
        # second call returns cached raw path without re-fetching the URL
        retrieved2 = await snap_notification_image(uut, uut.context)
        assert retrieved2 == original_image_path
        mock_snapshot.assert_not_called()


async def test_camera_entity() -> None:
    ctx = TestingContext(deliveries=DELIVERIES, transports=TRANSPORTS, transport_types=ALL_TRANSPORT_TYPES)
    await ctx.test_initialize()
    uut = Notification(
        ctx,
        "testing 123",
        action_data={CONF_MEDIA: {ATTR_MEDIA_CAMERA_ENTITY_ID: "camera.lobby"}},
    )
    await uut.initialize()
    original_image_path: Path = Path(tempfile.gettempdir()) / "image_b.jpg"
    with patch(
        "custom_components.supernotify.media_grab.snap_camera", return_value=original_image_path
    ) as mock_snap_cam:
        retrieved = await snap_notification_image(uut, uut.context)
        assert retrieved == original_image_path
        assert mock_snap_cam.called
        mock_snap_cam.reset_mock()
        # second call returns cached raw path without re-snapping the camera
        retrieved2 = await snap_notification_image(uut, uut.context)
        assert retrieved2 == original_image_path
        mock_snap_cam.assert_not_called()


async def test_deliver_skips_image_grab_when_no_delivery_uses_camera() -> None:
    """Capturing an image has real overhead (a service call, then polling for the file
    to appear) that must not be paid when no selected delivery would even use it — here
    only chime (no SNAPSHOT_IMAGE feature) is selected, despite camera media being present."""
    ctx = TestingContext(deliveries=DELIVERIES, transports=TRANSPORTS, transport_types=ALL_TRANSPORT_TYPES)
    await ctx.test_initialize()
    uut = Notification(
        ctx,
        "testing 123",
        action_data={
            CONF_DELIVERY: ["chime"],
            CONF_MEDIA: {ATTR_MEDIA_CAMERA_ENTITY_ID: "camera.lobby"},
        },
    )
    await uut.initialize()
    with patch(
        "custom_components.supernotify.notification._snap_notification_image", new_callable=AsyncMock
    ) as mock_snap:
        await uut.deliver()
    mock_snap.assert_not_called()


async def test_deliver_grabs_image_when_a_delivery_uses_camera() -> None:
    """mobile (mobile_push) supports SNAPSHOT_IMAGE, so with camera media present the
    image grab must be kicked off."""
    ctx = TestingContext(
        deliveries=DELIVERIES, transports=TRANSPORTS, transport_types=ALL_TRANSPORT_TYPES, services=MOCK_SERVICES
    )
    await ctx.test_initialize()
    uut = Notification(
        ctx,
        "testing 123",
        action_data={
            CONF_DELIVERY: ["mobile_push"],
            CONF_MEDIA: {ATTR_MEDIA_CAMERA_ENTITY_ID: "camera.lobby"},
        },
    )
    await uut.initialize()
    with patch(
        "custom_components.supernotify.notification._snap_notification_image", new_callable=AsyncMock, return_value=None
    ) as mock_snap:
        await uut.deliver()
    mock_snap.assert_called_once()


async def test_delivery_selection_order() -> None:
    ctx = TestingContext(
        services=MOCK_SERVICES,
        recipients=RECIPIENTS,
        transports={"mqtt": {CONF_ENABLED: False}, "matrix": {CONF_ENABLED: False}},
        deliveries={
            "fallback": {
                CONF_ACTION: "custom.tweak",
                CONF_TARGET: ["custom.light"],
                CONF_TRANSPORT: "generic",
                CONF_SELECTION_RANK: SelectionRank.LAST,
                CONF_INCLUSION: [INCLUSION_DEFAULT],
            },
            "eager": {
                CONF_ACTION: "custom.tweak",
                CONF_TARGET: ["custom.light1"],
                CONF_TRANSPORT: "generic",
                CONF_SELECTION_RANK: SelectionRank.FIRST,
                CONF_INCLUSION: [INCLUSION_DEFAULT],
            },
            "whatever": {
                CONF_ACTION: "custom.tweak",
                CONF_TARGET: ["custom.light2"],
                CONF_TRANSPORT: "generic",
                CONF_SELECTION_RANK: SelectionRank.ANY,
                CONF_INCLUSION: [INCLUSION_DEFAULT],
            },
            "or_whatever": {
                CONF_ACTION: "custom.tweak",
                CONF_TARGET: ["custom.light3"],
                CONF_TRANSPORT: "generic",
                CONF_SELECTION_RANK: SelectionRank.ANY,
                CONF_INCLUSION: [INCLUSION_DEFAULT],
            },
            "implicitly_last": {CONF_TARGET: ["notify.me"], CONF_TRANSPORT: "notify_entity"},
        },
    )
    await ctx.test_initialize()
    # a recipient's own notify.* entity isn't set up by TestingContext - fake one on so the
    # auto-standard notify_entity delivery's fallback category has something to match too
    ctx.people_registry.people["person.joe_mcphee"].notify_entity_id = "notify.joe_mcphee"
    uut = Notification(ctx, "testing 123")
    await uut.initialize()

    assert len(list(uut.selected_deliveries)) == 8
    assert next(iter(uut.selected_deliveries)) == "eager"
    assert list(uut.selected_deliveries)[1:5] == unordered("mobile_push", "whatever", "email", "or_whatever")
    assert list(uut.selected_deliveries)[-3:] == unordered("notify_entity", "fallback", "implicitly_last")
    assert list(uut.selected_deliveries)[-1] == "notify_entity"  # LAST and auto-generated


async def test_convert_notify_entities() -> None:
    ctx = TestingContext(recipients=[{CONF_PERSON: "person.alice"}])
    await ctx.test_initialize()
    ctx.people_registry.people["person.alice"].notify_entity_id = "notify.recipient_alice"
    uut = Notification(ctx, "testing 123")

    converted = uut.convert_notify_entities(["notify.recipient_alice", "media_player.kitchen"])

    assert converted == ["person.alice", "media_player.kitchen"]


async def test_convert_notify_entities_ignores_unrecognized_notify_entities() -> None:
    ctx = TestingContext()
    await ctx.test_initialize()
    uut = Notification(ctx, "testing 123")

    converted = uut.convert_notify_entities(["notify.some_other_integration", "media_player.kitchen"])

    assert converted == ["notify.some_other_integration", "media_player.kitchen"]


async def test_convert_notify_entities_handles_person_entity_in_dict_target() -> None:
    """Reproduces a crash reported from a real supernotify.notify call: a dict-shaped target
    (from Home Assistant's target selector, e.g. {"entity_id": ["person.jey"]}) was passed into
    ensure_list()/`in` checks designed for a flat string/list target, raising TypeError:
    unhashable type: 'dict' once ensure_list() wrapped the whole dict as a single element.

    Fixing just the crash isn't enough though: Home Assistant's target selector always puts a
    picked person entity under `entity_id`, regardless of its domain, but Target()'s dict branch
    treats each key as already resolved to the right category - and its entity_id category
    explicitly excludes the person domain (see Target.is_entity_id) - so an unconverted person
    entity would be silently dropped from targeting rather than raising. It has to be moved to
    `person_id` here, same as it would be if passed as a flat string/list target instead.
    """
    ctx = TestingContext(recipients=[{CONF_PERSON: "person.alice"}])
    await ctx.test_initialize()
    uut = Notification(ctx, "testing 123")

    converted = uut.convert_notify_entities({"entity_id": ["person.alice", "media_player.kitchen"]})

    assert converted == {"entity_id": ["media_player.kitchen"], "person_id": ["person.alice"]}


async def test_convert_notify_entities_resolves_recipient_notify_entity_in_dict_target() -> None:
    """A supernotify.notify target picked as one of supernotify's own notify.recipient_* entities
    resolves to the underlying person, same as the flat string/list case - avoiding a round trip
    back through NotifyEntityTransport's notify.send_message. A genuine other-integration notify
    entity (e.g. notify.some_other_integration) is left in entity_id for that transport to handle."""
    ctx = TestingContext(recipients=[{CONF_PERSON: "person.alice"}])
    await ctx.test_initialize()
    ctx.people_registry.people["person.alice"].notify_entity_id = "notify.recipient_alice"
    uut = Notification(ctx, "testing 123")

    converted = uut.convert_notify_entities({"entity_id": ["notify.recipient_alice", "notify.some_other_integration"]})

    assert converted == {"entity_id": ["notify.some_other_integration"], "person_id": ["person.alice"]}


async def test_envelope_person_ids_are_only_recipients_the_envelope_reaches() -> None:
    """Selecting targets for a delivery keeps person_ids, but each envelope's target only ends up
    with those whose own targets for that delivery are actually in it - not a recipient with
    nothing this delivery can send to (bob has no phone number)."""
    ctx = TestingContext(
        deliveries={"sms": {CONF_TRANSPORT: TRANSPORT_SMS, CONF_ACTION: "notify.smsify"}},
        services={"notify": ["smsify"]},
        recipients=[
            {CONF_PERSON: "person.alice", CONF_PHONE_NUMBER: "+339875000123"},
            {CONF_PERSON: "person.bob"},
            {CONF_PERSON: "person.carol", CONF_PHONE_NUMBER: "+339875000456"},
        ],
        viable_transport_types=[SMSTransport],
    )
    await ctx.test_initialize()
    uut = Notification(ctx, "testing 123", target=["person.alice", "person.bob", "person.carol"])
    await uut.initialize()

    targets = uut.generate_targets(ctx.delivery("sms"))

    assert len(targets) == 1
    assert targets[0].phone == ["+339875000123", "+339875000456"]
    assert targets[0].person_ids == ["person.alice", "person.carol"]


async def test_two_deliveries_of_a_unique_category_transport_each_independently_resolve() -> None:
    """Cross-delivery target dedup (once OPTION_UNIQUE_TARGETS) only ever applies to a
    fallback-category delivery now (see Notification._is_fallback_only()) - two deliveries of a
    unique-category transport like sms each independently resolve the same recipient's phone
    number, since a unique category already proves no other transport could have claimed it."""
    ctx = TestingContext(
        deliveries={
            "sms": {CONF_TRANSPORT: TRANSPORT_SMS, CONF_ACTION: "notify.smsify"},
            "sms2": {CONF_TRANSPORT: TRANSPORT_SMS, CONF_ACTION: "notify.smsify"},
        },
        services={"notify": ["smsify"]},
        recipients=[{CONF_PERSON: "person.alice", CONF_PHONE_NUMBER: "+339875000123"}],
        viable_transport_types=[SMSTransport],
    )
    await ctx.test_initialize()
    uut = Notification(ctx, "testing 123", target=["person.alice"])
    await uut.initialize()

    first = uut.generate_targets(ctx.delivery("sms"))
    second = uut.generate_targets(ctx.delivery("sms2"))

    assert first[0].person_ids == ["person.alice"]
    assert second[0].phone == ["+339875000123"]
    assert second[0].person_ids == ["person.alice"]


async def test_recipient_with_no_resolvable_target_does_not_block_delivery_target_fallback() -> None:
    """person_ids surviving target selection must not count as having found a target - a delivery
    that only falls back to its own configured target when nothing else resolves still has to."""
    ctx = TestingContext(
        deliveries={
            "sms": {
                CONF_TRANSPORT: TRANSPORT_SMS,
                CONF_ACTION: "notify.smsify",
                CONF_TARGET: ["+447700900123"],
                CONF_TARGET_USAGE: "no_delivery",
            }
        },
        services={"notify": ["smsify"]},
        recipients=[{CONF_PERSON: "person.bob"}],
        viable_transport_types=[SMSTransport],
    )
    await ctx.test_initialize()
    uut = Notification(ctx, "testing 123", target=["person.bob"])
    await uut.initialize()

    targets = uut.generate_targets(ctx.delivery("sms"))

    assert len(targets) == 1
    assert targets[0].phone == ["+447700900123"]
    assert targets[0].person_ids == []


@fixture
async def personal_delivery_context() -> TestingContext:
    ctx = TestingContext(
        deliveries={"sms": {CONF_TRANSPORT: TRANSPORT_SMS, CONF_ACTION: "notify.smsify"}},
        services={"notify": ["smsify"]},
        recipients=[
            {CONF_PERSON: "person.alice", CONF_PHONE_NUMBER: "+339875000123"},
            {CONF_PERSON: "person.bob"},
            {CONF_PERSON: "person.carol", CONF_PHONE_NUMBER: "+339875000456"},
        ],
        viable_transport_types=[SMSTransport],
    )
    await ctx.test_initialize()
    for p in ctx._recipients:
        ctx.people_registry.people[p[CONF_PERSON]].notify_entity = Mock(spec=RecipientNotifyEntity)
    return ctx


async def test_record_result_notifies_recipient_notify_entity_on_delivery(
    personal_delivery_context: TestingContext,
) -> None:
    """A successful envelope delivery updates the involved recipient's notify.recipient_<name>
    entity (record_notification()), regardless of what target form got it there - a plain
    person_id, an email/phone/mobile override, or notify.recipient_<name> itself (converted to
    person_id by convert_notify_entities() before delivery). Every Recipient's Target always
    includes its own person_id (Recipient.initialize()), so that's the reliable link back from
    an arbitrary envelope to the Recipient objects it reached."""

    uut = Notification(personal_delivery_context, "testing 123", target=["person.alice"])
    await uut.initialize()
    await uut.deliver()

    personal_delivery_context.people_registry.people[
        "person.alice"
    ].notify_entity.record_notification.assert_called_once()  # type: ignore[attr-defined,union-attr]
    personal_delivery_context.people_registry.people["person.bob"].notify_entity.record_notification.assert_not_called()  # type: ignore[attr-defined,union-attr]
    personal_delivery_context.people_registry.people[
        "person.carol"
    ].notify_entity.record_notification.assert_not_called()  # type: ignore[attr-defined,union-attr]


async def test_record_result_notifies_recipient_notify_entity_once_however_many_deliveries_reach_them() -> None:
    """Each update is a state write on the entity, so a recipient reached by several deliveries
    (here, both SMS and email) is only recorded once for the notification - otherwise the logbook
    fills with identical entries, all at the same moment and under the same context"""
    ctx = TestingContext(
        deliveries={
            "sms": {CONF_TRANSPORT: TRANSPORT_SMS, CONF_ACTION: "notify.smsify"},
            "mail": {CONF_TRANSPORT: "email", CONF_ACTION: "notify.smtp"},
        },
        services={"notify": ["smsify", "smtp"]},
        recipients=[{CONF_PERSON: "person.alice", CONF_PHONE_NUMBER: "+339875000123", CONF_EMAIL: "alice@test.com"}],
        viable_transport_types=[SMSTransport, EmailTransport],
    )
    await ctx.test_initialize()
    notify_entity = Mock(spec=RecipientNotifyEntity)
    ctx.people_registry.people["person.alice"].notify_entity = notify_entity

    uut = Notification(ctx, "testing 123", target=["person.alice"])
    await uut.initialize()
    await uut.deliver()

    assert len(uut.delivered_envelopes) == 2
    notify_entity.record_notification.assert_called_once()


async def test_record_result_passes_calling_context_to_recipient_notify_entity(
    personal_delivery_context: TestingContext,
) -> None:
    """The context of the supernotify.notify call that caused the delivery is handed on, so the
    recipient's notify entity state change can be attributed to it"""
    calling_context = HAContext(user_id="user123")

    uut = Notification(personal_delivery_context, "testing 123", target=["person.alice"], ha_context=calling_context)
    await uut.initialize()
    await uut.deliver()

    personal_delivery_context.people_registry.people[
        "person.alice"
    ].notify_entity.record_notification.assert_called_once_with(  # type: ignore[attr-defined,union-attr]
        calling_context
    )


async def test_record_result_skips_recipients_without_a_notify_entity(
    personal_delivery_context: TestingContext,
) -> None:
    """A recipient with no notify_entity set (e.g. the notify platform hasn't loaded yet, or
    tests building SupernotifyAction directly without a config entry) is silently skipped -
    same tolerant fallback pattern used elsewhere for entity-less operation."""

    personal_delivery_context.people_registry.people["person.alice"].notify_entity = None
    personal_delivery_context.people_registry.people["person.bob"].notify_entity = None
    personal_delivery_context.people_registry.people["person.carol"].notify_entity = None

    uut = Notification(personal_delivery_context, "testing 123")
    await uut.initialize()
    await uut.deliver()


async def test_notification_accepts_dict_shaped_target_without_crashing() -> None:
    ctx = TestingContext(recipients=[{CONF_PERSON: "person.alice"}])
    await ctx.test_initialize()

    uut = Notification(ctx, "a wee test", target={"entity_id": ["person.alice"]})

    assert uut._target is not None
    assert uut._target.person_ids == ["person.alice"]


async def test_contents_omits_unpopulated_exposed_fields() -> None:
    ctx = TestingContext(deliveries=DELIVERIES, transports=TRANSPORTS, transport_types=ALL_TRANSPORT_TYPES)
    await ctx.test_initialize()
    uut = Notification(ctx, "testing 123")
    await uut.initialize()

    contents = uut.contents()

    for key in ("message_html", "spoken_message", "extra_data", "actions"):
        assert key not in contents


async def test_contents_places_populated_exposed_fields_by_preferred_order() -> None:
    ctx = TestingContext(deliveries=DELIVERIES, transports=TRANSPORTS, transport_types=ALL_TRANSPORT_TYPES)
    await ctx.test_initialize()
    uut = Notification(
        ctx, "testing 123", action_data={"spoken_message": "say this", "message_html": "<b>hi</b>", "colour": "red"}
    )
    await uut.initialize()

    keys = list(uut.contents())

    assert keys[keys.index("message") : keys.index("message") + 4] == [
        "message",
        "spoken_message",
        "message_html",
        "priority",
    ]
    assert "extra_data" in keys  # populated but not in preferred_order, so still exposed, after the ordered fields
    assert keys.index("extra_data") > keys.index("priority")


async def test_contents_includes_title_before_message() -> None:
    ctx = TestingContext(deliveries=DELIVERIES, transports=TRANSPORTS, transport_types=ALL_TRANSPORT_TYPES)
    await ctx.test_initialize()
    uut = Notification(ctx, "testing 123", title="Test Title")
    await uut.initialize()

    contents = uut.contents()

    assert contents["title"] == "Test Title"
    keys = list(contents)
    assert keys.index("title") == keys.index("message") - 1


async def test_delivery_provenance_records_each_source() -> None:
    """The trace says which scenario, recipient, default inclusion or the call itself switched each
    delivery on or off - the per-stage delivery_selection lists only have the combined result"""
    ctx = TestingContext(
        recipients=[
            {CONF_PERSON: "person.joe", CONF_EMAIL: "joe@mctest.org", CONF_DELIVERY: {"chatty": {CONF_ENABLED: True}}}
        ],
        deliveries={
            "chime": {CONF_TRANSPORT: "chime", CONF_INCLUSION: ["default"]},
            "chatty": {CONF_TRANSPORT: "email", CONF_ACTION: "notify.smtp", CONF_INCLUSION: ["explicit"]},
        },
        transports=TRANSPORTS,
        scenarios={
            "night": {"delivery": {"chime": {"enabled": False}, "mobile_push": {"enabled": True}}},
            "loud": {"delivery": {"chime": {"enabled": True}}},
        },
        transport_types=ALL_TRANSPORT_TYPES,
        services={"notify": [*MOCK_SERVICES["notify"], {"action": "smtp"}]},  # type: ignore[list-item]
    )
    await ctx.test_initialize()

    uut = Notification(
        ctx,
        "testing 123",
        action_data={ATTR_SCENARIOS_APPLY: ["night", "loud"], "delivery": {"email": {"enabled": False}}, "debug": True},
    )
    await uut.initialize()

    archived = uut.contents()  # a recipient's personal delivery used to break this, DeliveryTargetOverride.as_dict
    assert archived["selected_deliveries"]["chatty"] == {"fixed": ["person.joe"], "include": [], "exclude": []}
    provenance = archived["delivery_provenance"]
    assert provenance["chime"] == {"enabled_by": ["scenario:loud", "default"], "disabled_by": ["scenario:night"]}
    # joe has no mobile_app_id, so mobile_push isn't implicitly default-enabled - only the
    # scenario explicitly asked for it
    assert provenance["mobile_push"] == {"enabled_by": ["scenario:night"]}
    assert provenance["email"] == {"enabled_by": ["default"], "disabled_by": ["call"]}
    assert provenance["chatty"] == {"enabled_by": ["recipient:joe"]}
    # the combined lists are unchanged
    assert "chime" in uut.debug_trace.delivery_selection["scenario_disable_deliveries"]
    assert "chime" not in uut.selected_deliveries
    assert "email" not in uut.selected_deliveries


async def test_delivery_provenance_skips_scenario_disable_of_unselected_delivery() -> None:
    """A wildcard scenario disable only records provenance for deliveries it actually switched off,
    not every delivery it matched that was never going to be selected anyway"""
    ctx = TestingContext(
        deliveries={
            "chime": {CONF_TRANSPORT: "chime", CONF_INCLUSION: ["default"]},
            "chatty": {CONF_TRANSPORT: "email", CONF_ACTION: "notify.smtp", CONF_INCLUSION: ["explicit"]},
        },
        transports=TRANSPORTS,
        scenarios={"quiet": {"delivery": {".*": {"enabled": False}}}},
        transport_types=ALL_TRANSPORT_TYPES,
        services={"notify": [*MOCK_SERVICES["notify"], {"action": "smtp"}]},  # type: ignore[list-item]
    )
    await ctx.test_initialize()

    uut = Notification(ctx, "testing 123", action_data={ATTR_SCENARIOS_APPLY: ["quiet"]})
    await uut.initialize()

    provenance = uut.debug_trace.delivery_provenance
    assert provenance["chime"] == {"enabled_by": ["default"], "disabled_by": ["scenario:quiet"]}
    assert "chatty" not in provenance
    assert "chime" not in uut.selected_deliveries

    # debug keeps the full list
    uut = Notification(ctx, "testing 123", action_data={ATTR_SCENARIOS_APPLY: ["quiet"], "debug": True})
    await uut.initialize()
    assert uut.debug_trace.delivery_provenance["chatty"] == {"disabled_by": ["scenario:quiet"]}


async def test_delivery_provenance_recorded_without_debug() -> None:
    ctx = TestingContext(deliveries=DELIVERIES, transports=TRANSPORTS, transport_types=ALL_TRANSPORT_TYPES)
    await ctx.test_initialize()
    uut = Notification(ctx, "testing 123", action_data={"delivery": {"email": {"enabled": False}}})
    await uut.initialize()
    # minimal archive content, as for a notification without debug and outside the diagnostics outcomes
    minimal = uut.contents(diagnostics=False)
    assert minimal["delivery_provenance"]["email"]["disabled_by"] == ["call"]
    assert "debug_trace" not in minimal


async def test_condition_variables_archived_only_with_diagnostics() -> None:
    ctx = TestingContext(deliveries=DELIVERIES, transports=TRANSPORTS, transport_types=ALL_TRANSPORT_TYPES)
    await ctx.test_initialize()
    uut = Notification(ctx, "testing 123", title="Security")
    await uut.initialize()
    assert "condition_variables" not in uut.contents(diagnostics=False)
    assert uut.contents(diagnostics=True)["condition_variables"]["notification_title"] == "Security"


async def test_unknown_delivery_and_scenario_names_warned_not_fatal(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    """A delivery or scenario name the call gives that isn't configured is still ignored, but now
    logged with the configured names, and kept on the notification for the archive"""
    from homeassistant.core import ServiceCall
    from homeassistant.setup import async_setup_component

    from custom_components.supernotify import DOMAIN

    async def _mock_notification(_call: ServiceCall) -> None:
        return None

    hass.services.async_register("testing", "mock_notification", _mock_notification)
    assert await async_setup_component(
        hass,
        DOMAIN,
        {
            DOMAIN: {
                "delivery": {
                    "chat": {"transport": "generic", "action": "testing.mock_notification", "target_required": "never"}
                },
                "scenarios": {"night": {}},
            }
        },
    )
    await hass.async_block_till_done()
    engine = hass.config_entries.async_entries(DOMAIN)[0].runtime_data

    caplog.set_level(logging.DEBUG)
    notification = await engine.async_send_message(
        "hello",
        data={
            "delivery": ["chat", "fax"],
            "apply_scenarios": ["nite", "night"],
            "constrain_scenarios": ["nite"],
            "require_scenarios": ["night", "nite"],
        },
    )

    assert notification is not None
    unknown = {
        "delivery": ["fax"],
        "require_scenarios": ["nite"],
        "apply_scenarios": ["nite"],
        "constrain_scenarios": ["nite"],
    }
    assert notification.unknown_names == unknown
    assert notification.contents()["unknown_names"] == unknown
    # a caller may name scenarios the user hasn't configured, so only a required one is worth a warning
    levels = {r.args[0]: r.levelno for r in caplog.records if "Ignoring unknown" in r.getMessage()}  # type: ignore[index]
    assert levels == {
        "delivery": logging.WARNING,
        "require_scenarios": logging.WARNING,
        "apply_scenarios": logging.DEBUG,
        "constrain_scenarios": logging.DEBUG,
    }
    assert "Ignoring unknown delivery fax, configured names are:" in caplog.text
    assert "Ignoring unknown apply_scenarios nite, configured names are: night" in caplog.text
    assert "unknown_names" not in (await engine.async_send_message("again", data={"delivery": ["chat"]})).contents()


@pytest.mark.parametrize(("given", "priority"), [("highest", "critical"), ("normal", "medium"), ("lowest", "minimum")])
async def test_priority_synonyms(given: str, priority: str) -> None:
    ctx = TestingContext(deliveries=DELIVERIES, transports=TRANSPORTS, transport_types=ALL_TRANSPORT_TYPES)
    await ctx.test_initialize()

    uut = Notification(ctx, "testing 123", action_data={ATTR_PRIORITY: given})
    await uut.initialize()
    assert uut.priority == priority


async def _footers(
    recipient_delivery: dict[str, Any],
    scenario_delivery: dict[str, Any] | None = None,
    call_data: dict[str, Any] | None = None,
) -> dict[str, str | None]:
    """The footer each address is sent, where the delivery has one of its own, and Alice may have hers"""
    ctx = TestingContext(
        deliveries={
            "mail": {CONF_TRANSPORT: "email", CONF_ACTION: "notify.smtp", CONF_DATA: {"footer": "delivery"}},
        },
        scenarios={"night": {CONF_DELIVERY: {"mail": scenario_delivery}}} if scenario_delivery else {},
        recipients=[
            {CONF_PERSON: "person.alice", CONF_EMAIL: "alice@mctest.org", CONF_DELIVERY: {"mail": recipient_delivery}},
            {CONF_PERSON: "person.bob", CONF_EMAIL: "bob@mctest.org"},
        ],
    )
    await ctx.test_initialize()
    action_data: dict[str, Any] = {ATTR_SCENARIOS_APPLY: "night"} if scenario_delivery else {}
    if call_data:
        action_data[CONF_DELIVERY] = {"mail": {CONF_DATA: call_data}}
    uut = Notification(ctx, "testing 123", action_data=action_data)
    await uut.initialize()
    delivery = ctx.delivery("mail")
    result: dict[str, str | None] = {}
    for envelope in uut.generate_envelopes(delivery, uut.generate_targets(delivery)):
        for email in envelope.target.email:
            assert email not in result, "sent twice"
            result[email] = envelope.data.get("footer")
    return result


async def test_recipient_data_applies_without_a_target_of_its_own() -> None:
    assert await _footers({CONF_DATA: {"footer": "alice"}}) == {
        "alice@mctest.org": "alice",
        "bob@mctest.org": "delivery",
    }


async def test_recipient_data_applies_to_all_their_targets() -> None:
    assert await _footers({CONF_DATA: {"footer": "alice"}, CONF_TARGET: "assistant@mctest.org"}) == {
        "alice@mctest.org": "alice",
        "assistant@mctest.org": "alice",
        "bob@mctest.org": "delivery",
    }


async def test_recipient_data_wins_over_scenario_data() -> None:
    assert await _footers({CONF_DATA: {"footer": "alice"}}, scenario_delivery={CONF_DATA: {"footer": "night"}}) == {
        "alice@mctest.org": "alice",
        "bob@mctest.org": "night",
    }


async def test_recipient_data_keeps_what_only_the_scenario_sets() -> None:
    assert await _footers({CONF_DATA: {"other": "alice"}}, scenario_delivery={CONF_DATA: {"footer": "night"}}) == {
        "alice@mctest.org": "night",
        "bob@mctest.org": "night",
    }


async def test_action_data_wins_over_recipient_data() -> None:
    assert await _footers(
        {CONF_DATA: {"footer": "alice"}},
        scenario_delivery={CONF_DATA: {"footer": "night"}},
        call_data={"footer": "call"},
    ) == {"alice@mctest.org": "call", "bob@mctest.org": "call"}


async def test_scenario_data_with_a_target_still_wins_over_delivery_data() -> None:
    assert await _footers({}, scenario_delivery={CONF_DATA: {"footer": "night"}, CONF_TARGET: "guard@mctest.org"}) == {
        "alice@mctest.org": "night",
        "bob@mctest.org": "night",
        "guard@mctest.org": "night",
    }


async def test_recipient_data_adds_no_envelope_where_nothing_to_deliver_to() -> None:
    """The recipient has data for the delivery, but no address it can use"""
    ctx = TestingContext(
        deliveries={"mail": {CONF_TRANSPORT: "email", CONF_ACTION: "notify.smtp"}},
        recipients=[
            {
                CONF_PERSON: "person.alice",
                CONF_PHONE_NUMBER: "+447911123456",
                CONF_DELIVERY: {"mail": {CONF_DATA: {"footer": "alice"}}},
            },
            {CONF_PERSON: "person.bob", CONF_EMAIL: "bob@mctest.org"},
        ],
    )
    await ctx.test_initialize()
    uut = Notification(ctx, "testing 123")
    await uut.initialize()

    targets = uut.generate_targets(ctx.delivery("mail"))

    assert [t.email for t in targets] == [["bob@mctest.org"]]
