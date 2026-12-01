from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from homeassistant import config as hass_config
from homeassistant.setup import async_setup_component
from homeassistant.util.yaml import load_yaml_dict

from custom_components.supernotify.notification import Notification
from custom_components.supernotify.schema import EnvelopeOutcome
from custom_components.supernotify.transports.chime import ChimeTransport
from custom_components.supernotify.transports.persistent import PersistentTransport
from tests.components.supernotify.hass_setup_lib import TestingContext, register_device

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant


@pytest.fixture
async def recipe_fixture(hass: HomeAssistant):
    ctx = TestingContext(
        homeassistant=hass,
        yaml="""
transport:
  notify_entity:
    disabled: true
  chime:
    delivery_defaults:
      options:
        chime_aliases:
          doorbell:
            alexa_devices: amzn_sfx_doorbell_chime_02
          xmas_doorbell:
            alexa_devices: christmas_05
          car_on_driveway:
            alexa_devices: amzn_sfx_trumpet_bugle_04
delivery:
  doorbell_rang:
    transport: chime
    selection: explicit
    data:
      chime_tune: doorbell
  driveway_alarm:
    transport: chime
    selection: explicit
    data:
      chime_tune: car_on_driveway
scenarios:
    xmas:
      alias: Christmas season
      conditions:
        condition: or
        conditions:
          - "{{ (12,24) <= (now().month, now().day) <= (12,31) }}"
          - "{{ (1,1) <= (now().month, now().day) <= (1,1) }}"
      delivery:
        doorbell_rang:
          enabled:
          data:
            chime_tune: xmas_doorbell
""",
        transport_types=[ChimeTransport],
        services={"alexa_devices": ["send_sound"]},
    )
    register_device(
        ctx.hass_api,
        device_id="00001111222233334444555566667777",
        domain="alexa_devices",
        domain_id="test_01",
        title="test fixture",
    )
    await ctx.test_initialize()
    return ctx


@pytest.mark.freeze_time(dt.datetime(2024, 12, 25, 11, tzinfo=dt.UTC))
async def test_seasonal_scenario_on_xmas_day(recipe_fixture):

    uut = Notification(recipe_fixture, "testing 123", action_data={"delivery": "doorbell_rang"})
    await uut.initialize()
    await uut.deliver()

    assert len(uut.deliveries["doorbell_rang"][EnvelopeOutcome.SUCCESS]) == 1
    assert len(uut.deliveries["doorbell_rang"][EnvelopeOutcome.SUCCESS][0].calls) == 1  # type:ignore
    call = uut.deliveries["doorbell_rang"][EnvelopeOutcome.SUCCESS][0].calls[0]  # type:ignore
    assert call.action == "send_sound"
    assert call.domain == "alexa_devices"
    assert call.action_data["sound"] == "christmas_05"  # type:ignore


@pytest.mark.freeze_time(dt.datetime(2024, 12, 25, 11, tzinfo=dt.UTC))
async def test_unseasonal_scenario_on_xmas_day(recipe_fixture):

    uut = Notification(recipe_fixture, "testing 123", action_data={"delivery": "driveway_alarm"})
    await uut.initialize()
    await uut.deliver()

    assert len(uut.deliveries["driveway_alarm"][EnvelopeOutcome.SUCCESS]) == 1
    assert len(uut.deliveries["driveway_alarm"][EnvelopeOutcome.SUCCESS][0].calls) == 1  # type:ignore
    call = uut.deliveries["driveway_alarm"][EnvelopeOutcome.SUCCESS][0].calls[0]  # type:ignore
    assert call.action == "send_sound"
    assert call.domain == "alexa_devices"
    assert call.action_data["sound"] == "amzn_sfx_trumpet_bugle_04"  # type:ignore


@pytest.mark.freeze_time(dt.datetime(2024, 6, 25, 11, tzinfo=dt.UTC))
async def test_seasonal_scenario_in_summer(recipe_fixture):

    uut = Notification(recipe_fixture, "testing 123", action_data={"delivery": "doorbell_rang"})
    await uut.initialize()
    await uut.deliver()

    assert len(uut.deliveries["doorbell_rang"][EnvelopeOutcome.SUCCESS]) == 1
    assert len(uut.deliveries["doorbell_rang"][EnvelopeOutcome.SUCCESS][0].calls) == 1  # type:ignore
    call = uut.deliveries["doorbell_rang"][EnvelopeOutcome.SUCCESS][0].calls[0]  # type:ignore
    assert call.action == "send_sound"
    assert call.domain == "alexa_devices"
    assert call.action_data["sound"] == "amzn_sfx_doorbell_chime_02"  # type:ignore


PACKAGE = Path(__file__).parents[4] / "examples" / "packages" / "supernotify_xmas.yaml"


async def xmas_package_context(
    hass: HomeAssistant, before: int, after: int, tune: str = "christmas_05", greeting: str | None = None
) -> TestingContext:
    package: dict[str, Any] = await hass.async_add_executor_job(load_yaml_dict, str(PACKAGE))
    for domain in ("input_number", "input_select", "input_text"):
        assert await async_setup_component(hass, domain, {domain: package[domain]})
    for helper, value in (("xmas_days_before", before), ("xmas_days_after", after)):
        await hass.services.async_call(
            "input_number", "set_value", {"entity_id": f"input_number.{helper}", "value": value}, blocking=True
        )
    await hass.services.async_call(
        "input_select", "select_option", {"entity_id": "input_select.xmas_tune", "option": tune}, blocking=True
    )
    if greeting is not None:
        await hass.services.async_call(
            "input_text", "set_value", {"entity_id": "input_text.xmas_greeting", "value": greeting}, blocking=True
        )
    ctx = TestingContext(
        homeassistant=hass,
        yaml="""
transport:
  notify_entity:
    disabled: true
  chime:
    delivery_defaults:
      options:
        chime_aliases:
          doorbell:
            alexa_devices: amzn_sfx_doorbell_chime_02
delivery:
  doorbell_rang:
    transport: chime
    inclusion: explicit
    data:
      chime_tune: doorbell
  on_screen:
    transport: persistent
    inclusion: explicit
""",
        scenarios=package["supernotify"]["scenarios"],
        transport_types=[ChimeTransport, PersistentTransport],
        services={"alexa_devices": ["send_sound"], "persistent_notification": ["create"]},
    )
    register_device(
        ctx.hass_api,
        device_id="00001111222233334444555566667777",
        domain="alexa_devices",
        domain_id="test_01",
        title="test fixture",
    )
    await ctx.test_initialize()
    assert "xmas" in ctx.scenario_registry.scenarios
    return ctx


async def deliver(ctx: TestingContext, delivery: str, **action_data: Any) -> dict[str, Any]:
    uut = Notification(ctx, "testing 123", action_data={"delivery": delivery, **action_data})
    await uut.initialize()
    await uut.deliver()
    assert list(uut.deliveries) == [delivery]
    return uut.deliveries[delivery][EnvelopeOutcome.SUCCESS][0].calls[0].action_data  # type:ignore


@pytest.mark.parametrize(
    ("today", "before", "after", "in_season"),
    [
        ((2026, 12, 14), 10, 2, False),
        ((2026, 12, 15), 10, 2, True),
        ((2026, 12, 25), 0, 0, True),
        ((2026, 12, 26), 0, 0, False),
        ((2026, 12, 27), 10, 2, True),
        ((2026, 12, 28), 10, 2, False),
        ((2027, 1, 6), 10, 12, True),
        ((2027, 1, 7), 10, 12, False),
        ((2028, 2, 29), 24, 12, False),
        ((2026, 6, 25), 24, 12, False),
    ],
)
async def test_xmas_package_season(hass: HomeAssistant, freezer, today, before, after, in_season):
    freezer.move_to(dt.datetime(*today, 20, tzinfo=dt.UTC))
    ctx = await xmas_package_context(hass, before, after)

    call = await deliver(ctx, "doorbell_rang")

    assert call["sound"] == ("christmas_05" if in_season else "amzn_sfx_doorbell_chime_02")


@pytest.mark.freeze_time(dt.datetime(2026, 12, 25, 11, tzinfo=dt.UTC))
async def test_xmas_package_choice_of_tune(hass: HomeAssistant):
    ctx = await xmas_package_context(hass, 0, 0, tune="bell_02")

    assert (await deliver(ctx, "doorbell_rang"))["sound"] == "bell_02"


@pytest.mark.parametrize(
    ("greeting", "priority", "expected"),
    [
        ("Ho Ho Ho!", "medium", "testing 123 Ho Ho Ho!"),
        ("Ho Ho Ho!", "critical", "testing 123"),
        ("", "medium", "testing 123"),
        (None, "medium", "testing 123"),
    ],
)
@pytest.mark.freeze_time(dt.datetime(2026, 12, 25, 11, tzinfo=dt.UTC))
async def test_xmas_package_greeting(hass: HomeAssistant, greeting, priority, expected):
    ctx = await xmas_package_context(hass, 0, 0, greeting=greeting)

    call = await deliver(ctx, "on_screen", priority=priority)

    assert call["message"] == expected
    assert "message_template" not in call


async def test_xmas_package_merges_with_existing_config(hass: HomeAssistant):
    package = await hass.async_add_executor_job(load_yaml_dict, str(PACKAGE))
    errors: list[Any] = []

    merged = await hass_config.merge_packages_config(
        hass,
        {"homeassistant": {}, "supernotify": {"scenarios": {"night": {"alias": "Night"}}}},
        {"supernotify_xmas": package},
        _log_pkg_error=lambda *args: errors.append(args),
    )

    assert not errors
    assert set(merged["supernotify"]["scenarios"]) == {"night", "xmas"}
