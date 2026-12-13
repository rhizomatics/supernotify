"""The live activity calls Appliance Auto Notify makes, as shared with it in fixtures/live_calls.yaml, accepted and
sent to a phone as listed there (RFC0005)"""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
import yaml
from homeassistant.helpers import device_registry as dr
from homeassistant.util import dt as dt_util

from custom_components.supernotify import DOMAIN
from tests.components.supernotify.ha_testing import MockConfigEntry, async_fire_time_changed

from .integration.framework import House

if TYPE_CHECKING:
    from freezegun.api import FrozenDateTimeFactory
    from homeassistant.core import HomeAssistant

LIVE_CALLS: dict[str, list[dict[str, Any]]] = yaml.safe_load(
    (Path(__file__).parent / "fixtures" / "live_calls.yaml").read_text()
)
PHONE = "mobile_app_pixel"


@pytest.mark.parametrize("cycle", sorted(LIVE_CALLS))
async def test_live_calls_reach_the_phone_as_shared(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, cycle: str
) -> None:
    house = House(users={"alice": "alice"}, android_apps={"pixel": "alice"}, alexa_per_area=False)
    await house.setup(hass)
    # each readable name for a device, as a device Home Assistant knows
    source = MockConfigEntry(domain="test")
    source.add_to_hass(hass)
    devices: dict[str, str] = {
        name: dr.async_get(hass).async_get_or_create(config_entry_id=source.entry_id, identifiers={("test", name)}).id
        for name in {s["data"]["tracker_device_id"] for s in LIVE_CALLS[cycle] if s.get("call")}
    }
    steps = yaml.safe_load(_with_devices(yaml.safe_dump(LIVE_CALLS[cycle]), devices))

    for number, step in enumerate(steps, 1):
        house.service_calls.clear()
        if step.get("after"):
            freezer.tick(dt.timedelta(seconds=step["after"]))
            async_fire_time_changed(hass, dt_util.utcnow())
            await hass.async_block_till_done()
        if step.get("call"):
            await hass.services.async_call(DOMAIN, step["call"], step["data"], blocking=True)
            await hass.async_block_till_done()
        sent = [c.data for c in house.service_calls.get("notify", []) if c.service == PHONE]
        expected: dict[str, Any] | None = step.get("phone")
        if expected is None:
            assert sent == [], f"{cycle} step {number}"
            continue
        assert len(sent) == 1, f"{cycle} step {number}"
        (push,) = sent
        for key in ("title", "message"):
            if key in expected:
                assert push.get(key) == expected[key], f"{cycle} step {number} {key}"
        data: dict[str, Any] = push["data"]
        assert {k: data.get(k) for k in expected["data"]} == expected["data"], f"{cycle} step {number}"
        assert not set(expected.get("lacks", [])) & set(data), f"{cycle} step {number}"


def _with_devices(text: str, devices: dict[str, str]) -> str:
    for name, device_id in devices.items():
        text = text.replace(name, device_id)
    return text
