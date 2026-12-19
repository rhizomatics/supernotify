"""supernotify.live_start, live_update, live_end and live_status, from start to close (RFC0005)"""

from __future__ import annotations

import datetime as dt
import logging
import re
from typing import TYPE_CHECKING, Any

import pytest
import voluptuous as vol
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.util import dt as dt_util

from custom_components.supernotify import DOMAIN
from custom_components.supernotify.live import (
    CLOSED_KEEP,
    GRACE_PERIOD_DEFAULT,
    STALE_TIMEOUT_DEFAULT,
    START_SETTLE,
    LiveActivity,
    tracker_key,
)
from custom_components.supernotify.model import CommandType, QualifiedTargetType, RecipientType
from custom_components.supernotify.transports.mobile_push import MobilePushTransport, companion_data
from tests.components.supernotify.ha_testing import MockConfigEntry, async_fire_time_changed

from .integration.framework import House

if TYPE_CHECKING:
    from freezegun.api import FrozenDateTimeFactory
    from homeassistant.core import HomeAssistant, ServiceCall

    from custom_components.supernotify.engine import SupernotifyEngine

IPHONE = "mobile_app_alice_iphone"
OLD_IPHONE = "mobile_app_alice_old_iphone"
PIXEL = "mobile_app_bob_pixel"
OVEN = tracker_key(None, "oven")


async def _house(hass: HomeAssistant) -> House:
    house = House(
        users={"alice": "alice", "bob": "bob"},
        apple_apps={"alice_iphone": "alice", "alice_old_iphone": "alice"},
        android_apps={"bob_pixel": "bob"},
        os_versions={"alice_iphone": "18.1", "alice_old_iphone": "16.4", "bob_pixel": "16"},
        alexa_per_area=False,
    )
    await house.setup(hass)
    return house


def _engine(hass: HomeAssistant) -> SupernotifyEngine:
    return hass.config_entries.async_entries(DOMAIN)[0].runtime_data


def _pushes(house: House, service: str | None = None) -> list[ServiceCall]:
    return [c for c in house.service_calls.get("notify", []) if service is None or c.service == service]


async def _live(hass: HomeAssistant, action: str, data: dict[str, Any]) -> dict[str, Any]:
    response = await hass.services.async_call(DOMAIN, action, data, blocking=True, return_response=True)
    await hass.async_block_till_done()
    assert response is not None
    return dict(response)


async def _later(hass: HomeAssistant, freezer: FrozenDateTimeFactory, delta: dt.timedelta) -> None:
    freezer.tick(delta)
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()


async def _started(hass: HomeAssistant, house: House, freezer: FrozenDateTimeFactory, **data: Any) -> None:
    """Started, and past the time updates are held while it opens"""
    await _live(hass, "live_start", {"tracker_id": "oven", "title": "Oven", "message": "Preheating", **data})
    await _later(hass, freezer, START_SETTLE)
    house.service_calls.clear()


# which devices


@pytest.mark.parametrize(
    ("os_name", "os_version", "capable"),
    [
        ("iOS", "18.1", True),
        ("iOS", "17.2", True),
        ("iOS", "17.1.2", False),
        ("iOS", None, False),
        ("iPadOS", "17.4", True),
        ("macOS", "26.0", True),
        ("Android", "14", True),
        ("Android", None, True),
        ("watchOS", "11", False),
        (None, None, False),
    ],
)
def test_live_capable(os_name: str | None, os_version: str | None, capable: bool) -> None:
    assert MobilePushTransport.live_capable(os_name, os_version) is capable


async def test_start_goes_to_every_capable_device_quietly(hass: HomeAssistant) -> None:
    house = await _house(hass)

    response = await _live(
        hass, "live_start", {"tracker_id": "oven", "title": "Oven", "message": "Preheating", "icon": "mdi:stove"}
    )

    assert response == {"tracker_id": "oven", "state": "open", "targets": [IPHONE, PIXEL]}
    assert sorted(c.service for c in _pushes(house)) == [IPHONE, PIXEL]
    (push,) = _pushes(house, IPHONE)
    assert push.data["message"] == "Preheating"
    assert push.data["title"] == "Oven"
    data = push.data["data"]
    assert data["tag"] == OVEN
    assert data["live_update"] is True
    assert data["silent"] is True
    assert data["alert_once"] is True
    assert data["notification_icon"] == "mdi:stove"
    assert data["sticky"] is True
    # nothing about a live activity is a notification
    assert _engine(hass).last_notification is None


async def test_start_to_given_targets_as_given(hass: HomeAssistant) -> None:
    house = await _house(hass)

    response = await _live(
        hass,
        "live_start",
        {"tracker_id": "oven", "message": "Preheating", "target": ["notify.mobile_app_alice_old_iphone"]},
    )

    # not thought able to show one, but it may
    assert response["targets"] == [OLD_IPHONE]
    assert [c.service for c in _pushes(house)] == [OLD_IPHONE]


async def test_start_to_phones_picked_on_the_form(hass: HomeAssistant) -> None:
    house = await _house(hass)
    pixel = _engine(hass).context.hass_api.devices.mobile_app_by_id(PIXEL)
    assert pixel is not None

    # the action form's target picker gives people and phones by device
    response = await _live(
        hass,
        "live_start",
        {"tracker_id": "oven", "message": "Preheating", "target": {"device_id": [pixel.device_id]}},
    )

    assert response["targets"] == [PIXEL]
    assert [c.service for c in _pushes(house)] == [PIXEL]


async def test_start_to_person_goes_to_their_capable_devices(hass: HomeAssistant) -> None:
    house = await _house(hass)

    response = await _live(
        hass, "live_start", {"tracker_id": "oven", "message": "Preheating", "target": ["person.alice"]}
    )

    assert response["targets"] == [IPHONE]
    assert [c.service for c in _pushes(house)] == [IPHONE]


async def test_start_with_nowhere_to_go_is_an_error(hass: HomeAssistant) -> None:
    await _house(hass)

    with pytest.raises(ServiceValidationError) as e:
        await _live(hass, "live_start", {"tracker_id": "oven", "message": "Preheating", "target": ["person.nobody"]})
    assert e.value.translation_key == "live_no_targets"


async def test_start_logs_where_it_went_and_why_others_left_out(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    await _house(hass)

    with caplog.at_level(logging.INFO, logger="custom_components.supernotify.live"):
        await _live(
            hass,
            "live_start",
            {
                "tracker_id": "oven",
                "message": "Preheating",
                "target": ["person.alice", "person.nobody", "light.kitchen"],
            },
        )

    (line,) = [r.getMessage() for r in caplog.records if "started on" in r.getMessage()]
    assert f"started on ['{IPHONE}']" in line
    assert f"'{OLD_IPHONE}': \"can't show one, iOS 16.4\"" in line
    assert "'person.nobody': 'not an enabled recipient'" in line
    assert "'light.kitchen': 'not a person or mobile app'" in line


async def test_start_leaves_out_snoozed_devices(hass: HomeAssistant, caplog: pytest.LogCaptureFixture) -> None:
    house = await _house(hass)
    _engine(hass).context.snoozer.register_snooze(
        CommandType.SNOOZE, QualifiedTargetType.MOBILE, PIXEL, RecipientType.USER, "person.bob", dt.timedelta(hours=1)
    )

    with caplog.at_level(logging.INFO, logger="custom_components.supernotify.live"):
        response = await _live(hass, "live_start", {"tracker_id": "oven", "message": "Preheating"})

    assert response["targets"] == [IPHONE]
    assert [c.service for c in _pushes(house)] == [IPHONE]
    assert f"'{PIXEL}': 'snoozed'" in caplog.text


async def test_start_with_no_device_left_is_a_warning(hass: HomeAssistant, caplog: pytest.LogCaptureFixture) -> None:
    await _house(hass)

    with pytest.raises(ServiceValidationError):
        await _live(hass, "live_start", {"tracker_id": "oven", "message": "Preheating", "target": ["person.nobody"]})

    (record,) = [r for r in caplog.records if "not started" in r.getMessage()]
    assert record.levelno == logging.WARNING
    assert "'person.nobody': 'not an enabled recipient'" in record.getMessage()


# devices nobody is using, as for a notification

WATCH = "mobile_app_bob_watch"
WATCH_SENSOR = "binary_sensor.bob_watch_on_body"


async def _house_with_watch(hass: HomeAssistant, **device: Any) -> House:
    house = House(
        users={"bob": "bob"},
        android_apps={"bob_pixel": "bob", "bob_watch": "bob"},
        os_versions={"bob_pixel": "16", "bob_watch": "16"},
        alexa_per_area=False,
    )
    await house.setup(hass)
    recipient = _engine(hass).context.people_registry.people["person.bob"]
    recipient.mobile_devices[WATCH] |= {"in_use_entity": WATCH_SENSOR, **device}
    hass.states.async_set(WATCH_SENSOR, "off")
    return house


async def test_start_leaves_out_devices_not_in_use(hass: HomeAssistant, caplog: pytest.LogCaptureFixture) -> None:
    house = await _house_with_watch(hass)

    with caplog.at_level(logging.INFO, logger="custom_components.supernotify.live"):
        response = await _live(hass, "live_start", {"tracker_id": "vacuum", "message": "Cleaning"})

    assert response["targets"] == [PIXEL]
    assert [c.service for c in _pushes(house)] == [PIXEL]
    assert f"'{WATCH}': 'not in use, {WATCH_SENSOR} off'" in caplog.text


@pytest.mark.parametrize(("device", "call"), [({}, {"include_idle_devices": True}), ({"send_when_idle": True}, {})])
async def test_start_to_devices_not_in_use_when_asked(
    hass: HomeAssistant, device: dict[str, Any], call: dict[str, Any]
) -> None:
    await _house_with_watch(hass, **device)

    response = await _live(hass, "live_start", {"tracker_id": "vacuum", "message": "Cleaning", **call})

    assert response["targets"] == [PIXEL, WATCH]


async def test_start_needs_mobile_push_switched_on(hass: HomeAssistant) -> None:
    await _house(hass)
    _engine(hass).context.delivery_registry.transports["mobile_push"].enabled = False

    with pytest.raises(ServiceValidationError) as e:
        await _live(hass, "live_start", {"tracker_id": "oven", "message": "Preheating"})
    assert e.value.translation_key == "live_unavailable"


async def test_tracker_needed_on_every_call(hass: HomeAssistant) -> None:
    await _house(hass)

    for action, data in (
        ("live_start", {"message": "Preheating"}),
        ("live_update", {"progress": 10}),
        ("live_end", {}),
    ):
        with pytest.raises(vol.Invalid):
            await _live(hass, action, data)


@pytest.mark.parametrize("tracker_id", ["01JF8Z6T3R7Q9W2E4N5M6K8P0A", "has space", "dotted.id/and more", "x" * 200])
async def test_tracker_id_is_free_form(hass: HomeAssistant, tracker_id: str) -> None:
    house = await _house(hass)

    response = await _live(hass, "live_start", {"tracker_id": tracker_id, "message": "Preheating"})

    assert response["tracker_id"] == tracker_id
    # always a tag iOS takes
    tag = _pushes(house, IPHONE)[0].data["data"]["tag"]
    assert re.fullmatch(r"[A-Za-z0-9_-]{1,64}", tag)


async def test_tracker_device_must_be_known_at_the_start(hass: HomeAssistant) -> None:
    await _house(hass)

    with pytest.raises(ServiceValidationError) as e:
        await _live(hass, "live_start", {"tracker_device_id": "0" * 32, "message": "Preheating"})
    assert e.value.translation_key == "live_unknown_device"


def _appliance(hass: HomeAssistant, name: str = "oven") -> str:
    entry = MockConfigEntry(domain="test")
    entry.add_to_hass(hass)
    return dr.async_get(hass).async_get_or_create(config_entry_id=entry.entry_id, identifiers={("test", name)}).id


async def test_tracker_device_alone_or_with_ids_for_more_than_one(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    house = await _house(hass)
    device_id = _appliance(hass)

    await _live(hass, "live_start", {"tracker_device_id": device_id, "message": "Cleaning"})
    await _live(hass, "live_start", {"tracker_device_id": device_id, "tracker_id": "dock", "message": "Emptying"})
    await _live(hass, "live_start", {"tracker_id": "dock", "message": "Another dock"})

    tags = {c.data["data"]["tag"] for c in _pushes(house, IPHONE)}
    assert len(tags) == 3
    assert device_id in tags
    by_device = await _live(hass, "live_status", {"tracker_device_id": device_id})
    assert [a.get("tracker_id") for a in by_device["live"]] == [None, "dock"]

    # a device gone mid cycle still lets its activity be updated and ended
    dr.async_get(hass).async_remove_device(device_id)
    await _later(hass, freezer, START_SETTLE)
    response = await _live(hass, "live_end", {"tracker_device_id": device_id})
    assert response == {"tracker_device_id": device_id, "state": "closed", "targets": [IPHONE, PIXEL]}


async def test_targets_only_on_the_start(hass: HomeAssistant) -> None:
    await _house(hass)

    with pytest.raises(vol.Invalid):
        await _live(hass, "live_update", {"tracker_id": "oven", "target": ["person.alice"]})


# updates


async def test_update_held_while_it_opens_then_only_the_latest_sent(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    house = await _house(hass)
    await _live(hass, "live_start", {"tracker_id": "oven", "title": "Oven", "message": "Preheating"})
    house.service_calls.clear()

    response = await _live(hass, "live_update", {"tracker_id": "oven", "progress": 10})
    await _live(hass, "live_update", {"tracker_id": "oven", "progress": 20, "message": "Hot air"})

    assert response["held"] is True
    assert _pushes(house) == []

    await _later(hass, freezer, START_SETTLE)

    (push,) = _pushes(house, IPHONE)
    assert push.data["message"] == "Hot air"
    assert push.data["title"] == "Oven"
    assert push.data["data"]["progress"] == 20


async def test_update_keeps_what_it_leaves_out(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    house = await _house(hass)
    await _started(hass, house, freezer, url="/dashboard-kitchen", icon="mdi:stove")

    await _live(hass, "live_update", {"tracker_id": "oven", "progress": 40})

    (push,) = _pushes(house, PIXEL)
    assert push.data["title"] == "Oven"
    assert push.data["message"] == "Preheating"
    data = push.data["data"]
    assert data["progress"] == 40
    assert data["progress_max"] == 100
    # tapping it goes on working on iOS only if it's sent each time
    assert data["url"] == "/dashboard-kitchen"
    assert data["clickAction"] == "/dashboard-kitchen"
    assert data["notification_icon"] == "mdi:stove"
    assert data["critical_text"] == "40%"
    assert "chronometer" not in data


async def test_update_with_finish_time_counts_down(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    house = await _house(hass)
    await _started(hass, house, freezer)
    finish = dt_util.utcnow() + dt.timedelta(minutes=40)

    await _live(hass, "live_update", {"tracker_id": "oven", "progress": 40, "finish_at": finish.isoformat()})

    data = _pushes(house, IPHONE)[0].data["data"]
    assert data["chronometer"] is True
    assert data["when"] == int(finish.timestamp())
    # the chip shows the countdown
    assert "critical_text" not in data


async def test_finish_time_from_the_form_is_in_home_assistants_zone(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    await hass.config.async_set_time_zone("Europe/Paris")
    house = await _house(hass)
    await _started(hass, house, freezer)

    await _live(hass, "live_update", {"tracker_id": "oven", "finish_at": "2026-10-07 12:15:00"})

    finish = dt.datetime(2026, 10, 7, 10, 15, tzinfo=dt.UTC)
    assert _pushes(house, IPHONE)[0].data["data"]["when"] == int(finish.timestamp())


async def test_update_of_unknown_activity_is_an_error(hass: HomeAssistant) -> None:
    await _house(hass)

    with pytest.raises(ServiceValidationError) as e:
        await _live(hass, "live_update", {"tracker_id": "oven", "progress": 40})
    assert e.value.translation_key == "live_not_started"


async def test_updates_go_where_the_start_went(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    house = await _house(hass)
    await _live(hass, "live_start", {"tracker_id": "oven", "message": "Preheating", "target": ["person.bob"]})
    await _later(hass, freezer, START_SETTLE)
    house.service_calls.clear()

    await _live(hass, "live_update", {"tracker_id": "oven", "progress": 40})

    assert [c.service for c in _pushes(house)] == [PIXEL]


# ending and closing


async def test_end_with_new_message_shows_it_then_closes(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    house = await _house(hass)
    await _started(hass, house, freezer, progress=90)

    response = await _live(hass, "live_end", {"tracker_id": "oven", "message": "Oven is finished"})

    assert response["state"] == "ending"
    (final,) = _pushes(house, IPHONE)
    assert final.data["message"] == "Oven is finished"
    assert "progress" not in final.data["data"]
    assert "critical_text" not in final.data["data"]
    house.service_calls.clear()

    await _later(hass, freezer, GRACE_PERIOD_DEFAULT)

    (clear,) = _pushes(house, IPHONE)
    assert clear.data == {"message": "clear_notification", "data": {"tag": OVEN}}
    assert _engine(hass).live.activities[OVEN].state == "closed"


async def test_end_with_nothing_new_closes_at_once(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    house = await _house(hass)
    await _started(hass, house, freezer)

    response = await _live(hass, "live_end", {"tracker_id": "oven"})

    assert response["state"] == "closed"
    assert [c.data["message"] for c in _pushes(house)] == ["clear_notification", "clear_notification"]


async def test_end_with_grace_period_given(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    house = await _house(hass)
    await _started(hass, house, freezer)

    await _live(hass, "live_end", {"tracker_id": "oven", "grace_period": {"minutes": 15}})
    await _later(hass, freezer, dt.timedelta(minutes=14))

    assert _engine(hass).live.activities[OVEN].state == "ending"

    await _later(hass, freezer, dt.timedelta(minutes=1))

    assert _engine(hass).live.activities[OVEN].state == "closed"


async def test_end_with_no_grace_period_closes_at_once_whatever_it_says(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, caplog: pytest.LogCaptureFixture
) -> None:
    # as when the end is told by a notification of its own
    house = await _house(hass)
    await _started(hass, house, freezer)

    with caplog.at_level(logging.INFO, logger="custom_components.supernotify.live"):
        response = await _live(
            hass, "live_end", {"tracker_id": "oven", "message": "Oven is finished", "grace_period": 0}
        )

    assert response["state"] == "closed"
    assert [c.data["message"] for c in _pushes(house)] == ["clear_notification", "clear_notification"]
    assert "oven ended, closed at once, no grace period given" in caplog.text


async def test_end_while_opening_closes_at_once(hass: HomeAssistant) -> None:
    house = await _house(hass)
    await _live(hass, "live_start", {"tracker_id": "oven", "message": "Preheating"})
    await _live(hass, "live_update", {"tracker_id": "oven", "progress": 10})
    house.service_calls.clear()

    # a final update could be taken by the iPhone as another start
    response = await _live(hass, "live_end", {"tracker_id": "oven", "message": "Oven is finished"})

    assert response["state"] == "closed"
    assert {c.data["message"] for c in _pushes(house)} == {"clear_notification"}


async def test_late_update_does_not_open_it_again(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    house = await _house(hass)
    await _started(hass, house, freezer)
    await _live(hass, "live_end", {"tracker_id": "oven"})
    house.service_calls.clear()

    response = await _live(hass, "live_update", {"tracker_id": "oven", "progress": 100})

    assert response["dropped"] is True
    assert _pushes(house) == []


async def test_closed_activity_forgotten_later(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    house = await _house(hass)
    await _started(hass, house, freezer)
    await _live(hass, "live_end", {"tracker_id": "oven"})

    await _later(hass, freezer, CLOSED_KEEP)

    assert "oven" not in _engine(hass).live.activities


async def test_stale_activity_closed_with_end_unknown(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    house = await _house(hass)
    await _started(hass, house, freezer)

    await _later(hass, freezer, STALE_TIMEOUT_DEFAULT)

    (final,) = _pushes(house, IPHONE)
    assert final.data["message"] == "Ended, but the end wasn't reported"
    assert _engine(hass).live.activities[OVEN].end_reason == "stale"
    house.service_calls.clear()

    await _later(hass, freezer, GRACE_PERIOD_DEFAULT)

    assert [c.data["message"] for c in _pushes(house, IPHONE)] == ["clear_notification"]


async def test_stale_timeout_from_the_start(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    house = await _house(hass)
    await _started(hass, house, freezer, stale_timeout={"hours": 3})

    await _later(hass, freezer, STALE_TIMEOUT_DEFAULT)
    assert _engine(hass).live.activities[OVEN].state == "open"

    await _later(hass, freezer, dt.timedelta(hours=2))
    assert _engine(hass).live.activities[OVEN].end_reason == "stale"


async def test_update_puts_off_going_stale(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    house = await _house(hass)
    await _started(hass, house, freezer)

    await _later(hass, freezer, STALE_TIMEOUT_DEFAULT / 2)
    await _live(hass, "live_update", {"tracker_id": "oven", "progress": 50})
    # past when it would have gone stale with no update
    await _later(hass, freezer, STALE_TIMEOUT_DEFAULT * 3 / 4)

    assert _engine(hass).live.activities[OVEN].state == "open"


async def test_start_again_closes_devices_left_out(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    house = await _house(hass)
    await _started(hass, house, freezer)

    response = await _live(
        hass, "live_start", {"tracker_id": "oven", "message": "Preheating", "target": ["person.bob"]}
    )

    assert response["targets"] == [PIXEL]
    assert [c.data["message"] for c in _pushes(house, IPHONE)] == ["clear_notification"]
    assert [c.data["message"] for c in _pushes(house, PIXEL)] == ["Preheating"]


async def test_start_again_while_ending_keeps_it_open(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    house = await _house(hass)
    await _started(hass, house, freezer)
    await _live(hass, "live_end", {"tracker_id": "oven", "message": "Oven is finished"})

    await _live(hass, "live_start", {"tracker_id": "oven", "message": "Preheating"})
    house.service_calls.clear()
    await _later(hass, freezer, GRACE_PERIOD_DEFAULT)

    # the close due from the end is no longer
    assert _pushes(house) == []
    assert _engine(hass).live.activities[OVEN].state == "open"


# status, and through a restart


async def test_status_reports_what_is_held(hass: HomeAssistant) -> None:
    await _house(hass)
    await _live(hass, "live_start", {"tracker_id": "oven", "title": "Oven", "message": "Preheating", "progress": 5})
    await _live(hass, "live_start", {"tracker_id": "washer", "message": "Washing"})

    one = await _live(hass, "live_status", {"tracker_id": "oven"})
    every = await _live(hass, "live_status", {})

    (oven,) = one["live"]
    assert oven["state"] == "open"
    assert oven["targets"] == [IPHONE, PIXEL]
    assert oven["content"] == {"title": "Oven", "message": "Preheating", "progress": 5}
    assert sorted(a["tracker_id"] for a in every["live"]) == ["oven", "washer"]


async def test_source_of_start_kept_but_not_sent(hass: HomeAssistant, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    house = await _house(hass)
    source = {"integration": "appliance_autonotify", "name": "Oven <b>", "external_event": {"system": "<b>", "id": "1"}}

    await _live(hass, "live_start", {"tracker_id": "oven", "message": "Preheating", "source": source})

    # in the same form as for a notification, less what isn't valid
    expected = {"caller": {"integration": "appliance_autonotify"}, "origin": {"name": "Oven b"}}
    ((held,), pushes) = (await _live(hass, "live_status", {}))["live"], _pushes(house)
    assert held["source"] == expected
    assert pushes
    assert all("appliance_autonotify" not in str(p.data) for p in pushes)
    assert f"source {expected}" in caplog.text
    restored = LiveActivity.from_dict(held)
    assert restored is not None
    assert restored.source == expected

    # started again without one
    await _live(hass, "live_start", {"tracker_id": "oven", "message": "Preheating", "source": {}})
    assert "source" not in (await _live(hass, "live_status", {}))["live"][0]


@pytest.mark.parametrize("action", ["live_update", "live_end", "live_status"])
async def test_source_only_on_start(hass: HomeAssistant, action: str) -> None:
    await _house(hass)
    await _live(hass, "live_start", {"tracker_id": "oven", "message": "Preheating"})

    with pytest.raises(vol.Invalid):
        await _live(hass, action, {"tracker_id": "oven", "source": "appliance_autonotify"})


async def test_kept_through_a_restart(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    house = await _house(hass)
    await _started(hass, house, freezer, url="/dashboard-kitchen")
    await _live(hass, "live_update", {"tracker_id": "oven", "progress": 40})
    stored = [a.as_dict() for a in _engine(hass).live.activities.values()]
    restored = LiveActivity.from_dict(stored[0])

    entry = hass.config_entries.async_entries(DOMAIN)[0]
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    house.service_calls.clear()

    activity = _engine(hass).live.activities[OVEN]
    assert activity.as_dict() == restored.as_dict() if restored else False
    await _live(hass, "live_update", {"tracker_id": "oven", "progress": 50})
    push = _pushes(house, IPHONE)[0]
    assert push.data["data"]["progress"] == 50
    assert push.data["data"]["url"] == "/dashboard-kitchen"


def test_activity_stored_before_trackers_keeps_its_tag() -> None:
    stored = {
        "id": "dishwasher_device",
        "state": "open",
        "targets": [IPHONE],
        "started_at": dt_util.utcnow().isoformat(),
        "stale_timeout": 3600,
    }

    activity = LiveActivity.from_dict(stored)

    assert activity is not None
    assert activity.key == "dishwasher_device"
    assert companion_data(activity.key, {})["tag"] == "dishwasher_device"


def test_companion_data_final_has_no_bar_or_countdown() -> None:
    content = {"progress": 90, "finish_at": dt_util.utcnow(), "url": "/x"}

    data = companion_data(OVEN, content, final=True)

    assert data["url"] == "/x"
    assert not {"progress", "chronometer", "when", "critical_text"} & set(data)


async def test_open_activity_closed_with_mobile_push_switched_off(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    house = await _house(hass)
    await _started(hass, house, freezer)
    _engine(hass).context.delivery_registry.transports["mobile_push"].enabled = False

    await _live(hass, "live_end", {"tracker_id": "oven"})

    assert sorted(c.service for c in _pushes(house)) == [IPHONE, PIXEL]
    assert {c.data["message"] for c in _pushes(house)} == {"clear_notification"}


async def test_activity_with_no_transport_left_is_closed_with_a_warning(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, caplog: pytest.LogCaptureFixture
) -> None:
    house = await _house(hass)
    await _started(hass, house, freezer)
    del _engine(hass).context.delivery_registry.transports["mobile_push"]

    response = await _live(hass, "live_end", {"tracker_id": "oven"})

    assert response["state"] == "closed"
    assert _pushes(house) == []
    assert "Live activity id oven not sent, no transport for it" in caplog.text


async def test_one_failing_device_does_not_stop_the_others(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    house = await _house(hass)
    hass.services.async_remove("notify", IPHONE)

    await _live(hass, "live_start", {"tracker_id": "oven", "message": "Preheating", "target": [IPHONE, PIXEL]})

    assert [c.service for c in _pushes(house)] == [PIXEL]
    assert f"Live activity not sent to {IPHONE}" in caplog.text
