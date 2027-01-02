from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
import voluptuous as vol
from homeassistant.helpers import config_validation as cv
from homeassistant.setup import async_setup_component
from homeassistant.util.yaml import parse_yaml

from custom_components.supernotify import DOMAIN
from custom_components.supernotify.common import tracker_key
from tests.components.supernotify.ha_testing import MockConfigEntry

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant, ServiceCall

RECIPE = Path(__file__).parents[4] / "docs" / "recipes" / "herald_tv.md"
TV = "notify.living_room_tv"
WASHER = tracker_key(None, "washer_cycle")

# the fields used here of Herald's own action schemas, which reject any others
TARGET_SCHEMA = {vol.Optional("entity_id"): vol.All(cv.ensure_list, [cv.entity_id])}
SHOW_CARD_SCHEMA = vol.Schema({
    **TARGET_SCHEMA,
    vol.Optional("id"): str,
    vol.Optional("title"): str,
    vol.Optional("message"): str,
    vol.Optional("video"): dict,
    vol.Optional("style"): dict,
})
CLEAR_CARD_SCHEMA = vol.Schema({**TARGET_SCHEMA, vol.Optional("id"): str})


def recipe_yaml(title: str) -> dict[str, Any]:
    """Parse an example from the recipe itself, so the docs are what's tested"""
    match = re.search(rf'```yaml title="{re.escape(title)}"\n(.*?)```', RECIPE.read_text(), re.DOTALL)
    assert match, f"No example titled {title}"
    parsed = parse_yaml(match.group(1))
    assert isinstance(parsed, dict)
    return parsed


async def setup_recipe(hass: HomeAssistant, *examples: str) -> list[tuple[str, dict[str, Any]]]:
    calls: list[tuple[str, dict[str, Any]]] = []

    async def _record(call: ServiceCall) -> None:
        calls.append((f"{call.domain}.{call.service}", dict(call.data)))

    MockConfigEntry(domain="mobile_app", data={"device_name": "Joes Phone"}).add_to_hass(hass)
    hass.services.async_register("notify", "mobile_app_joes_phone", _record)
    hass.services.async_register("herald", "show_card", _record, schema=SHOW_CARD_SCHEMA)
    hass.services.async_register("herald", "clear_card", _record, schema=CLEAR_CARD_SCHEMA)
    hass.states.async_set("person.joe", "home")

    delivery: dict[str, Any] = {"mobile_push": {"transport": "mobile_push"}}
    for example in examples:
        delivery.update(recipe_yaml(example)["delivery"])
    config = {
        "recipients": [{"person": "person.joe", "mobile_devices": [{"mobile_app_id": "mobile_app_joes_phone"}]}],
        "delivery": delivery,
    }
    assert await async_setup_component(hass, DOMAIN, {DOMAIN: config})
    await hass.async_block_till_done()
    return calls


async def notify(hass: HomeAssistant, data: dict[str, Any]) -> None:
    await hass.services.async_call(DOMAIN, "notify", data, blocking=True)
    await hass.async_block_till_done()


async def test_doorbell_video_on_tv_and_push_to_phone(hass: HomeAssistant) -> None:
    """https://supernotify.rhizomatics.org.uk/recipes/herald_tv/"""
    calls = await setup_recipe(hass, "Supernotify Config Snippet")
    automation = recipe_yaml("Doorbell Automation (Phone Snapshot + Live TV Video)")
    await notify(hass, automation["actions"][0]["data"])

    assert sorted(action for action, _ in calls) == ["herald.show_card", "notify.mobile_app_joes_phone"]
    assert dict(calls)["herald.show_card"] == {
        "entity_id": [TV],
        "title": "Front door",
        "message": "Someone is at the front door",
        "id": "front_door",
        "video": {"camera": "camera.porch", "muted": True},
        "style": {"placement": "top_right", "duration": 30, "sound": "chime"},
    }


@pytest.mark.parametrize(
    ("camera_state", "video"), [("idle", {"camera": "camera.porch"}), ("unavailable", None)], ids=["live", "text only"]
)
async def test_camera_autonotify_gets_live_video(
    hass: HomeAssistant, camera_state: str, video: dict[str, str] | None
) -> None:
    hass.states.async_set("camera.porch", camera_state)
    calls = await setup_recipe(hass, "Live Video for Camera AutoNotify")
    # as Camera AutoNotify sends it, knowing nothing of Herald
    await notify(
        hass,
        {
            "title": "Porch",
            "message": "Person at the front door",
            "media": {"camera_entity_id": "camera.porch"},
            "delivery": ["herald_living_room_live"],
            "delivery_selection": "explicit",
        },
    )

    assert [action for action, _ in calls] == ["herald.show_card"]
    assert calls[0][1]["message"] == "Person at the front door"
    assert calls[0][1].get("video") == video


async def test_appliance_card_shown_and_cleared_only_on_tv(hass: HomeAssistant) -> None:
    calls = await setup_recipe(hass, "Supernotify Config Snippet", "Optional Clear Delivery")
    await notify(hass, recipe_yaml("Appliance Update Card")["data"])
    await notify(hass, recipe_yaml("Clear the Washer Card")["data"])

    assert calls == [
        (
            "herald.show_card",
            {
                "entity_id": [TV],
                "title": "Washer",
                "message": "Spin cycle (5 min remaining)",
                "id": WASHER,
                "style": {"placement": "top_right", "duration": 20, "sound": "chime"},
            },
        ),
        ("herald.clear_card", {"entity_id": [TV], "id": WASHER}),
    ]


async def test_appliance_card_updated_when_only_minutes_change(hass: HomeAssistant) -> None:
    calls = await setup_recipe(hass, "Supernotify Config Snippet")
    data = recipe_yaml("Appliance Update Card")["data"]
    await notify(hass, data)
    await notify(hass, data | {"message": "Spin cycle (4 min remaining)"})

    assert [(data["id"], data["message"]) for _, data in calls] == [
        (WASHER, "Spin cycle (5 min remaining)"),
        (WASHER, "Spin cycle (4 min remaining)"),
    ]


@pytest.mark.parametrize(("state", "shown"), [("playing", True), ("off", False), ("unavailable", False)])
async def test_card_only_when_tv_on(hass: HomeAssistant, state: str, shown: bool) -> None:
    hass.states.async_set("media_player.living_room_tv", state)
    calls = await setup_recipe(hass, "Conditioned TV Delivery")
    await notify(hass, recipe_yaml("Appliance Update Card")["data"])

    assert [action for action, _ in calls] == (["herald.show_card"] if shown else [])
