"""A delivery's own `fallback:` list: when it fails and sends nothing, the listed deliveries are
tried in order until one sends."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

import pytest
from homeassistant.core import ServiceCall
from homeassistant.exceptions import HomeAssistantError
from homeassistant.setup import async_setup_component

from custom_components.supernotify import DOMAIN
from tests.components.supernotify.ha_testing import async_mock_service

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant


def _delivery(action: str, **extra: Any) -> dict[str, Any]:
    return {"transport": "generic", "action": action, "target": ["testy.testy"], **extra}


async def _setup(
    hass: HomeAssistant, deliveries: dict[str, Any], failing: tuple[str, ...] = ()
) -> dict[str, list[ServiceCall]]:
    calls: dict[str, list[ServiceCall]] = {}
    for name in ("a", "b", "c"):
        if name in failing:

            async def fail(_call: ServiceCall) -> None:
                raise HomeAssistantError("down")

            hass.services.async_register("test", name, fail)
        else:
            calls[name] = async_mock_service(hass, "test", name)
    assert await async_setup_component(hass, DOMAIN, {DOMAIN: {"delivery": deliveries}})
    await hass.async_block_till_done()
    return calls


async def _notify(hass: HomeAssistant, **data: Any) -> dict[str, Any]:
    response = await hass.services.async_call(
        DOMAIN, "notify", {"message": "gate open", **data}, blocking=True, return_response=True
    )
    await hass.async_block_till_done()
    assert response is not None
    return dict(response)


async def test_fallback_used_when_the_delivery_fails(hass: HomeAssistant) -> None:
    calls = await _setup(
        hass,
        {
            "alexa": _delivery("test.a", fallback=["google", "push"]),
            "google": _delivery("test.b", inclusion="fallback"),
            "push": _delivery("test.c", inclusion="fallback"),
        },
        failing=("a",),
    )

    result = await _notify(hass, delivery=["alexa"])

    assert len(calls["b"]) == 1  # the first fallback sent, so the second wasn't needed
    assert calls["c"] == []
    assert "success" in result["deliveries"]["google"]
    assert result["delivery_provenance"]["google"]["enabled_by"] == ["fallback:alexa"]


async def test_next_fallback_tried_when_the_first_fails_too(hass: HomeAssistant) -> None:
    calls = await _setup(
        hass,
        {
            "alexa": _delivery("test.a", fallback=["google", "push"]),
            "google": _delivery("test.b", inclusion="fallback"),
            "push": _delivery("test.c", inclusion="fallback"),
        },
        failing=("a", "b"),
    )

    result = await _notify(hass, delivery=["alexa"])

    assert len(calls["c"]) == 1
    assert "error" in result["deliveries"]["google"]
    assert "success" in result["deliveries"]["push"]


async def test_no_fallback_when_the_delivery_succeeds(hass: HomeAssistant) -> None:
    calls = await _setup(
        hass,
        {
            "alexa": _delivery("test.a", fallback=["google"]),
            "google": _delivery("test.b", inclusion="fallback"),
        },
    )

    result = await _notify(hass, delivery=["alexa"])

    assert len(calls["a"]) == 1
    assert calls["b"] == []
    assert "google" not in result["deliveries"]


async def test_fallback_that_already_sent_is_not_sent_twice(hass: HomeAssistant) -> None:
    calls = await _setup(
        hass,
        {
            "alexa": _delivery("test.a", fallback=["push"]),
            "push": _delivery("test.c"),
        },
        failing=("a",),
    )

    await _notify(hass, delivery=["alexa", "push"])

    assert len(calls["c"]) == 1


async def test_fallback_that_would_repeat_another_delivery_is_skipped(hass: HomeAssistant) -> None:
    """A fallback that would make exactly the same call as a delivery that already sent - same transport,
    action, targets and content - is skipped, so the person doesn't get it twice"""
    calls = await _setup(
        hass,
        {
            "alexa": _delivery("test.a", fallback=["push_again"]),
            "push": _delivery("test.c"),
            "push_again": _delivery("test.c", inclusion="fallback"),
        },
        failing=("a",),
    )

    result = await _notify(hass, delivery=["alexa", "push"])

    assert len(calls["c"]) == 1
    skipped = result["deliveries"]["push_again"]["suppressed"]
    assert [e["skip_reason"] for e in skipped] == ["DUPE"]
    assert result["delivery_provenance"]["push_again"]["enabled_by"] == ["fallback:alexa"]


async def test_fallback_with_the_same_action_but_other_targets_is_sent(hass: HomeAssistant) -> None:
    calls = await _setup(
        hass,
        {
            "alexa": _delivery("test.a", fallback=["push_others"]),
            "push": _delivery("test.c"),
            "push_others": _delivery("test.c", inclusion="fallback", target=["other.phone"]),
        },
        failing=("a",),
    )

    result = await _notify(hass, delivery=["alexa", "push"])

    assert len(calls["c"]) == 2
    assert "success" in result["deliveries"]["push_others"]


async def test_fallback_with_its_own_content_is_sent(hass: HomeAssistant) -> None:
    calls = await _setup(
        hass,
        {
            "alexa": _delivery("test.a", fallback=["push_again"]),
            "push": _delivery("test.c"),
            "push_again": _delivery("test.c", inclusion="fallback", data={"priority_tag": "urgent"}),
        },
        failing=("a",),
    )

    result = await _notify(hass, delivery=["alexa", "push"])

    assert len(calls["c"]) == 2
    assert "success" in result["deliveries"]["push_again"]


async def test_only_one_level_and_switched_off_fallbacks_skipped(hass: HomeAssistant) -> None:
    calls = await _setup(
        hass,
        {
            "alexa": _delivery("test.a", fallback=["google"]),
            "google": _delivery("test.b", inclusion="fallback", fallback=["push"]),
            "push": _delivery("test.c", inclusion="fallback", enabled=False),
        },
        failing=("a", "b"),
    )

    result = await _notify(hass, delivery=["alexa"])

    # google failed as alexa's fallback, but its own fallback isn't followed
    assert calls["c"] == []
    assert "push" not in result["deliveries"]


async def test_switched_off_fallback_is_skipped_for_the_next(hass: HomeAssistant) -> None:
    calls = await _setup(
        hass,
        {
            "alexa": _delivery("test.a", fallback=["google", "push"]),
            "google": _delivery("test.b", inclusion="fallback", enabled=False),
            "push": _delivery("test.c", inclusion="fallback"),
        },
        failing=("a",),
    )

    await _notify(hass, delivery=["alexa"])

    assert calls["b"] == []
    assert len(calls["c"]) == 1


async def test_unknown_fallback_is_warned_at_startup(hass: HomeAssistant, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.WARNING)
    await _setup(hass, {"alexa": _delivery("test.a", fallback=["nope", "alexa"])})

    assert "Delivery alexa has fallback nope, which is not another delivery" in caplog.text
    assert "Delivery alexa has fallback alexa, which is not another delivery" in caplog.text


async def test_fallback_list_on_the_delivery_switch(hass: HomeAssistant) -> None:
    """The switch shows a delivery's `fallback:` list, and nothing for a delivery without one."""
    await _setup(
        hass,
        {
            "alexa": _delivery("test.a", fallback=["google", "push"]),
            "google": _delivery("test.b", inclusion="fallback"),
            "push": _delivery("test.c", inclusion="fallback"),
        },
    )
    alexa = hass.states.get("switch.supernotify_delivery_alexa")
    google = hass.states.get("switch.supernotify_delivery_google")
    assert alexa is not None
    assert google is not None
    assert alexa.attributes["fallback"] == ["google", "push"]
    assert "fallback" not in google.attributes


async def test_missing_action_is_an_error_without_a_stack_trace(hass: HomeAssistant) -> None:
    calls = await _setup(hass, {"gone": _delivery("test.gone"), "push": _delivery("test.a")})

    result = await _notify(hass, delivery=["gone", "push"])

    assert len(calls["a"]) == 1
    assert result["outcome"] == "error"
    envelope = result["deliveries"]["gone"]["error"][0]
    assert envelope["delivery_error"] == ["Action test.gone not found"]
    assert envelope["failed_calls"][0]["exception"] == "Action test.gone not found"


async def test_fallback_used_when_the_delivery_action_is_missing(hass: HomeAssistant) -> None:
    calls = await _setup(
        hass,
        {
            "alexa": _delivery("test.gone", fallback=["google"]),
            "google": _delivery("test.b", inclusion="fallback"),
        },
    )

    result = await _notify(hass, delivery=["alexa"])

    assert len(calls["b"]) == 1
    assert "success" in result["deliveries"]["google"]


async def test_outcome_is_fallback_when_a_fallback_sends(hass: HomeAssistant) -> None:
    """#424: a failure the delivery's own fallbacks made good isn't an error, even when an earlier
    fallback failed too"""
    await _setup(
        hass,
        {
            "alexa": _delivery("test.a", fallback=["google", "push"]),
            "google": _delivery("test.b", inclusion="fallback"),
            "push": _delivery("test.c", inclusion="fallback"),
        },
        failing=("a", "b"),
    )

    result = await _notify(hass, delivery=["alexa"])

    assert result["outcome"] == "fallback_delivery"


async def test_outcome_is_error_when_every_fallback_fails(hass: HomeAssistant) -> None:
    await _setup(
        hass,
        {
            "alexa": _delivery("test.a", fallback=["google", "push"]),
            "google": _delivery("test.b", inclusion="fallback"),
            "push": _delivery("test.c", inclusion="fallback"),
        },
        failing=("a", "b", "c"),
    )

    result = await _notify(hass, delivery=["alexa"])

    assert result["outcome"] == "error"


async def test_outcome_is_error_when_another_delivery_fails(hass: HomeAssistant) -> None:
    await _setup(
        hass,
        {
            "alexa": _delivery("test.a", fallback=["google"]),
            "google": _delivery("test.b", inclusion="fallback"),
            "email": _delivery("test.gone"),  # a missing action errors without waiting for the call
        },
        failing=("a",),
    )

    result = await _notify(hass, delivery=["alexa", "email"])

    assert "success" in result["deliveries"]["google"]
    assert result["outcome"] == "error"
