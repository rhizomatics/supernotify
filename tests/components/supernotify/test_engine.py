import logging
from typing import Any, cast
from unittest.mock import ANY, AsyncMock, Mock, patch

import pytest
from homeassistant.components.notify.const import DOMAIN as NOTIFY_DOMAIN
from homeassistant.const import (
    CONF_ACTION,
    CONF_CONDITION,
    CONF_CONDITIONS,
    CONF_ENABLED,
    CONF_ENTITY_ID,
    CONF_STATE,
    CONF_TARGET,
)
from homeassistant.core import Context, HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util

from custom_components.supernotify import DOMAIN
from custom_components.supernotify.const import (
    ATTR_DUPE_POLICY_NONE,
    ATTR_FORCE_RESEND,
    CONF_DATA,
    CONF_DELIVERY,
    CONF_DUPE_POLICY,
    CONF_INCLUSION,
    CONF_OPTIONS,
    CONF_PHONE_NUMBER,
    CONF_PRIORITY,
    CONF_TARGET_REQUIRED,
    CONF_TRANSPORT,
    DELIVERY_SELECTION_EXPLICIT,
    EVENT_NOTIFICATION,
    INCLUSION_BY_SCENARIO,
    INCLUSION_DEFAULT,
    INCLUSION_FALLBACK,
    INCLUSION_FALLBACK_ON_ERROR,
    PRIORITY_CRITICAL,
    TRANSPORT_ALEXA_MEDIA_PLAYER,
    TRANSPORT_CHIME,
    TRANSPORT_EMAIL,
    TRANSPORT_GENERIC,
    TRANSPORT_PERSISTENT,
    TRANSPORT_SMS,
)
from custom_components.supernotify.engine import SupernotifyEngine
from custom_components.supernotify.exceptions import UncategorizedTargetError
from custom_components.supernotify.model import SuppressionReason, TargetRequired
from custom_components.supernotify.notification import Notification
from custom_components.supernotify.notify import SuperNotificationService
from custom_components.supernotify.schema import DELIVERY_SCHEMA, DeliveryOutcome
from tests.components.supernotify.doubles_lib import DummyTransport

DELIVERY: dict[str, dict] = {
    "email": {CONF_TRANSPORT: TRANSPORT_EMAIL, CONF_ACTION: "notify.smtp"},
    "sms": {CONF_TRANSPORT: TRANSPORT_SMS, CONF_ACTION: "notify.sms"},
    "chime": {
        CONF_TRANSPORT: TRANSPORT_CHIME,
        "target": ["switch.bell_1", "script.siren_2"],
        CONF_INCLUSION: [INCLUSION_DEFAULT],
    },
    "alexa_media_player": {
        CONF_TRANSPORT: TRANSPORT_ALEXA_MEDIA_PLAYER,
        CONF_ACTION: "notify.alexa_media_player",
        CONF_INCLUSION: [INCLUSION_DEFAULT],
    },
    "chat": {
        CONF_TRANSPORT: TRANSPORT_GENERIC,
        CONF_ACTION: "notify.my_chat_server",
        CONF_INCLUSION: [INCLUSION_DEFAULT],
    },
    "persistent": {CONF_TRANSPORT: TRANSPORT_PERSISTENT, CONF_INCLUSION: [INCLUSION_BY_SCENARIO]},
    "dummy": {CONF_TRANSPORT: "dummy", CONF_INCLUSION: [INCLUSION_DEFAULT]},
}
SCENARIOS: dict[str, dict] = {
    "scenario1": {CONF_DELIVERY: {"persistent": {}}},
    "scenario2": {CONF_DELIVERY: {"persistent": {}}},
}

RECIPIENTS: list[dict] = [
    {
        "person": "person.new_home_owner",
        "email": "me@tester.net",
        CONF_PHONE_NUMBER: "+2301015050503",
        "mobile_devices": [{"mobile_app_id": "mobile_app_new_iphone"}],
        CONF_DELIVERY: {"dummy": {CONF_DATA: {"emoji_id": 912393}, CONF_TARGET: ["xyz123"]}},
    },
    {
        "person": "person.bidey_in",
        CONF_PHONE_NUMBER: "+4489393013834",
        CONF_DELIVERY: {"dummy": {CONF_TARGET: ["abc789"]}},
    },
]

TRANSPORT_DEFAULTS: dict[str, dict] = {
    TRANSPORT_GENERIC: {
        "delivery_defaults": {CONF_ACTION: "notify.slackity", CONF_ENTITY_ID: ["entity.1", "entity.2"]}
    },
    TRANSPORT_EMAIL: {"delivery_defaults": {CONF_OPTIONS: {"jpeg_opts": {"progressive": True}}}},
    "dummy": {"delivery_defaults": {CONF_TARGET_REQUIRED: False}},
}


async def test_send_message_with_explicit_scenario_delivery(mock_hass: Mock) -> None:
    uut = SupernotifyEngine(
        mock_hass,
        deliveries=DELIVERY,
        scenarios=SCENARIOS,
        recipients=RECIPIENTS,
        transport_configs=TRANSPORT_DEFAULTS,
        dupe_check={CONF_DUPE_POLICY: ATTR_DUPE_POLICY_NONE},
    )
    await uut.initialize()
    await uut.async_send_message(
        title="test_title",
        message="testing 123",
        data={"delivery_selection": DELIVERY_SELECTION_EXPLICIT},
    )
    uut.context.hass_api._hass.services.async_call.assert_not_called()  # type: ignore
    uut.context.hass_api._hass.services.async_call.reset_mock()  # type: ignore

    await uut.async_send_message(
        title="test_title",
        message="testing 123",
        # explicit selection implied by delivery list
        data={"delivery": ["persistent"]},
    )
    # explicit delivery selection overrides everything else
    # no explicit context was supplied, so async_send_message must have synthesized one
    # rather than leaving it None, else this and any subsequent service call in the same
    # notification would be unlinked in the logbook/recorder
    uut.context.hass_api._hass.services.async_call.assert_called_with(  # type: ignore
        "persistent_notification",
        "create",
        service_data={"title": "test_title", "message": "testing 123"},
        blocking=False,
        context=ANY,
        target=None,
        return_response=False,
    )
    assert isinstance(uut.context.hass_api._hass.services.async_call.call_args.kwargs["context"], Context)  # type: ignore
    uut.context.hass_api._hass.services.async_call.reset_mock()  # type: ignore
    await uut.async_send_message(
        title="test_title",
        message="testing 123",
        data={
            "delivery_selection": DELIVERY_SELECTION_EXPLICIT,
            "apply_scenarios": ["scenario1"],
        },
    )
    # scenario switches one delivery on
    uut.context.hass_api._hass.services.async_call.assert_called_with(  # type: ignore
        "persistent_notification",
        "create",
        service_data={"title": "test_title", "message": "testing 123"},
        blocking=False,
        context=ANY,
        target=None,
        return_response=False,
    )


async def test_send_message_propagates_ha_context_to_service_calls(mock_hass: Mock) -> None:
    """A HA Context supplied to async_send_message (e.g. from the calling ServiceCall/entity
    service) should reach the underlying notify service call, so the logbook/trace can chain
    the resulting action back to its trigger."""
    from homeassistant.core import Context

    uut = SupernotifyEngine(
        mock_hass,
        deliveries=DELIVERY,
        recipients=RECIPIENTS,
        transport_configs=TRANSPORT_DEFAULTS,
        dupe_check={CONF_DUPE_POLICY: ATTR_DUPE_POLICY_NONE},
    )
    await uut.initialize()
    caller_context = Context()
    await uut.async_send_message(message="testing 123", data={"delivery": "sms"}, context=caller_context)
    mock_hass.services.async_call.assert_called_with(
        "notify",
        "sms",
        service_data={"message": "testing 123", "target": ["+2301015050503", "+4489393013834"]},
        blocking=False,
        context=caller_context,
        target=None,
        return_response=False,
    )


async def test_send_message_fires_logbook_event_on_callers_context(mock_hass: Mock) -> None:
    uut = SupernotifyEngine(
        mock_hass,
        deliveries=DELIVERY,
        recipients=RECIPIENTS,
        transport_configs=TRANSPORT_DEFAULTS,
        dupe_check={CONF_DUPE_POLICY: ATTR_DUPE_POLICY_NONE},
    )
    await uut.initialize()
    caller_context = Context()
    notification = await uut.async_send_message(
        title="Door open", message="testing 123", data={"delivery": "sms"}, context=caller_context
    )
    assert notification is not None
    mock_hass.bus.async_fire.assert_any_call(
        EVENT_NOTIFICATION,
        {"notification_id": notification.id, "summary": "Door open", "outcome": "success", "deliveries": ["sms"]},
        context=caller_context,
    )


async def test_legacy_notify_service_call_propagates_context(mock_hass: Mock) -> None:
    """notify.supernotify (and notify.<target>) are dispatched by HA core's
    BaseNotificationService._async_notify_message_service, which normally drops the calling
    ServiceCall's Context before invoking async_send_message. SuperNotificationService overrides that
    method so an automation-triggered notify.supernotify call still chains through to the
    downstream mobile_app/etc service call, rather than showing up with no recorded cause."""
    engine = SupernotifyEngine(
        mock_hass,
        deliveries=DELIVERY,
        recipients=RECIPIENTS,
        transport_configs=TRANSPORT_DEFAULTS,
        dupe_check={CONF_DUPE_POLICY: ATTR_DUPE_POLICY_NONE},
    )
    uut = SuperNotificationService(engine)
    await engine.initialize()
    uut.registered_targets = {}
    caller_context = Context()
    call = ServiceCall(
        mock_hass,
        "notify",
        "supernotify",
        data={"message": "testing 123", "data": {"delivery": "sms"}},
        context=caller_context,
    )
    await uut._async_notify_message_service(call)
    mock_hass.services.async_call.assert_called_with(
        "notify",
        "sms",
        service_data={"message": "testing 123", "target": ["+2301015050503", "+4489393013834"]},
        blocking=False,
        context=caller_context,
        target=None,
        return_response=False,
    )


async def test_explicit_delivery_on_action(mock_hass: Mock) -> None:
    uut = SupernotifyEngine(
        mock_hass,
        deliveries=DELIVERY,
        scenarios=SCENARIOS,
        recipients=RECIPIENTS,
        transport_configs=TRANSPORT_DEFAULTS,
        dupe_check={CONF_DUPE_POLICY: ATTR_DUPE_POLICY_NONE},
    )
    await uut.initialize()
    await uut.async_send_message(message="testing 123", data={"delivery": "sms"})
    assert mock_hass.services.async_call.call_count == 1
    # no explicit context supplied, so one was synthesized rather than left None
    mock_hass.services.async_call.assert_called_with(
        "notify",
        "sms",
        service_data={"message": "testing 123", "target": ["+2301015050503", "+4489393013834"]},
        blocking=False,
        context=ANY,
        target=None,
        return_response=False,
    )
    assert isinstance(mock_hass.services.async_call.call_args.kwargs["context"], Context)
    # contra-test
    mock_hass.services.async_call.reset_mock()
    await uut.async_send_message(message="testing 456")
    assert mock_hass.services.async_call.call_count == 6  # SMS + 2 notify + 2 chime + 1 mobile_push


async def test_recipient_delivery_data_override(mock_hass: HomeAssistant) -> None:
    uut = SupernotifyEngine(mock_hass, deliveries=DELIVERY, transport_configs=TRANSPORT_DEFAULTS, recipients=RECIPIENTS)
    dummy = DummyTransport(uut.context)
    uut.context.configure_for_tests(transport_instances=[dummy])
    await uut.initialize()

    # implicit person selection
    assert dummy is not None
    await uut.async_send_message(
        title="test_title",
        message="testing 123",
        data={"delivery_selection": DELIVERY_SELECTION_EXPLICIT, "delivery": {"pigeon": {}, "dummy": {}}},
    )

    assert len(dummy.service.calls) == 2
    assert dummy.service.calls[0].data["emoji_id"] == 912393
    assert "emoji_id" not in dummy.service.calls[1].data

    # explicit person selection
    assert dummy is not None
    await uut.async_send_message(
        title="test_title",
        message="testing 456",
        data={
            "target": "person.new_home_owner",
            "delivery_selection": DELIVERY_SELECTION_EXPLICIT,
            "delivery": {"pigeon": {}, "dummy": {}},
        },
    )

    assert len(dummy.service.calls) == 2
    assert dummy.service.calls[0].data["emoji_id"] == 912393
    assert "emoji_id" not in dummy.service.calls[1].data


async def test_recipient_delivery_target_override(mock_hass: HomeAssistant) -> None:
    uut = SupernotifyEngine(mock_hass, deliveries=DELIVERY, transport_configs=TRANSPORT_DEFAULTS, recipients=RECIPIENTS)
    dummy = DummyTransport(uut.context)
    uut.context.configure_for_tests(transport_instances=[dummy])
    await uut.initialize()

    assert dummy is not None
    await uut.async_send_message(
        message="testing 123",
        data={"delivery": "dummy"},
    )

    assert len(dummy.service.calls) == 2
    # the recipient with their own data for the delivery has it for all their targets, not only the added one
    assert dummy.service.calls[0].data["emoji_id"] == 912393
    assert dummy.service.calls[0].data["_UNKNOWN_"] == ["xyz123"]
    assert dummy.service.calls[0].data["email"] == ["me@tester.net"]
    assert dummy.service.calls[0].data["mobile_app_id"] == ["mobile_app_new_iphone"]
    assert "emoji_id" not in dummy.service.calls[1].data
    assert dummy.service.calls[1].data["_UNKNOWN_"] == ["abc789"]
    assert "email" not in dummy.service.calls[1].data


async def test_uncategorized_target_raises_after_delivery_completes(mock_hass: HomeAssistant) -> None:
    """A target set via `data: {delivery: {<name>: {target: ...}}}` that can't be matched to

    any category is still tracked and raised as `UncategorizedTargetError` - but only after
    delivery has fully completed (the value still reaches `dummy`'s permissive delivery, since
    a transport that declares no categories at all doesn't restrict on category either),
    matching the "one uncategorized target must not block the rest" intent.
    """
    uut = SupernotifyEngine(mock_hass, deliveries=DELIVERY, transport_configs=TRANSPORT_DEFAULTS)
    dummy = DummyTransport(uut.context)
    uut.context.configure_for_tests(transport_instances=[dummy])
    await uut.initialize()

    with pytest.raises(UncategorizedTargetError) as exc_info:
        await uut.async_send_message(
            message="hello",
            data={
                "delivery_selection": DELIVERY_SELECTION_EXPLICIT,
                "delivery": {"dummy": {"target": "not_a_recognisable_target"}},
            },
        )

    assert exc_info.value.translation_key == "uncategorized_target"
    assert exc_info.value.translation_domain == DOMAIN
    assert exc_info.value.translation_placeholders == {
        "delivered_count": "1",
        "uncategorized_count": "1",
        "uncategorized_targets": "not_a_recognisable_target",
        "deliveries": "dummy",
    }
    assert len(dummy.service.calls) == 1


async def test_recipient_can_disable_a_globally_enabled_delivery(mock_hass: HomeAssistant) -> None:
    """A delivery that's enabled for everyone can still be individually opted out of by a
    single recipient - that recipient is omitted, everyone else still gets it.
    """
    recipients = [
        {"person": "person.stays_in", CONF_DELIVERY: {"dummy": {CONF_TARGET: "in"}}},
        {"person": "person.explicitly_in", CONF_DELIVERY: {"dummy": {CONF_ENABLED: True, CONF_TARGET: "explicit"}}},
        {"person": "person.opts_out", CONF_DELIVERY: {"dummy": {CONF_ENABLED: False, CONF_TARGET: "out"}}},
    ]
    uut = SupernotifyEngine(mock_hass, deliveries=DELIVERY, transport_configs=TRANSPORT_DEFAULTS, recipients=recipients)
    dummy = DummyTransport(uut.context)
    uut.context.configure_for_tests(transport_instances=[dummy])
    await uut.initialize()

    await uut.async_send_message(
        message="testing 123",
        data={"delivery": "dummy"},
    )

    assert len(dummy.service.calls) == 1
    assert dummy.service.calls[0].data["_UNKNOWN_"] == ["in", "explicit"]


async def test_default_person_ids_excludes_recipients_who_disabled_the_delivery(mock_hass: HomeAssistant) -> None:
    """default_person_ids (notification.py) must exclude a recipient who's personally disabled
    a delivery from the initial candidate list - otherwise their own base contact info (e.g.
    email) still leaks through via resolve_indirect_targets/Recipient.target(), since that
    method's enabled gate only withholds the delivery-specific override, not the recipient's
    base target. Giving the opted-out recipient a base email (not just a delivery-specific
    target) means this test only passes because of default_person_ids' own filtering - without
    it, their base target has nothing else to strip and the email would leak through."""
    recipients = [
        {"person": "person.stays_in", CONF_DELIVERY: {"dummy": {CONF_TARGET: ["stays_in_target"]}}},
        {
            "person": "person.opts_out",
            "email": "opts_out@example.com",
            CONF_DELIVERY: {"dummy": {CONF_ENABLED: False}},
        },
    ]
    uut = SupernotifyEngine(mock_hass, deliveries=DELIVERY, transport_configs=TRANSPORT_DEFAULTS, recipients=recipients)
    dummy = DummyTransport(uut.context)
    uut.context.configure_for_tests(transport_instances=[dummy])
    await uut.initialize()

    await uut.async_send_message(message="testing 123", data={"delivery": "dummy"})

    assert len(dummy.service.calls) == 1
    assert dummy.service.calls[0].data == {"_UNKNOWN_": ["stays_in_target"]}


async def test_delivery_to_broken_service(mock_hass: HomeAssistant) -> None:
    delivery_config = {"broken": {CONF_TRANSPORT: "dummy"}}
    uut = SupernotifyEngine(
        mock_hass, deliveries=delivery_config, transport_configs=TRANSPORT_DEFAULTS, recipients=RECIPIENTS
    )
    broken = DummyTransport(
        uut.context,
        target_required=TargetRequired.OPTIONAL,
        service_exception=OSError("a self-inflicted error has occurred"),
    )
    uut.context.configure_for_tests(transport_instances=[broken])
    await uut.initialize()

    before = dt_util.utcnow()
    await uut.async_send_message(
        title="test_title",
        message="testing 123",
        data={"delivery_selection": DELIVERY_SELECTION_EXPLICIT, "delivery": "broken"},
    )
    notification = uut.last_notification
    assert notification is not None
    assert len(notification.undelivered_envelopes) == 1
    broken_envelope = notification.undelivered_envelopes[0]
    assert any("OSError" in stack for stack in broken_envelope.delivery_error)  # type:ignore
    assert broken.error_count == 1
    assert broken.last_error_message == "a self-inflicted error has occurred"
    assert broken.last_error_in == "call_action"
    assert broken.last_error_at is not None
    assert broken.last_error_at >= before
    assert broken.last_error_at <= dt_util.utcnow()


async def test_delivery_to_broken_transport(mock_hass: HomeAssistant) -> None:
    delivery_config = {"broken": {CONF_TRANSPORT: "dummy"}}
    uut = SupernotifyEngine(
        mock_hass, deliveries=delivery_config, transport_configs=TRANSPORT_DEFAULTS, recipients=RECIPIENTS
    )
    broken = DummyTransport(
        uut.context,
        target_required=TargetRequired.OPTIONAL,
        transport_exception=ServiceValidationError("a self-inflicted error has occurred"),
    )
    uut.context.configure_for_tests(transport_instances=[broken])
    await uut.initialize()

    before = dt_util.utcnow()
    await uut.async_send_message(
        title="test_title",
        message="testing 123",
        data={"delivery_selection": DELIVERY_SELECTION_EXPLICIT, "delivery": "broken"},
    )
    notification = uut.last_notification
    assert notification is not None
    assert len(notification.undelivered_envelopes) == 1
    broken_envelope = notification.undelivered_envelopes[0]
    assert any("ServiceValidationError" in stack for stack in broken_envelope.delivery_error)  # type:ignore
    assert broken.error_count == 1
    assert broken.last_error_at is not None
    assert broken.last_error_message == "a self-inflicted error has occurred"
    assert broken.last_error_in == "deliver"
    assert broken.last_error_at >= before
    assert broken.last_error_at <= dt_util.utcnow()


async def test_null_delivery(mock_hass: HomeAssistant) -> None:
    uut = SupernotifyEngine(mock_hass)
    await uut.initialize()
    await uut.async_send_message("just a test")
    mock_hass.services.async_call.assert_not_called()  # type: ignore


async def test_fallback_delivery_on_error(mock_hass: HomeAssistant) -> None:
    uut = SupernotifyEngine(
        mock_hass,
        deliveries={
            "generic": {
                CONF_TRANSPORT: TRANSPORT_GENERIC,
                CONF_INCLUSION: [INCLUSION_FALLBACK_ON_ERROR],
                CONF_ACTION: "notify.dummy",
            },
            "failing": {CONF_TRANSPORT: TRANSPORT_GENERIC, CONF_ACTION: "notify.make_fail"},
        },
        transport_configs=TRANSPORT_DEFAULTS,
    )

    def call_service(domain, service, service_data=None, **kwargs: Any):
        if service == "make_fail":
            raise ServiceValidationError("just because")

    mock_hass.services.async_call = AsyncMock(side_effect=call_service)  # type: ignore
    await uut.initialize()
    await uut.async_send_message("just a test", data={"priority": "low", "delivery": "failing"})
    mock_hass.services.async_call.assert_called_with(  # type: ignore
        "notify",
        "dummy",
        service_data={"message": "just a test"},
        blocking=False,
        context=ANY,
        target=None,
        return_response=False,
    )


async def test_fallback_delivery_by_default(mock_hass: HomeAssistant) -> None:
    uut = SupernotifyEngine(
        mock_hass,
        deliveries={
            "generic": {
                CONF_TRANSPORT: TRANSPORT_GENERIC,
                CONF_INCLUSION: [INCLUSION_FALLBACK],
                CONF_ACTION: "notify.dummy",
            },
            "failing": {
                CONF_TRANSPORT: TRANSPORT_GENERIC,
                CONF_ACTION: "notify.make_fail",
                CONF_PRIORITY: PRIORITY_CRITICAL,
            },
        },
        transport_configs=TRANSPORT_DEFAULTS,
    )

    await uut.initialize()
    await uut.async_send_message("just a test", data={"priority": "low", "delivery": "failing"})
    mock_hass.services.async_call.assert_called_with(  # type: ignore
        "notify",
        "dummy",
        service_data={"message": "just a test"},
        blocking=False,
        context=ANY,
        target=None,
        return_response=False,
    )


async def test_dupe_check_suppresses_repeat_message(mock_hass: HomeAssistant) -> None:
    uut = SupernotifyEngine(mock_hass, deliveries=DELIVERY, transport_configs=TRANSPORT_DEFAULTS, recipients=RECIPIENTS)
    dummy = DummyTransport(uut.context)
    uut.context.configure_for_tests(transport_instances=[dummy])
    await uut.initialize()

    await uut.async_send_message(message="door still open!", data={"delivery": "dummy"})
    assert len(dummy.service.calls) == 2

    await uut.async_send_message(message="door still open!", data={"delivery": "dummy"})
    assert len(dummy.service.calls) == 2  # both suppressed as dupes


async def test_force_resend_bypasses_dupe_check(mock_hass: HomeAssistant) -> None:
    uut = SupernotifyEngine(mock_hass, deliveries=DELIVERY, transport_configs=TRANSPORT_DEFAULTS, recipients=RECIPIENTS)
    dummy = DummyTransport(uut.context)
    uut.context.configure_for_tests(transport_instances=[dummy])
    await uut.initialize()

    await uut.async_send_message(message="door still open!", data={"delivery": "dummy"})
    assert len(dummy.service.calls) == 2

    await uut.async_send_message(message="door still open!", data={"delivery": "dummy"})
    assert len(dummy.service.calls) == 2  # duped

    await uut.async_send_message(message="door still open!", data={"delivery": "dummy", ATTR_FORCE_RESEND: True})
    assert len(dummy.service.calls) == 4  # force_resend bypasses dupe check


async def test_dupe_check_allows_retry_after_failed_send(mock_hass: HomeAssistant) -> None:
    """A send that failed isn't remembered, so retrying it straight away isn't a dupe"""
    uut = SupernotifyEngine(mock_hass, deliveries=DELIVERY, transport_configs=TRANSPORT_DEFAULTS, recipients=RECIPIENTS)
    dummy = DummyTransport(uut.context, transport_exception=RuntimeError("service down"))
    uut.context.configure_for_tests(transport_instances=[dummy])
    await uut.initialize()

    await uut.async_send_message(message="door still open!", data={"delivery": "dummy"})
    assert len(dummy.service.calls) == 0

    dummy.transport_exception = None
    await uut.async_send_message(message="door still open!", data={"delivery": "dummy"})
    assert len(dummy.service.calls) == 2


async def test_dupe_outcome_only_when_nothing_sent(mock_hass: HomeAssistant) -> None:
    """A notification partly suppressed as a dupe is still a success for what it did send"""
    uut = SupernotifyEngine(mock_hass, deliveries=DELIVERY, transport_configs=TRANSPORT_DEFAULTS, recipients=RECIPIENTS)
    dummy = DummyTransport(uut.context)
    uut.context.configure_for_tests(transport_instances=[dummy])
    await uut.initialize()

    async def notify(target: list[str] | None = None) -> Notification:
        notification = Notification(uut.context, message="door open", action_data={"delivery": "dummy"}, target=target)
        await notification.initialize()
        await notification.deliver()
        return notification

    assert (await notify()).outcome() == DeliveryOutcome.SUCCESS
    # the owner's envelope was just sent, the new phone's wasn't
    partly = await notify(["mobile_app.extra_phone", "person.new_home_owner"])
    assert partly.delivered == 1
    assert partly.dupe
    assert partly.outcome() == DeliveryOutcome.SUCCESS
    assert (await notify()).outcome() == DeliveryOutcome.DUPE


def _no_delivery_logs(caplog: pytest.LogCaptureFixture) -> list[tuple[int, str]]:
    return [
        (r.levelno, r.getMessage())
        for r in caplog.records
        if "No deliveries made" in r.getMessage() or "Deliveries suppressed" in r.getMessage()
    ]


async def test_nothing_selected_logged_at_info_with_reason(mock_hass: HomeAssistant, caplog) -> None:
    uut = SupernotifyEngine(
        mock_hass,
        deliveries={
            "chat": {
                CONF_TRANSPORT: TRANSPORT_GENERIC,
                CONF_ACTION: "notify.chat",
                CONF_INCLUSION: [INCLUSION_BY_SCENARIO],
            }
        },
        transport_configs=TRANSPORT_DEFAULTS,
    )
    await uut.initialize()

    with caplog.at_level(logging.INFO, logger="custom_components.supernotify.engine"):
        notification = await uut.async_send_message("Alarm now Disarmed")

    assert notification is not None
    expected = (
        f"SUPERNOTIFY Deliveries suppressed for {notification.id}: NO_DELIVERY_SELECTED"
        " (no default delivery had a target for it; the call named none; no scenario was active)"
    )
    assert _no_delivery_logs(caplog) == [(logging.INFO, expected)]


async def test_dupe_logged_at_info(mock_hass: HomeAssistant, caplog) -> None:
    uut = SupernotifyEngine(mock_hass, deliveries=DELIVERY, transport_configs=TRANSPORT_DEFAULTS, recipients=RECIPIENTS)
    dummy = DummyTransport(uut.context)
    uut.context.configure_for_tests(transport_instances=[dummy])
    await uut.initialize()
    await uut.async_send_message(message="door still open!", data={"delivery": "dummy"})

    with caplog.at_level(logging.INFO, logger="custom_components.supernotify.engine"):
        await uut.async_send_message(message="door still open!", data={"delivery": "dummy"})

    assert [level for level, _ in _no_delivery_logs(caplog)] == [logging.INFO]


async def test_unexpected_skip_still_logged_as_warning(mock_hass: HomeAssistant, caplog) -> None:
    uut = SupernotifyEngine(
        mock_hass,
        deliveries={
            "chat": {
                CONF_TRANSPORT: TRANSPORT_GENERIC,
                CONF_ACTION: "notify.chat",
                CONF_TARGET_REQUIRED: "always",
                CONF_INCLUSION: [INCLUSION_BY_SCENARIO],
            }
        },
    )
    await uut.initialize()

    with caplog.at_level(logging.INFO, logger="custom_components.supernotify.engine"):
        notification = await uut.async_send_message("testing", data={"delivery": "chat"})

    assert notification is not None
    assert notification._skip_reasons == [SuppressionReason.NO_TARGET]
    assert [level for level, _ in _no_delivery_logs(caplog)] == [logging.WARNING]


async def test_send_message_with_conditions(hass: HomeAssistant) -> None:
    delivery = {
        CONF_TRANSPORT: TRANSPORT_GENERIC,
        CONF_ACTION: "testing.mock_notification",
        CONF_TARGET_REQUIRED: "never",
        CONF_CONDITIONS: {
            CONF_CONDITION: "or",
            CONF_CONDITIONS: [
                {
                    CONF_CONDITION: "state",
                    CONF_ENTITY_ID: "alarm_control_panel.home_alarm_control",
                    CONF_STATE: ["armed_away", "armed_night"],
                },
                {
                    CONF_CONDITION: "template",
                    "value_template": "{{notification_priority in ['critical', 'high'] and notification_message != 'test'}}",
                },
            ],
        },
    }

    calls_service_data = []

    @callback
    def mock_service_log(call: ServiceCall):
        calls_service_data.append(call.data)

    hass.services.async_register(
        "testing",
        "mock_notification",
        mock_service_log,
    )
    hass.states.async_set("alarm_control_panel.home_alarm_control", "disarmed")
    await hass.async_block_till_done()

    delivery_config = {"testablity": DELIVERY_SCHEMA(delivery)}
    uut = SupernotifyEngine(hass, deliveries=delivery_config, recipients=RECIPIENTS)
    await uut.initialize()

    await uut.async_send_message(title="test_title", message="testing 123")
    await hass.async_block_till_done()
    assert calls_service_data == []
    hass.states.async_set("alarm_control_panel.home_alarm_control", "armed_away")
    await hass.async_block_till_done()

    await uut.async_send_message(
        title="test_title",
        message="testing 123",
        data={"priority": "high", "delivery": {"testablity": {CONF_DATA: {"test": "unit"}}}},
    )
    await hass.async_block_till_done()
    assert calls_service_data == [{"test": "unit", "message": "testing 123", "title": "test_title"}]

    calls_service_data.clear()
    hass.states.async_set("alarm_control_panel.home_alarm_control", "disarmed")
    await uut.async_send_message(
        title="test_title",
        message="test",
        data={"priority": "high", "delivery": {"testablity": {CONF_DATA: {"test": "unit"}}}},
    )
    await hass.async_block_till_done()
    assert calls_service_data == []

    calls_service_data.clear()
    await uut.async_send_message(
        title="test_title",
        message="for real",
        data={"priority": "high", "delivery": {"testablity": {CONF_DATA: {"test": "unit"}}}},
    )
    await hass.async_block_till_done()
    assert calls_service_data == [{"test": "unit", "message": "for real", "title": "test_title"}]


async def test_async_nightly_tasks(mock_hass: Mock) -> None:
    # Lines 692-696: nightly housekeeping runs archive cleanup, snooze purge, media cleanup
    import datetime

    uut = SupernotifyEngine(mock_hass)
    await uut.initialize()
    await uut.async_nightly_tasks(datetime.datetime.now(tz=datetime.UTC))


async def test_enquire_occupancy(mock_hass: Mock) -> None:
    # Lines 633-634: returns dict from people_registry.determine_occupancy
    uut = SupernotifyEngine(mock_hass, recipients=RECIPIENTS)
    await uut.initialize()
    result = await uut.enquire_occupancy()
    assert isinstance(result, dict)


async def test_enquire_scenarios(mock_hass: Mock) -> None:
    # Line 659: returns dict of scenario attributes
    uut = SupernotifyEngine(mock_hass, deliveries=DELIVERY, scenarios=SCENARIOS)
    await uut.initialize()
    result = uut.enquire_scenarios()
    assert "scenario1" in result
    assert "scenario2" in result


async def test_enquire_last_notification_diagnostics_flag(hass: HomeAssistant) -> None:
    """enquire_last_notification only includes the DebugTrace (`debug_trace`, built for every
    notification regardless - see Notification.contents()) when the caller opts in with
    `diagnostics: true`; a bare call gets the pared-down view. Same shape as the `trace` flag
    on enquire_active_scenarios, which this field was modelled on."""

    async def _mock_notification(_call: ServiceCall) -> None:
        return None

    hass.services.async_register("testing", "mock_notification", _mock_notification)
    delivery_config = {
        "testablity": {
            CONF_TRANSPORT: TRANSPORT_GENERIC,
            CONF_ACTION: "testing.mock_notification",
            CONF_TARGET_REQUIRED: "never",
        }
    }
    assert await async_setup_component(hass, DOMAIN, {DOMAIN: {CONF_DELIVERY: delivery_config}})
    await hass.async_block_till_done()

    await hass.services.async_call(NOTIFY_DOMAIN, DOMAIN, {"message": "testing diagnostics"}, blocking=True)
    await hass.async_block_till_done()

    plain = cast(
        "dict[str, Any]",
        await hass.services.async_call(DOMAIN, "enquire_last_notification", None, blocking=True, return_response=True),
    )
    assert "debug_trace" not in plain

    full = cast(
        "dict[str, Any]",
        await hass.services.async_call(
            DOMAIN, "enquire_last_notification", {"diagnostics": True}, blocking=True, return_response=True
        ),
    )
    assert "debug_trace" in full


async def test_send_message_exception_handling(mock_hass: Mock) -> None:
    # Lines 439-445: exception in notification processing is caught
    from unittest.mock import patch

    uut = SupernotifyEngine(mock_hass, deliveries=DELIVERY)
    await uut.initialize()
    with patch("custom_components.supernotify.engine.Notification", side_effect=RuntimeError("boom")):
        await uut.async_send_message("test message")
    assert uut.failures == 1


async def test_on_mobile_app_change_refreshes_recipients_and_purges_snoozes(mock_hass: Mock) -> None:
    uut = SupernotifyEngine(mock_hass, recipients=RECIPIENTS)
    await uut.initialize()
    uut.context.people_registry.refresh_mobile_devices = Mock()  # type: ignore[method-assign]
    uut.context.snoozer.purge_snoozes = Mock()  # type: ignore[method-assign]

    await uut.on_mobile_app_change()

    uut.context.people_registry.refresh_mobile_devices.assert_called_once()
    uut.context.snoozer.purge_snoozes.assert_called_once()


async def test_shutdown_unloads_delivery_conditions(hass: HomeAssistant) -> None:
    """Condition checkers are released on shutdown, as Home Assistant requires of their users"""
    delivery = {
        CONF_TRANSPORT: TRANSPORT_GENERIC,
        CONF_ACTION: "testing.mock_notification",
        CONF_CONDITIONS: {CONF_CONDITION: "template", "value_template": "{{ true }}"},
    }
    uut = SupernotifyEngine(hass, deliveries={"testablity": DELIVERY_SCHEMA(delivery)}, recipients=RECIPIENTS)
    await uut.initialize()
    checker = uut.context.delivery_registry.deliveries["testablity"].conditions
    assert checker is not None
    assert not checker._unloaded

    uut.shutdown()

    assert checker._unloaded
    assert uut.context.delivery_registry.deliveries["testablity"].conditions is None


@pytest.mark.parametrize(
    ("reasons", "missed", "level"),
    [
        ([SuppressionReason.DUPE], 0, logging.INFO),
        # such as the standard notify entity delivery, when the repeat was only for phones
        ([SuppressionReason.DUPE, SuppressionReason.NO_TARGET], 0, logging.INFO),
        ([SuppressionReason.SNOOZED, SuppressionReason.NO_TARGET], 0, logging.INFO),
        # the delivery without a target was asked for
        ([SuppressionReason.DUPE, SuppressionReason.NO_TARGET], 1, logging.WARNING),
        # nobody to notify at all
        ([SuppressionReason.NO_TARGET], 0, logging.WARNING),
        ([SuppressionReason.DUPE, SuppressionReason.UNKNOWN], 0, logging.WARNING),
        ([], 0, logging.WARNING),
    ],
)
async def test_nothing_sent_is_a_warning_only_if_unexpected(
    mock_hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    reasons: list[SuppressionReason],
    missed: int,
    level: int,
) -> None:
    uut = SupernotifyEngine(mock_hass)
    await uut.initialize()

    async def deliver(self: Notification) -> bool:
        self._skip_reasons = list(reasons)
        self.missed = missed
        return False

    with (
        patch.object(Notification, "deliver", deliver),
        caplog.at_level(logging.INFO, logger="custom_components.supernotify.engine"),
    ):
        await uut.async_send_message("door open")
    assert [logged for logged, _ in _no_delivery_logs(caplog)] == [level]
