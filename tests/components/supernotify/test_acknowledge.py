"""Transport correlation and stateless acknowledgement events."""

from typing import Any

import pytest
import voluptuous as vol
from homeassistant.core import Context, Event, HomeAssistant, ServiceCall, callback
from homeassistant.setup import async_setup_component

from custom_components.supernotify import DOMAIN


async def test_acknowledge(hass: HomeAssistant) -> None:
    calls: dict[str, dict[str, Any]] = {}
    sent: list[Event] = []
    acknowledged: list[Event] = []

    @callback
    def receive(call: ServiceCall) -> None:
        calls[call.service] = dict(call.data)

    @callback
    def record(event: Event) -> None:
        (sent if event.event_type == "supernotify_notification" else acknowledged).append(event)

    hass.bus.async_listen("supernotify_notification", record)
    hass.bus.async_listen("supernotify_acknowledged", record)
    deliveries = {}
    for name in ("first", "second", "ordinary"):
        hass.services.async_register("testing", name, receive)
        deliveries[name] = {
            "transport": "generic",
            "action": f"testing.{name}",
            "target_required": "never",
            "inclusion": ["default"],
            "options": {"raw": True},
            "data": {} if name == "ordinary" else {"notification_id": "{{ notification_id }}"},
        }
    assert await async_setup_component(hass, DOMAIN, {DOMAIN: {"delivery": deliveries}})
    await hass.async_block_till_done()
    engine = hass.config_entries.async_entries(DOMAIN)[0].runtime_data
    context = Context()
    for i in range(2):
        calls.clear()
        result = await hass.services.async_call(
            DOMAIN,
            "notify",
            {"message": "Test", "force_resend": True},
            blocking=True,
            return_response=True,
            context=context,
        )
        await hass.async_block_till_done()
        assert result is not None
        key = result["id"]
        assert sent[i].data["notification_id"] == key
        assert calls["first"] == calls["second"] == {"message": "Test", "notification_id": key}
        assert calls["ordinary"] == {"message": "Test"}
        for envelope in engine.last_notification.delivered_envelopes:
            button = envelope.render_action({"action_template": "ACK_{{ notification_id }}"})
            assert button["action"] == f"ACK_{key}"
        assert len(acknowledged) == i
        payload = {"notification_id": key}
        if i:
            payload.update(person="person.alice", source="mobile_app")
        caller = Context(user_id="alice")
        await hass.services.async_call(DOMAIN, "acknowledge", payload, blocking=True, context=caller)
        await hass.async_block_till_done()
        assert acknowledged[i].data == payload
        assert acknowledged[i].context.user_id == caller.user_id
    assert sent[0].data["notification_id"] != sent[1].data["notification_id"]
    for invalid in ({}, {"notification_id": "bad"}, dict(payload, person="light.test"), dict(payload, user_id="spoof")):
        with pytest.raises(vol.Invalid):
            await hass.services.async_call(DOMAIN, "acknowledge", invalid, blocking=True)
    await hass.async_block_till_done()
    assert len(acknowledged) == len(sent) == 2
