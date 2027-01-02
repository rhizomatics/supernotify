"""`tracker_id` and `tracker_device_id` of supernotify.notify, for a notification that updates the last one"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

import pytest
import voluptuous as vol
from homeassistant.setup import async_setup_component

from custom_components.supernotify import DOMAIN
from custom_components.supernotify.common import tracker_key
from tests.components.supernotify.ha_testing import MockConfigEntry

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant, ServiceCall

WASHER = tracker_key(None, "washer")
DEVICE = "0c9b4f6e1d2a4c8e9f3b7a6d5e4c3b2a"
CONFIG: dict[str, Any] = {
    "recipients": [{"person": "person.joe", "mobile_devices": [{"mobile_app_id": "mobile_app_joes_phone"}]}],
    "delivery": {
        "mobile_push": {"transport": "mobile_push"},
        "sidebar": {"transport": "persistent", "inclusion": "explicit"},
        "tv": {"transport": "generic", "action": "herald.show_card", "inclusion": "explicit"},
        "tv_clear": {"transport": "generic", "action": "herald.clear_card", "inclusion": "explicit"},
        "tv_raw": {
            "transport": "generic",
            "action": "testing.chat",
            "inclusion": "explicit",
            "target_required": "never",
            "options": {"raw": True, "handle_as_domain": "herald"},
        },
        "tv_script": {
            "transport": "generic",
            "action": "script.tv_card",
            "inclusion": "explicit",
            "options": {"handle_as_domain": "herald"},
        },
        "chat": {"transport": "generic", "action": "testing.chat", "inclusion": "explicit", "target_required": "never"},
    },
}


@pytest.fixture
async def calls(hass: HomeAssistant) -> list[tuple[str, dict[str, Any]]]:
    recorded: list[tuple[str, dict[str, Any]]] = []

    async def _record(call: ServiceCall) -> None:
        recorded.append((f"{call.domain}.{call.service}", dict(call.data)))

    MockConfigEntry(domain="mobile_app", data={"device_name": "Joes Phone"}).add_to_hass(hass)
    hass.services.async_register("notify", "mobile_app_joes_phone", _record)
    hass.services.async_register(
        "herald",
        "show_card",
        _record,
        schema=vol.Schema({vol.Optional(k): str for k in ("id", "title", "message", "category")}),
    )
    hass.services.async_register(
        "herald", "clear_card", _record, schema=vol.Schema({"id": str, "category": str, "all": bool})
    )
    # an action with no schema, so is sent everything
    hass.services.async_register("testing", "chat", _record)
    hass.services.async_register("script", "tv_card", _record)
    hass.services.async_register("persistent_notification", "create", _record)
    hass.states.async_set("person.joe", "home")
    assert await async_setup_component(hass, DOMAIN, {DOMAIN: CONFIG})
    await hass.async_block_till_done()
    return recorded


async def notify(hass: HomeAssistant, message: str, delivery: str, **data: Any) -> dict[str, Any]:
    result = await hass.services.async_call(
        DOMAIN,
        "notify",
        {"message": message, "delivery": delivery, **data},
        blocking=True,
        return_response=True,
    )
    await hass.async_block_till_done()
    assert result is not None
    return dict(result)


@pytest.mark.parametrize(
    ("tracker", "tracked"),
    [
        ({}, False),
        ({"tracker_id": "", "tracker_device_id": None}, False),
        ({"tracker_id": "washer"}, True),
        ({"tracker_device_id": DEVICE}, True),
    ],
    ids=["none", "empty", "id", "device"],
)
@pytest.mark.parametrize(
    ("delivery", "replaces"),
    [
        ("tv", True),
        ("tv_clear", True),
        ("tv_script", True),
        ("sidebar", True),
        ("tv_raw", False),
        ("mobile_push", False),
        ("chat", False),
    ],
)
async def test_tracked_notification_is_no_dupe_where_it_replaces(
    hass: HomeAssistant,
    calls: list[tuple[str, dict[str, Any]]],
    tracker: dict[str, Any],
    tracked: bool,
    delivery: str,
    replaces: bool,
) -> None:
    await notify(hass, "5 min remaining", delivery, **tracker)
    await notify(hass, "4 min remaining", delivery, **tracker)
    assert len(calls) == (2 if tracked and replaces else 1)


@pytest.mark.parametrize("delivery", ["tv", "sidebar", "mobile_push", "chat"])
@pytest.mark.parametrize("first", [{"tracker_id": "first"}, {}], ids=["another", "none"])
async def test_same_alert_for_another_tracker_is_a_dupe(
    hass: HomeAssistant, calls: list[tuple[str, dict[str, Any]]], delivery: str, first: dict[str, Any]
) -> None:
    """It replaces nothing, so would be a second alert saying the same"""
    await notify(hass, "Person at the barn door", delivery, **first)
    await notify(hass, "Person at the barn door", delivery, tracker_id="second")
    assert len(calls) == 1
    await notify(hass, "Person at the barn door", delivery, tracker_id="third", force_resend=True)
    assert len(calls) == 2


async def test_update_goes_out_whatever_another_tracker_said(
    hass: HomeAssistant, calls: list[tuple[str, dict[str, Any]]]
) -> None:
    """Otherwise the dryer's card would be left saying it's running"""
    sent = [("dryer", "Running"), ("washer", "Half way"), ("washer", "Finished"), ("dryer", "Finished")]
    sent += [(tracker, f"{left} min remaining") for left in (5, 4, 3) for tracker in ("washer", "dryer")]
    for tracker, message in sent:
        await notify(hass, message, "tv", tracker_id=tracker)
    assert [data["id"] for _, data in calls] == [tracker_key(None, tracker) for tracker, _ in sent]


async def test_every_card_cleared_whatever_the_message(
    hass: HomeAssistant, calls: list[tuple[str, dict[str, Any]]]
) -> None:
    for tracker in ("washer", "dryer"):
        await notify(hass, "Clear card", "tv_clear", tracker_id=tracker)
    assert [data["id"] for _, data in calls] == [tracker_key(None, t) for t in ("washer", "dryer")]


async def test_tracker_sent_elsewhere_is_still_new(
    hass: HomeAssistant, calls: list[tuple[str, dict[str, Any]]]
) -> None:
    await notify(hass, "Person seen", "tv", tracker_id="first")
    await notify(hass, "Another person seen", "sidebar", tracker_id="second")
    await notify(hass, "Person seen", "tv", tracker_id="second")
    assert [action for action, _ in calls] == ["herald.show_card", "persistent_notification.create"]


@pytest.mark.parametrize(
    ("tracker", "expected"),
    [
        ({"tracker_id": "washer"}, WASHER),
        ({"tracker_device_id": DEVICE}, DEVICE),
        ({"tracker_device_id": DEVICE, "tracker_id": "washer"}, tracker_key(DEVICE, "washer")),
        ({"tracker_id": "washer", "extra_data": {"id": "mine"}}, "mine"),
        ({"tracker_id": "washer", "extra_data": {"category": "laundry"}}, WASHER),
        ({}, None),
    ],
    ids=["id", "device", "both", "own id", "with a category", "none"],
)
async def test_herald_card_id(
    hass: HomeAssistant, calls: list[tuple[str, dict[str, Any]]], tracker: dict[str, Any], expected: str | None
) -> None:
    await notify(hass, "hello", "tv", **tracker)
    assert [(action, data.get("id")) for action, data in calls] == [("herald.show_card", expected)]


@pytest.mark.parametrize(
    ("extra_data", "expected"),
    [({}, {"id": WASHER}), ({"category": "laundry"}, {"category": "laundry"}), ({"all": True}, {"all": True})],
    ids=["tracker", "category", "all"],
)
async def test_herald_clear_card_chooses_cards_one_way(
    hass: HomeAssistant,
    calls: list[tuple[str, dict[str, Any]]],
    extra_data: dict[str, Any],
    expected: dict[str, Any],
) -> None:
    await notify(hass, "clear", "tv_clear", tracker_id="washer", extra_data=extra_data)
    assert calls == [("herald.clear_card", expected)]


async def test_persistent_notification_replaced(hass: HomeAssistant, calls: list[tuple[str, dict[str, Any]]]) -> None:
    """Home Assistant replaces one with the same ID. Checked by what's sent, as conftest.py mocks the creating of them"""
    for message, data in (
        ("5 min", {"tracker_id": "washer"}),
        ("4 min", {"tracker_id": "washer"}),
        ("oven on", {"tracker_id": "oven"}),
        ("mine", {"tracker_id": "washer", "extra_data": {"notification_id": "mine"}}),
    ):
        await notify(hass, message, "sidebar", **data)
    assert [(action, data["notification_id"], data["message"]) for action, data in calls] == [
        ("persistent_notification.create", f"supernotify_{WASHER}", "5 min"),
        ("persistent_notification.create", f"supernotify_{WASHER}", "4 min"),
        ("persistent_notification.create", f"supernotify_{tracker_key(None, 'oven')}", "oven on"),
        ("persistent_notification.create", "mine", "mine"),
    ]


async def test_phone_not_given_the_tracker_as_its_tag(
    hass: HomeAssistant, calls: list[tuple[str, dict[str, Any]]]
) -> None:
    await notify(hass, "hello", "mobile_push", tracker_id="washer")
    ((_, data),) = calls
    assert "tag" not in data["data"]
    assert "washer" not in str(data)
    assert WASHER not in str(data)


async def test_tracker_kept_out_of_other_actions_and_in_the_contents(
    hass: HomeAssistant, calls: list[tuple[str, dict[str, Any]]]
) -> None:
    contents = await notify(hass, "hello", "chat", tracker_id="washer", tracker_device_id=DEVICE)
    assert calls == [("testing.chat", {"message": "hello"})]
    assert contents["tracker_id"] == "washer"
    assert contents["tracker_device_id"] == DEVICE
    assert "tracker_id" not in await notify(hass, "untracked", "chat")


async def test_tracker_in_the_data_of_the_older_notify_action(
    hass: HomeAssistant, calls: list[tuple[str, dict[str, Any]]]
) -> None:
    # not through the new action's schema, so a number stays one
    for message in ("5 min", "4 min"):
        await hass.services.async_call(
            "notify",
            "supernotify",
            {"message": message, "data": {"delivery": "tv", "tracker_id": 42}},
            blocking=True,
        )
    await hass.async_block_till_done()
    assert [data["id"] for _, data in calls] == [tracker_key(None, "42")] * 2


@pytest.mark.parametrize("tracker_id", [None, "washer"])
@pytest.mark.parametrize("device", [DEVICE, "Washing Machine", "sensor.washer", "洗濯機", "x" * 48, "x" * 500])
def test_key_is_safe_whatever_the_device(device: str, tracker_id: str | None) -> None:
    key = tracker_key(device, tracker_id)
    assert re.fullmatch(r"[A-Za-z0-9_-]{1,64}", key)
    assert key == tracker_key(device, tracker_id)
    assert key != tracker_key(device + "2", tracker_id)
    assert key.startswith(DEVICE) == (device == DEVICE)
