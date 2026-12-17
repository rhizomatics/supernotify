"""`tracking: confirm_receipt` - an Android device asked to confirm a mobile push arrived, and the
delivery falling back when it doesn't in time (#341)"""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from typing import TYPE_CHECKING, Any, cast
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant.const import STATE_OFF
from homeassistant.core import Event
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util

from custom_components.supernotify import DOMAIN
from custom_components.supernotify.compat import vol
from custom_components.supernotify.device import TrackedDeviceDetails
from custom_components.supernotify.hass_api import HomeAssistantAPI
from custom_components.supernotify.model import SelectionRule
from custom_components.supernotify.schema import CONFIRM_RECEIPT_SCHEMA, DELIVERY_SCHEMA
from custom_components.supernotify.tracking import ReceiptTracker
from custom_components.supernotify.transports.mobile_push import MobilePushTransport
from tests.components.supernotify.ha_testing import async_fire_time_changed, async_mock_service

from .hass_setup_lib import register_mobile_app, set_state

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant, ServiceCall

    from custom_components.supernotify.engine import SupernotifyEngine
    from custom_components.supernotify.notification import Notification

PHONE = "mobile_app_phone01"
PHONE_DEVICE = "device-id_phone01"
TABLET = "mobile_app_tablet01"
TABLET_DEVICE = "device-id_tablet01"
IPHONE = "mobile_app_iphone01"


class Setup:
    def __init__(self, hass: HomeAssistant, calls: dict[str, list[ServiceCall]]) -> None:
        self.hass = hass
        self.calls = calls
        entry = hass.config_entries.async_entries(DOMAIN)[0]
        self.engine: SupernotifyEngine = entry.runtime_data
        self.archive = AsyncMock()
        self.engine.context.archive.archive = self.archive  # type: ignore[method-assign]

    async def notify(self, **data: Any) -> dict[str, Any]:
        response = await self.hass.services.async_call(
            DOMAIN, "notify", {"message": "gate open", **data}, blocking=True, return_response=True
        )
        await self.hass.async_block_till_done()
        assert response is not None
        return dict(response)

    def push_data(self, app: str = "phone01", index: int = -1) -> dict[str, Any]:
        return dict(self.calls[app][index].data.get("data") or {})

    async def receipt(self, tag: str, device_id: str = PHONE_DEVICE) -> None:
        self.hass.bus.async_fire(
            "mobile_app_notification_received", {"tag": tag, "device_id": device_id, "confirmation": True}
        )
        await self.hass.async_block_till_done()

    async def wait(self, seconds: int) -> None:
        async_fire_time_changed(self.hass, dt_util.utcnow() + timedelta(seconds=seconds))
        await self.hass.async_block_till_done()

    def archived(self) -> dict[str, Any]:
        assert self.archive.await_count == 1
        return dict(self.archive.await_args.args[0].contents())


async def _setup(
    hass: HomeAssistant,
    tracking: dict[str, Any] | None = None,
    fallback: list[str] | None = None,
    apps: dict[str, str] | None = None,
) -> Setup:
    push: dict[str, Any] = {"transport": "mobile_push", "fallback": ["backup"] if fallback is None else fallback}
    if tracking is not None:
        push["tracking"] = tracking
    return await _setup_with(hass, {"mobile_push": push, "backup": _generic("b")}, apps)


def _generic(service: str) -> dict[str, Any]:
    return {"transport": "generic", "action": f"test.{service}", "target": ["testy.testy"], "inclusion": "fallback"}


async def _setup_with(
    hass: HomeAssistant,
    deliveries: dict[str, Any],
    apps: dict[str, str] | None = None,
    services: tuple[str, ...] = ("b",),
) -> Setup:
    hass_api = HomeAssistantAPI(hass)
    apps = apps if apps is not None else {"phone01": "Android"}
    for device_name, os_name in apps.items():
        manufacturer = "Apple" if os_name == "iOS" else "Cheapo"
        register_mobile_app(hass_api, os_name=os_name, device_name=device_name, manufacturer=manufacturer)
    assert await async_setup_component(hass, DOMAIN, {DOMAIN: {"delivery": deliveries}})
    await hass.async_block_till_done()
    calls: dict[str, list[ServiceCall]] = {
        name: async_mock_service(hass, "notify", f"mobile_app_{name}") for name in apps
    }
    for service in services:
        calls["backup" if service == "b" else service] = async_mock_service(hass, "test", service)
    return Setup(hass, calls)


CONFIRM: dict[str, Any] = {"confirm_receipt": {"wait": 20}}


def _tag(result: dict[str, Any], delivery: str = "mobile_push") -> str:
    """The tag derived for a notification's delivery when the caller gives none"""
    return f"supernotify_{result['id']}_{delivery}"


async def test_android_device_asked_to_confirm_with_a_derived_tag(hass: HomeAssistant) -> None:
    uut = await _setup(hass, CONFIRM)

    result = await uut.notify()

    data = uut.push_data()
    assert data["confirmation"] is True
    assert data["tag"] == _tag(result)
    assert result["tracking"] == {
        "mobile_push": {
            "confirm_receipt": {
                "status": "pending",
                "wait": 20,
                "when": "none_received",
                "awaited": [PHONE],
                "received": [],
                "missing": [],
            }
        }
    }
    assert uut.archive.await_count == 0  # not until the wait is over


async def test_callers_tag_kept(hass: HomeAssistant) -> None:
    uut = await _setup(hass, CONFIRM)

    await uut.notify(data={"mobile_push_notification_tag": "gate"})
    assert uut.push_data()["tag"] == "gate"

    await uut.receipt("gate")
    assert uut.archived()["tracking"]["mobile_push"]["confirm_receipt"]["status"] == "received"


async def test_receipt_ends_the_wait_early_without_fallback(hass: HomeAssistant) -> None:
    uut = await _setup(hass, CONFIRM)
    result = await uut.notify()

    await uut.receipt(_tag(result))

    archived = uut.archived()
    assert archived["tracking"]["mobile_push"]["confirm_receipt"]["status"] == "received"
    assert archived["tracking"]["mobile_push"]["confirm_receipt"]["received"] == [PHONE]
    await uut.wait(30)
    assert uut.calls["backup"] == []
    assert uut.archive.await_count == 1


async def test_receipt_before_the_wait_starts_counts(hass: HomeAssistant) -> None:
    uut = await _setup(hass, CONFIRM)

    async def receipt_on_send(call: ServiceCall) -> None:
        uut.calls["phone01"].append(call)
        # straight away, while the notification is still being delivered
        await uut.engine.context.receipts.on_receipt(
            Event("mobile_app_notification_received", {"tag": call.data["data"]["tag"], "device_id": PHONE_DEVICE})
        )

    hass.services.async_register("notify", PHONE, receipt_on_send)

    result = await uut.notify()

    assert result["tracking"]["mobile_push"]["confirm_receipt"]["status"] == "received"
    assert uut.archived()["tracking"]["mobile_push"]["confirm_receipt"]["received"] == [PHONE]
    await uut.wait(30)
    assert uut.calls["backup"] == []


async def test_no_receipt_falls_back(hass: HomeAssistant) -> None:
    uut = await _setup(hass, CONFIRM)
    await uut.notify()

    await uut.wait(10)
    assert uut.calls["backup"] == []
    assert uut.archive.await_count == 0

    await uut.wait(25)
    assert len(uut.calls["backup"]) == 1
    archived = uut.archived()
    assert archived["outcome"] == "fallback_delivery"
    assert archived["delivery_provenance"]["backup"]["enabled_by"] == ["fallback:mobile_push"]
    assert archived["tracking"]["mobile_push"]["confirm_receipt"]["status"] == "no_receipt"
    assert archived["tracking"]["mobile_push"]["confirm_receipt"]["missing"] == [PHONE]
    assert "backup" not in archived["tracking"]  # a fallback isn't followed up itself
    assert uut.engine.context.delivery_registry.deliveries["backup"].last_outcome == "success"


async def test_no_fallback_configured_only_recorded(hass: HomeAssistant) -> None:
    uut = await _setup(hass, CONFIRM, fallback=[])
    await uut.notify()

    await uut.wait(30)

    assert uut.calls["backup"] == []
    archived = uut.archived()
    assert archived["tracking"]["mobile_push"]["confirm_receipt"]["status"] == "no_receipt"
    assert archived["outcome"] == "success"


async def test_receipt_with_another_tag_or_device_ignored(hass: HomeAssistant) -> None:
    uut = await _setup(hass, CONFIRM)
    result = await uut.notify()

    await uut.receipt("something_else")
    await uut.receipt(_tag(result), device_id="device-id_unknown")
    hass.bus.async_fire("mobile_app_notification_received", {"confirmation": True})
    await hass.async_block_till_done()
    assert uut.archive.await_count == 0

    await uut.wait(30)
    assert len(uut.calls["backup"]) == 1


@pytest.mark.parametrize(
    ("when", "fallback"),
    [("none_received", False), ("any_missing", True)],
)
async def test_when_one_of_two_devices_confirms(hass: HomeAssistant, when: str, fallback: bool) -> None:
    uut = await _setup(hass, {"confirm_receipt": {"when": when}}, apps={"phone01": "Android", "tablet01": "Android"})
    result = await uut.notify()
    assert uut.push_data("tablet01")["confirmation"] is True

    await uut.receipt(_tag(result))
    await uut.wait(30)

    assert len(uut.calls["backup"]) == (1 if fallback else 0)
    receipt = uut.archived()["tracking"]["mobile_push"]["confirm_receipt"]
    assert receipt["awaited"] == [PHONE, TABLET]
    assert receipt["received"] == [PHONE]
    assert receipt["missing"] == ([TABLET] if fallback else [])


async def test_any_missing_met_when_all_confirm(hass: HomeAssistant) -> None:
    uut = await _setup(
        hass, {"confirm_receipt": {"when": "any_missing"}}, apps={"phone01": "Android", "tablet01": "Android"}
    )
    result = await uut.notify()
    tag = _tag(result)

    await uut.receipt(tag)
    assert uut.archive.await_count == 0
    await uut.receipt(tag, TABLET_DEVICE)

    assert uut.archived()["tracking"]["mobile_push"]["confirm_receipt"]["status"] == "received"


async def test_ios_device_not_asked(hass: HomeAssistant) -> None:
    uut = await _setup(hass, CONFIRM, apps={"phone01": "Android", "iphone01": "iOS"})

    await uut.notify()

    assert "confirmation" not in uut.push_data("iphone01")
    assert "tag" not in uut.push_data("iphone01")
    assert uut.push_data()["confirmation"] is True


async def test_only_ios_devices_archived_straight_away(hass: HomeAssistant) -> None:
    uut = await _setup(hass, CONFIRM, apps={"iphone01": "iOS"})

    result = await uut.notify()

    assert "tracking" not in result
    assert uut.archive.await_count == 1


def _in_use_sensor(uut: Setup, state: str) -> None:
    """An in-use sensor for phone01, as the companion app registers it"""
    hass_api = uut.engine.context.hass_api
    device = hass_api.devices.mobile_app_by_id(PHONE)
    assert device is not None
    entry = er.async_get(uut.hass).async_get_or_create(
        "binary_sensor",
        "mobile_app",
        "abcd_active",
        suggested_object_id="phone01_active",
        device_id=device.device_id,
    )
    set_state(hass_api, entry.entity_id, state)
    hass_api.devices.build_mobile_app_cache()


async def test_inactive_device_not_asked_by_default(hass: HomeAssistant) -> None:
    uut = await _setup(hass, CONFIRM)
    _in_use_sensor(uut, STATE_OFF)

    result = await uut.notify(include_idle_devices=True)

    assert "confirmation" not in uut.push_data()
    assert "tracking" not in result


async def test_devices_include_overrides_the_inactive_default(hass: HomeAssistant) -> None:
    uut = await _setup(hass, {"confirm_receipt": {"devices": {"include": [PHONE]}}})
    _in_use_sensor(uut, STATE_OFF)

    await uut.notify(include_idle_devices=True)

    assert uut.push_data()["confirmation"] is True


async def test_devices_exclude_by_mobile_app_id(hass: HomeAssistant) -> None:
    uut = await _setup(
        hass,
        {"confirm_receipt": {"devices": {"exclude": ["mobile_app_tab.*"]}}},
        apps={"phone01": "Android", "tablet01": "Android"},
    )

    await uut.notify()

    assert uut.push_data()["confirmation"] is True
    assert "confirmation" not in uut.push_data("tablet01")


async def test_device_without_a_companion_app_id_not_asked(hass: HomeAssistant) -> None:
    uut = await _setup(hass, CONFIRM)
    transport = uut.engine.context.delivery_registry.transports["mobile_push"]
    target_data: dict[str, Any] = {}

    assert (
        cast("MobilePushTransport", transport)._ask_for_receipt(
            Mock(notification_id="n1"),
            SelectionRule(None),
            TrackedDeviceDetails(device_id="abc", mobile_app_id=PHONE, identifiers={("other", "x")}),
            target_data,
        )
        is None
    )

    assert target_data == {}
    assert uut.engine.context.receipts._waits == {}


async def test_clear_notification_not_tracked(hass: HomeAssistant) -> None:
    uut = await _setup(hass, CONFIRM)

    result = await uut.notify(data={"mobile_push_notification_tag": "gate", "mobile_push_clear_notification": True})

    assert "confirmation" not in uut.push_data()
    assert "tracking" not in result


async def test_android_commands_not_asked_to_confirm(hass: HomeAssistant) -> None:
    uut = await _setup(hass, CONFIRM)

    await uut.notify(data={"mobile_push_command_dnd": "off"})

    command, notification = (dict(c.data) for c in uut.calls["phone01"])
    assert command["message"] == "command_dnd"
    assert "confirmation" not in (command.get("data") or {})
    assert notification["data"]["confirmation"] is True


async def test_call_level_tracking_replaces_the_deliverys(hass: HomeAssistant) -> None:
    uut = await _setup(hass, CONFIRM)

    result = await uut.notify(tracking={"confirm_receipt": {"wait": 60, "when": "any_missing"}})

    receipt = result["tracking"]["mobile_push"]["confirm_receipt"]
    assert receipt["wait"] == 60
    assert receipt["when"] == "any_missing"
    await uut.wait(30)
    assert uut.calls["backup"] == []
    await uut.wait(65)
    assert len(uut.calls["backup"]) == 1


async def test_call_level_false_switches_it_off(hass: HomeAssistant) -> None:
    uut = await _setup(hass, CONFIRM)

    result = await uut.notify(tracking={"confirm_receipt": False})

    assert "confirmation" not in uut.push_data()
    assert "tracking" not in result
    assert uut.archive.await_count == 1


async def test_call_level_tracking_without_confirm_receipt_keeps_the_deliverys(hass: HomeAssistant) -> None:
    uut = await _setup(hass, CONFIRM)

    result = await uut.notify(tracking={})

    assert result["tracking"]["mobile_push"]["confirm_receipt"]["wait"] == 20


async def test_call_level_bare_confirm_receipt_uses_defaults(hass: HomeAssistant) -> None:
    uut = await _setup(hass)

    result = await uut.notify(tracking={"confirm_receipt": None})

    assert result["tracking"]["mobile_push"]["confirm_receipt"]["wait"] == 20
    assert result["tracking"]["mobile_push"]["confirm_receipt"]["when"] == "none_received"


async def test_call_level_tracking_does_not_select_deliveries(hass: HomeAssistant) -> None:
    uut = await _setup(hass)

    await uut.notify(delivery=["backup"], tracking={"confirm_receipt": None})

    assert uut.calls["phone01"] == []
    assert uut.archive.await_count == 1


async def test_not_tracked_without_confirm_receipt(hass: HomeAssistant) -> None:
    uut = await _setup(hass)

    result = await uut.notify()

    assert "confirmation" not in uut.push_data()
    assert "tracking" not in result
    assert uut.archive.await_count == 1


async def test_simulated_notification_not_tracked(hass: HomeAssistant) -> None:
    uut = await _setup(hass, CONFIRM)

    result = await uut.notify(dry_run="simulate")

    assert uut.calls["phone01"] == []
    assert "tracking" not in result
    assert uut.engine.context.receipts._waits == {}


async def test_dupe_not_tracked(hass: HomeAssistant) -> None:
    uut = await _setup(hass, CONFIRM)
    first = await uut.notify()
    await uut.receipt(_tag(first))

    second = await uut.notify()

    assert len(uut.calls["phone01"]) == 1
    assert "tracking" not in second
    assert uut.engine.context.receipts._waits == {}
    assert uut.archive.await_count == 2


async def test_fallback_delivery_not_tracked(hass: HomeAssistant) -> None:
    """A mobile_push delivery called as another's fallback isn't asked to confirm"""
    register_mobile_app(HomeAssistantAPI(hass), os_name="Android", device_name="phone01", manufacturer="Cheapo")
    deliveries = {
        "alexa": {"transport": "generic", "action": "test.a", "target": ["testy.testy"], "fallback": ["mobile_push"]},
        "mobile_push": {"transport": "mobile_push", "inclusion": "fallback", "tracking": CONFIRM},
    }
    assert await async_setup_component(hass, DOMAIN, {DOMAIN: {"delivery": deliveries}})
    await hass.async_block_till_done()
    phone = async_mock_service(hass, "notify", PHONE)

    async def fail(_call: ServiceCall) -> None:
        raise vol.Invalid("down")

    hass.services.async_register("test", "a", fail)
    uut = Setup(hass, {"phone01": phone})

    result = await uut.notify(delivery=["alexa"])

    assert len(phone) == 1
    assert "confirmation" not in uut.push_data()
    assert "tracking" not in result
    assert uut.archive.await_count == 1


async def test_unload_abandons_waits_without_fallback(hass: HomeAssistant) -> None:
    uut = await _setup(hass, CONFIRM)
    await uut.notify()

    entry = hass.config_entries.async_entries(DOMAIN)[0]
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()

    assert uut.calls["backup"] == []
    assert uut.archived()["tracking"]["mobile_push"]["confirm_receipt"]["status"] == "abandoned"
    await uut.wait(30)
    assert uut.archive.await_count == 1


def test_confirm_receipt_defaults() -> None:
    assert CONFIRM_RECEIPT_SCHEMA({}) == {"wait": 20, "devices": {"exclude": ["inactive"]}, "when": "none_received"}


@pytest.mark.parametrize(
    "conf",
    [{"wait": 4}, {"wait": 601}, {"when": "sometimes"}, {"devices": {"only": ["x"]}}, {"timeout": 5}],
)
def test_confirm_receipt_rejects(conf: dict[str, Any]) -> None:
    with pytest.raises(vol.Invalid):
        CONFIRM_RECEIPT_SCHEMA(conf)


def test_delivery_takes_tracking() -> None:
    conf = DELIVERY_SCHEMA({"transport": "mobile_push", "tracking": {"confirm_receipt": None}})
    assert conf["tracking"] == {"confirm_receipt": None}
    assert DELIVERY_SCHEMA({"transport": "mobile_push", "tracking": {"confirm_receipt": False}})["tracking"] == {
        "confirm_receipt": False
    }
    with pytest.raises(vol.Invalid):
        DELIVERY_SCHEMA({"transport": "mobile_push", "tracking": {"confirm_reciept": None}})


async def test_failed_push_falls_back_once(hass: HomeAssistant) -> None:
    """A push that errors falls back straight away, and not again when no receipt comes"""
    uut = await _setup_with(
        hass,
        {
            "mobile_push": {"transport": "mobile_push", "fallback": ["backup", "c"], "tracking": CONFIRM},
            "backup": _generic("b"),
            "c": _generic("c"),
        },
        services=("b", "c"),
    )

    async def down(_call: ServiceCall) -> None:
        raise HomeAssistantError("fcm down")

    hass.services.async_register("notify", PHONE, down)

    result = await uut.notify()
    assert len(uut.calls["backup"]) == 1
    assert "tracking" not in result  # a device the push failed for isn't waited for

    await uut.wait(30)
    assert len(uut.calls["backup"]) == 1
    assert uut.calls["c"] == []
    assert uut.archive.await_count == 1


async def test_no_second_fallback_from_a_delivery_that_already_fell_back(hass: HomeAssistant) -> None:
    uut = await _setup(hass, CONFIRM)
    await uut.notify()
    notification = uut.engine.last_notification
    assert notification is not None
    notification._fell_back_from.add("mobile_push")

    await uut.wait(30)

    assert uut.calls["backup"] == []
    assert uut.archived()["tracking"]["mobile_push"]["confirm_receipt"]["status"] == "no_receipt"


async def test_fallback_logged_with_its_reason(hass: HomeAssistant, caplog: pytest.LogCaptureFixture) -> None:
    uut = await _setup(hass, CONFIRM)
    await uut.notify()

    with caplog.at_level(logging.INFO):
        await uut.wait(30)

    assert "Delivery mobile_push was not confirmed as received, falling back to backup" in caplog.text


async def test_timer_due_as_a_receipt_finishes_the_wait(hass: HomeAssistant) -> None:
    uut = await _setup(hass, CONFIRM)
    result = await uut.notify()
    receipts = uut.engine.context.receipts
    wait = receipts._waits[result["id"]]["mobile_push"]

    await receipts.on_receipt(
        Event("mobile_app_notification_received", {"tag": _tag(result), "device_id": PHONE_DEVICE})
    )
    await receipts._expired(wait, dt_util.utcnow())  # already queued when the receipt came in

    assert uut.calls["backup"] == []
    assert uut.archived()["tracking"]["mobile_push"]["confirm_receipt"]["status"] == "received"


async def test_timer_due_after_unload(hass: HomeAssistant) -> None:
    uut = await _setup(hass, CONFIRM)
    result = await uut.notify()
    receipts = uut.engine.context.receipts
    wait = receipts._waits[result["id"]]["mobile_push"]

    receipts.abandon()
    await hass.async_block_till_done()
    await receipts._expired(wait, dt_util.utcnow())

    assert uut.calls["backup"] == []
    assert uut.archived()["tracking"]["mobile_push"]["confirm_receipt"]["status"] == "abandoned"


async def test_unload_while_falling_back_archives_once() -> None:
    hass_api = Mock()
    receipts = ReceiptTracker(hass_api)
    notification = Mock(id="n1", tracking={})
    done = AsyncMock()

    async def no_receipt(_notification: Notification, _delivery: str) -> None:
        receipts.abandon()  # unloaded while the fallback is being sent

    receipts.expect("n1", "mobile_push", CONFIRM_RECEIPT_SCHEMA({}), "t", PHONE_DEVICE, PHONE)
    assert receipts.start(notification, no_receipt, done)
    wait = receipts._waits["n1"]["mobile_push"]

    await receipts._expired(wait, dt_util.utcnow())

    hass_api.create_task.assert_called_once()
    hass_api.create_task.call_args.args[0].close()  # the archiving scheduled by abandon()
    done.assert_not_awaited()  # not again once the fallback is over


async def test_nothing_waited_for_once_unloaded(hass: HomeAssistant) -> None:
    uut = await _setup(hass, CONFIRM)
    receipts = uut.engine.context.receipts
    receipts.abandon()
    assert receipts.closed

    receipts.expect("n1", "mobile_push", CONFIRM_RECEIPT_SCHEMA({}), "t", PHONE_DEVICE, PHONE)
    assert receipts._waits == {}
    assert not receipts.start(Mock(id="n1"), AsyncMock(), AsyncMock())
    receipts.forget_device("n1", "mobile_push", PHONE_DEVICE)

    await uut.notify()
    assert uut.archive.await_count == 1


async def test_late_fallback_records_only_the_fallback(hass: HomeAssistant) -> None:
    """A newer notification's outcome on another delivery isn't overwritten by an older one's late fallback"""
    uut = await _setup_with(
        hass,
        {
            "mobile_push": {"transport": "mobile_push", "fallback": ["backup"], "tracking": CONFIRM},
            # with a fallback of its own, so it waits for its action and sees the error
            "other": {
                "transport": "generic",
                "action": "test.o",
                "target": ["testy.testy"],
                "inclusion": "default",
                "fallback": ["none"],
            },
            "backup": _generic("b"),
        },
    )
    up = True

    async def other(_call: ServiceCall) -> None:
        if not up:
            raise HomeAssistantError("down")

    hass.services.async_register("test", "o", other)
    registry = uut.engine.context.delivery_registry.deliveries

    await uut.notify()
    up = False
    await uut.notify(message="second", tracking={"confirm_receipt": False})
    assert registry["other"].last_outcome == "error"

    await uut.wait(30)

    assert len(uut.calls["backup"]) == 1
    assert registry["backup"].last_outcome == "success"
    assert registry["other"].last_outcome == "error"


async def test_each_delivery_falls_back_when_its_own_wait_runs_out(hass: HomeAssistant) -> None:
    uut = await _setup_with(
        hass,
        {
            "push_a": {
                "transport": "mobile_push",
                "target": [PHONE],
                "target_usage": "fixed",
                "fallback": ["backup"],
                "tracking": {"confirm_receipt": {"wait": 5}},
            },
            "push_b": {
                "transport": "mobile_push",
                "target": [TABLET],
                "target_usage": "fixed",
                "tracking": {"confirm_receipt": {"wait": 600}},
            },
            "backup": _generic("b"),
        },
        apps={"phone01": "Android", "tablet01": "Android"},
    )
    await uut.notify(delivery=["push_a", "push_b"])

    await uut.wait(10)
    assert len(uut.calls["backup"]) == 1  # not held up by push_b's wait
    assert uut.archive.await_count == 0  # archived once push_b's wait is over too

    await uut.wait(700)
    tracking = uut.archived()["tracking"]
    assert tracking["push_a"]["confirm_receipt"]["status"] == "no_receipt"
    assert tracking["push_b"]["confirm_receipt"]["status"] == "no_receipt"
    assert len(uut.calls["backup"]) == 1


async def test_two_deliveries_to_one_phone_have_their_own_tags(hass: HomeAssistant) -> None:
    uut = await _setup_with(
        hass,
        {
            "push_a": {"transport": "mobile_push", "fallback": ["backup"], "tracking": CONFIRM},
            "push_b": {"transport": "mobile_push", "fallback": ["backup"], "tracking": CONFIRM, "data": {"x": 1}},
            "backup": _generic("b"),
        },
    )
    result = await uut.notify(delivery=["push_a", "push_b"])

    assert sorted(c.data["data"]["tag"] for c in uut.calls["phone01"]) == [
        _tag(result, "push_a"),
        _tag(result, "push_b"),
    ]

    await uut.receipt(_tag(result, "push_a"))
    await uut.wait(30)

    tracking = uut.archived()["tracking"]
    assert tracking["push_a"]["confirm_receipt"]["status"] == "received"
    assert tracking["push_b"]["confirm_receipt"]["status"] == "no_receipt"


async def test_not_waited_for_when_data_keys_select_drops_the_request(hass: HomeAssistant) -> None:
    uut = await _setup_with(
        hass,
        {
            "mobile_push": {
                "transport": "mobile_push",
                "fallback": ["backup"],
                "tracking": CONFIRM,
                "options": {"data_keys_select": {"exclude": {"data": {"tag": None, "confirmation": None}}}},
            },
            "backup": _generic("b"),
        },
    )

    result = await uut.notify()

    assert "confirmation" not in uut.push_data()
    assert "tracking" not in result
    await uut.wait(30)
    assert uut.calls["backup"] == []
    assert uut.archive.await_count == 1


@pytest.mark.parametrize(
    ("confirm_receipt", "tracked"),
    [(True, True), (None, True), ({}, True), ("on", True), (False, False), (0, False), ("off", False)],
)
async def test_call_level_confirm_receipt_values(
    hass: HomeAssistant, confirm_receipt: bool | int | str | dict[str, Any] | None, tracked: bool
) -> None:
    uut = await _setup(hass, CONFIRM)

    result = await uut.notify(tracking={"confirm_receipt": confirm_receipt})

    if tracked:
        assert result["tracking"]["mobile_push"]["confirm_receipt"]["wait"] == 20
        assert uut.push_data()["confirmation"] is True
    else:
        assert "tracking" not in result
        assert "confirmation" not in uut.push_data()


@pytest.mark.parametrize("confirm_receipt", [True, 1, "on"])
async def test_delivery_confirm_receipt_true_takes_the_defaults(
    hass: HomeAssistant, confirm_receipt: bool | int | str | dict[str, Any] | None
) -> None:
    uut = await _setup(hass, {"confirm_receipt": confirm_receipt})

    result = await uut.notify()

    assert result["tracking"]["mobile_push"]["confirm_receipt"]["when"] == "none_received"


@pytest.mark.parametrize("confirm_receipt", [False, 0, "off"])
async def test_delivery_confirm_receipt_false_is_off(
    hass: HomeAssistant, confirm_receipt: bool | int | str | dict[str, Any] | None
) -> None:
    uut = await _setup(hass, {"confirm_receipt": confirm_receipt})

    result = await uut.notify()

    assert "tracking" not in result


async def test_device_the_push_failed_for_not_waited_for(hass: HomeAssistant) -> None:
    uut = await _setup(hass, CONFIRM, apps={"phone01": "Android", "tablet01": "Android"})

    async def down(_call: ServiceCall) -> None:
        raise HomeAssistantError("fcm down")

    hass.services.async_register("notify", PHONE, down)

    result = await uut.notify()

    assert result["tracking"]["mobile_push"]["confirm_receipt"]["awaited"] == [TABLET]
    await uut.receipt(_tag(result), TABLET_DEVICE)
    assert uut.archived()["tracking"]["mobile_push"]["confirm_receipt"]["status"] == "received"
    assert uut.calls["backup"] == []


async def test_shared_fallback_called_once_when_waits_run_out_together(hass: HomeAssistant) -> None:
    uut = await _setup_with(
        hass,
        {
            "push_a": {"transport": "mobile_push", "fallback": ["backup"], "tracking": CONFIRM},
            "push_b": {"transport": "mobile_push", "fallback": ["backup"], "tracking": CONFIRM, "data": {"x": 1}},
            "backup": _generic("b"),
        },
    )

    async def slow_backup(call: ServiceCall) -> None:
        await asyncio.sleep(0)  # still being sent as the other wait runs out
        uut.calls["backup"].append(call)

    hass.services.async_register("test", "b", slow_backup)
    await uut.notify(delivery=["push_a", "push_b"])

    await uut.wait(30)

    assert len(uut.calls["backup"]) == 1
    tracking = uut.archived()["tracking"]
    assert tracking["push_a"]["confirm_receipt"]["status"] == "no_receipt"
    assert tracking["push_b"]["confirm_receipt"]["status"] == "no_receipt"


async def test_archived_even_when_falling_back_raises() -> None:
    receipts = ReceiptTracker(Mock())
    notification = Mock(id="n1", tracking={})
    done = AsyncMock()

    async def no_receipt(_notification: Notification, _delivery: str) -> None:
        raise RuntimeError("fallback broke")

    receipts.expect("n1", "mobile_push", CONFIRM_RECEIPT_SCHEMA({}), "t", PHONE_DEVICE, PHONE)
    assert receipts.start(notification, no_receipt, done)

    with pytest.raises(RuntimeError):
        await receipts._expired(receipts._waits["n1"]["mobile_push"], dt_util.utcnow())

    done.assert_awaited_once_with(notification)
    assert receipts._waits == {}
