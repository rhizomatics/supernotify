"""End to end: a mobile push asked to confirm it arrived, falling back only once the wait is over (#341)"""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING

from homeassistant.util import dt as dt_util

from tests.components.supernotify.ha_testing import async_fire_time_changed

from .framework import House

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

CONFIG = """
delivery:
  mobile_push:
    transport: mobile_push
    fallback: [backup]
    tracking:
      confirm_receipt:
        wait: 20
  backup:
    transport: generic
    action: test.b
    target: [testy.testy]
    inclusion: fallback
"""


async def test_fallback_called_after_the_wait_not_before(hass: HomeAssistant) -> None:
    house = House(
        users={"Bob": "bob"},
        android_apps={"phone01": "Bob"},
        config=CONFIG,
        stub_actions=["test.b"],
        alexa_per_area=False,
    )
    await house.setup(hass)

    await house.call("message: gate open")

    pushes = house.service_calls["notify"]
    assert [c.service for c in pushes] == ["mobile_app_phone01"]
    assert pushes[0].data["data"]["confirmation"] is True
    assert "test" not in house.service_calls

    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=10))
    await hass.async_block_till_done()
    assert "test" not in house.service_calls

    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=25))
    await hass.async_block_till_done()
    assert [c.service for c in house.service_calls["test"]] == ["b"]
