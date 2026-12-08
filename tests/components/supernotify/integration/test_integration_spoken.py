"""End to end flows through the tts, media and alexa_media_player transports, on a real Home Assistant"""

from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, patch

from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from tests.components.supernotify.ha_testing import MockConfigEntry

from .framework import House

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant, ServiceCall

CONFIG = """
delivery:
  speak:
    transport: tts
  speak_legacy:
    transport: tts
    action: tts.cloud_say
  show:
    transport: media
  echo:
    transport: alexa_media_player
    action: notify.alexa_media
"""

STUB_ACTIONS = [
    "tts.speak",
    "tts.cloud_say",
    "media_player.play_media",
    "media_player.volume_set",
    "media_player.media_pause",
    "media_player.media_play",
    "notify.alexa_media",
]


async def spoken_house(hass: HomeAssistant) -> House:
    # no Nabu Casa `tts.home_assistant_cloud`, so the tts transport has to find its own entity
    hass.states.async_set("tts.piper", "unknown")
    hass.states.async_set("media_player.kitchen", "idle")
    echo = er.async_get(hass).async_get_or_create("media_player", "alexa_media", "echo_id", suggested_object_id="echo")
    hass.states.async_set(echo.entity_id, "playing", {"volume_level": 0.3})
    # registered ahead of setup, so the transports are viable - House replaces them with recording stubs
    for action in STUB_ACTIONS:
        domain, service = action.split(".", 1)
        hass.services.async_register(domain, service, AsyncMock())
    house = House(
        users={"Bob": "bob"},
        android_apps={"bob_phone": "Bob"},
        cameras={"porch": None},
        config=CONFIG,
        stub_actions=STUB_ACTIONS,
    )
    await house.setup(hass)
    return house


def calls(house: House, domain: str, service: str) -> list[ServiceCall]:
    return [c for c in house.service_calls.get(domain, []) if c.service == service]


async def test_tts_speaks_on_media_player_and_android_app(hass: HomeAssistant) -> None:
    house = await spoken_house(hass)
    try:
        await house.call("""
            message: Dinner is ready
            delivery: speak
            target:
              - media_player.kitchen
              - mobile_app_bob_phone
            data:
              media_stream: alarm_stream
        """)
        (speak,) = calls(house, "tts", "speak")
        assert speak.data == {
            "message": "Dinner is ready",
            "media_player_entity_id": "media_player.kitchen",
            "entity_id": "tts.piper",
        }
        (android,) = calls(house, "notify", "mobile_app_bob_phone")
        assert android.data == {
            "message": "TTS",
            "data": {"tts_text": "Dinner is ready", "media_stream": "alarm_stream"},
        }
    finally:
        house.cleanup()


async def test_tts_legacy_say_action_targets_media_players(hass: HomeAssistant) -> None:
    house = await spoken_house(hass)
    try:
        await house.call("""
            message: Dinner is ready
            delivery: speak_legacy
            target: media_player.kitchen
        """)
        (say,) = calls(house, "tts", "cloud_say")
        assert say.data == {"message": "Dinner is ready", "entity_id": ["media_player.kitchen"]}
    finally:
        house.cleanup()


async def test_media_shows_camera_image(hass: HomeAssistant) -> None:
    house = await spoken_house(hass)
    try:
        await house.call("""
            message: ""
            delivery: show
            target: media_player.kitchen
            media:
              camera_entity_id: camera.porch
        """)
        (play,) = calls(house, "media_player", "play_media")
        assert play.data["entity_id"] == ["media_player.kitchen"]
        assert play.data["media"]["media_content_type"] == "image"
        image_url: str = play.data["media"]["media_content_id"]
        assert image_url.startswith("http")
        entry = hass.config_entries.async_entries("supernotify")[0]
        image_path = image_url.split(entry.runtime_data.context.media_storage.media_url_prefix, 1)[1]
        assert house._camera_for_image(await house.image_bytes(image_path)) == "camera.porch"
    finally:
        house.cleanup()


async def test_alexa_media_player_volume_from_template_set_and_restored(hass: HomeAssistant) -> None:
    house = await spoken_house(hass)
    try:
        # a template in the call itself, rather than the configuration, is only rendered where that's switched on
        entry = hass.config_entries.async_entries("supernotify")[0]
        hass.config_entries.async_update_entry(entry, data={**entry.data, "caller_templates": True})
        await hass.async_block_till_done()
        # no waiting for the speech to finish or music to resume, without changing the clock for all of HA
        with (
            patch("custom_components.supernotify.transports.alexa_media_player._estimate_tts_duration", return_value=0),
            patch("custom_components.supernotify.transports.alexa_media_player._MUSIC_RESUME_DELAY", 0),
        ):
            await house.call("""
                message: Dinner is ready
                delivery:
                  echo:
                    data:
                      volume: "{{ 60 / 100 }}"
                target: media_player.echo
            """)
        sequence = [
            (c.domain, c.service, c.data.get("volume_level")) for c in house.service_calls.get("media_player", [])
        ]
        assert sequence == [
            ("media_player", "media_pause", None),
            ("media_player", "volume_set", 0.6),
            ("media_player", "volume_set", 0.3),
            ("media_player", "media_play", None),
        ]
        (announce,) = calls(house, "notify", "alexa_media")
        assert announce.data == {
            "message": "Dinner is ready",
            "data": {"type": "announce"},
            "target": ["media_player.echo"],
        }
    finally:
        house.cleanup()


async def test_alexa_announce_all_keeps_its_targets_when_call_targets_a_person(hass: HomeAssistant) -> None:
    """A person target on the call (as a Frigate blueprint sends) mustn't empty an "_all"
    delivery selected alongside it, here by name - it announces on every Echo regardless"""
    MockConfigEntry(domain="alexa_devices", data={}).add_to_hass(hass)
    for room in ("kitchen", "hall"):
        entry = er.async_get(hass).async_get_or_create(
            "notify", "alexa_devices", f"{room}_announce_id", suggested_object_id=f"{room}_echo_announce"
        )
        hass.states.async_set(entry.entity_id, "unknown")
    house = House(users={"Bob": "bob"}, alexa_per_area=False)
    await house.setup(hass)
    try:
        await house.call("""
            message: Someone at the gate
            delivery: alexa_devices_announce_all
            target: person.bob
        """)
        (announce,) = calls(house, "notify", "send_message")
        assert sorted(announce.data["entity_id"]) == ["notify.hall_echo_announce", "notify.kitchen_echo_announce"]
    finally:
        house.cleanup()


CHIME_CONFIG = """
delivery:
  high_chime_alert:
    transport: chime
    target:
      - switch.chime_tubular
    inclusion: scenario
    data:
      chime_tune: high_alert
    options:
      chime_aliases:
        high_alert:
          alexa_devices: buzzers_pistols_01
scenarios:
  high_alert:
    conditions: "{{ notification_priority == 'high' }}"
    delivery:
      high_chime_alert:
"""


def register_echo(hass: HomeAssistant) -> dr.DeviceEntry:
    MockConfigEntry(domain="alexa_devices", data={}).add_to_hass(hass)
    alexa_entry = hass.config_entries.async_entries("alexa_devices")[0]
    return dr.async_get(hass).async_get_or_create(
        config_entry_id=alexa_entry.entry_id, identifiers={("alexa_devices", "echo_serial")}, name="Echo"
    )


async def test_chime_keeps_its_targets_and_aliases_when_call_targets_a_person(hass: HomeAssistant) -> None:
    """A person target on the call (as a Frigate blueprint sends) can't be chimed, so a chime
    delivery switched on by a scenario falls back to its own target and discovered Alexa devices,
    rather than finding nothing to chime"""
    echo = register_echo(hass)
    house = House(
        users={"Bob": "bob"},
        alexa_per_area=False,
        stub_actions=["switch.turn_on", "alexa_devices.send_sound"],
        config=CHIME_CONFIG,
    )
    await house.setup(hass)
    try:
        await house.call("""
            message: Vehicle detected
            priority: high
            target: person.bob
        """)
        (switch_on,) = calls(house, "switch", "turn_on")
        assert switch_on.data["entity_id"] == "switch.chime_tubular"
        (sound,) = calls(house, "alexa_devices", "send_sound")
        assert sound.data == {"device_id": echo.id, "sound": "buzzers_pistols_01"}
    finally:
        house.cleanup()


async def test_chime_alias_sounds_its_alexa_devices_when_call_targets_another_chime(hass: HomeAssistant) -> None:
    """A chime alias is a target in its own right: when the call names a siren, the alias's
    discovered Alexa devices still play its sound alongside, not only devices on the call"""
    echo = register_echo(hass)
    house = House(
        alexa_per_area=False,
        stub_actions=["switch.turn_on", "siren.turn_on", "alexa_devices.send_sound"],
        config=CHIME_CONFIG,
    )
    await house.setup(hass)
    try:
        await house.call("""
            message: Vehicle detected
            priority: high
            target: siren.gate
        """)
        (siren_on,) = calls(house, "siren", "turn_on")
        assert siren_on.data["entity_id"] == "siren.gate"
        (sound,) = calls(house, "alexa_devices", "send_sound")
        assert sound.data == {"device_id": echo.id, "sound": "buzzers_pistols_01"}
    finally:
        house.cleanup()
