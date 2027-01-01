from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from homeassistant.exceptions import HomeAssistantError
from homeassistant.setup import async_setup_component
from homeassistant.util.yaml import parse_yaml

from custom_components.supernotify import DOMAIN
from tests.components.supernotify.ha_testing import MockConfigEntry

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant, ServiceCall

CONFIG = """
supernotify:
  recipients:
    - person: person.joe
      mobile_devices:
        - mobile_app_id: mobile_app_joes_phone
  delivery:
    mobile_push:
      transport: mobile_push
      fallback: speakers
    speakers:
      transport: tts
      inclusion: fallback
      target: media_player.living_room
      target_usage: fixed
    # another delivery every notification usually goes to, which the scenario switches off
    family_chat:
      transport: generic
      action: testing.chat
      target_required: never
      inclusion: default
  scenarios:
    alert:
      alias: Alert
      notify_entity: alert
      delivery:
        mobile_push:
        speakers:
        .*:
          enabled: false
"""


@pytest.mark.parametrize(
    ("action", "push_works", "expected"),
    [
        ("notify.supernotify", True, ["chat", "push"]),
        ("notify.supernotify", False, ["chat", "speak"]),
        ("notify.alert", True, ["push", "speak"]),
        ("notify.alert", False, ["speak"]),
        ("notify.send_message", True, ["push", "speak"]),
        ("notify.send_message", False, ["speak"]),
    ],
)
async def test_alert_notify_target(hass: HomeAssistant, action: str, push_works: bool, expected: list[str]) -> None:
    """https://supernotify.rhizomatics.org.uk/recipes/alert_notify_target/"""
    sent: list[str] = []
    speakers: list[str | list[str]] = []

    async def _push(call: ServiceCall) -> None:
        if not push_works:
            raise HomeAssistantError("push service down")
        sent.append("push")

    async def _speak(call: ServiceCall) -> None:
        sent.append("speak")
        speakers.append(call.data["media_player_entity_id"])

    async def _chat(call: ServiceCall) -> None:
        sent.append("chat")

    MockConfigEntry(domain="mobile_app", data={"device_name": "Joes Phone"}).add_to_hass(hass)
    hass.services.async_register("notify", "mobile_app_joes_phone", _push)
    hass.services.async_register("tts", "speak", _speak)
    hass.services.async_register("testing", "chat", _chat)
    hass.states.async_set("tts.piper", "unknown")
    hass.states.async_set("media_player.living_room", "idle")
    hass.states.async_set("person.joe", "home")
    assert await async_setup_component(hass, DOMAIN, parse_yaml(CONFIG))
    await hass.async_block_till_done()

    data = {"message": "Water leak"}
    if action == "notify.send_message":
        data["entity_id"] = "notify.alert"
    await hass.services.async_call(*action.split(".", 1), data, blocking=True)
    await hass.async_block_till_done()

    assert sorted(sent) == expected
    assert all(s in ("media_player.living_room", ["media_player.living_room"]) for s in speakers)
