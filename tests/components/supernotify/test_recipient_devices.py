"""Recipients' devices, as shown under them in the integration - linked to the originals, switched on and off,
added, shared with others, moved and deleted"""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from homeassistant.config_entries import SOURCE_RECONFIGURE, ConfigSubentry, ConfigSubentryData, SubentryFlowResult
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util

from custom_components.supernotify import DOMAIN, async_remove_config_entry_device
from custom_components.supernotify.hass_api import HomeAssistantAPI
from custom_components.supernotify.model import CommandType, QualifiedTargetType, RecipientType
from tests.components.supernotify.ha_testing import MockConfigEntry, async_fire_time_changed

from .hass_setup_lib import register_mobile_app

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant, ServiceCall
    from homeassistant.helpers.device_registry import DeviceEntry

PHONE_APP = "mobile_app_bobs_phone"


def _recipient(name: str, **data: Any) -> ConfigSubentryData:
    return ConfigSubentryData(
        data={"person": f"person.{name}", **data},
        subentry_type="recipient",
        title=f"Recipient - {name.title()}",
        unique_id=f"person.{name}",
    )


async def _entry(
    hass: HomeAssistant,
    *recipients: ConfigSubentryData,
    config: dict[str, Any] | None = None,
    created_at: dt.datetime | None = None,
) -> MockConfigEntry:
    for name in ("bob", "alice"):
        if hass.states.get(f"person.{name}") is None:
            attributes = {"user_id": f"{name}_user", "friendly_name": name.title()}
            hass.states.async_set(f"person.{name}", "home", attributes)
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={"recipients_discovery": False},
        options={},
        subentries_data=list(recipients) or [_recipient("bob"), _recipient("alice")],
    )
    if created_at:
        entry.__dict__["created_at"] = created_at
    entry.add_to_hass(hass)
    assert await async_setup_component(hass, DOMAIN, {DOMAIN: config or {}})
    await hass.async_block_till_done()
    return entry


def _phone(hass: HomeAssistant, name: str = "Bobs Phone", owner: str = "bob") -> DeviceEntry:
    hass_api = HomeAssistantAPI(hass)
    if hass.states.get(f"person.{owner}") is None:
        hass.states.async_set(f"person.{owner}", "home", {"user_id": f"{owner}_user", "friendly_name": owner.title()})
    device = register_mobile_app(hass_api, person=f"person.{owner}", device_name=name)
    assert device is not None
    return device


def _pc(hass: HomeAssistant, **kwargs: Any) -> DeviceEntry:
    """Bob's desktop, with HASS.Agent"""
    other = MockConfigEntry(domain="hass_agent", data={})
    other.add_to_hass(hass)
    return dr.async_get(hass).async_get_or_create(
        config_entry_id=other.entry_id, identifiers={("hass_agent", "desk")}, name="Bobs Desktop", **kwargs
    )


def _subentry(entry: MockConfigEntry, name: str) -> ConfigSubentry:
    return next(s for s in entry.subentries.values() if s.unique_id == f"person.{name}")


def _linked(hass: HomeAssistant, entry: MockConfigEntry, name: str) -> dict[str | None, DeviceEntry]:
    """The devices shown under a recipient, by name"""
    subentry_id = _subentry(entry, name).subentry_id
    return {
        d.name: d
        for d in dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
        if d.config_subentry_id == subentry_id
    }


def _switch(hass: HomeAssistant, device: DeviceEntry, setting: str = "enabled") -> str:
    entity_id = er.async_get(hass).async_get_entity_id("switch", DOMAIN, f"device_{device.id}_{setting}")
    assert entity_id is not None
    return entity_id


async def _turn(hass: HomeAssistant, entity_id: str, to: str) -> None:
    await hass.services.async_call("switch", f"turn_{to}", {"entity_id": entity_id}, blocking=True)
    await hass.async_block_till_done()
    state = hass.states.get(entity_id)
    assert state is not None
    assert state.state == to


async def _change(
    hass: HomeAssistant, entry: MockConfigEntry, name: str, step: str, *inputs: dict[str, Any]
) -> SubentryFlowResult:
    """Choose from the recipient's menu, and fill in the forms after it"""
    flows = hass.config_entries.subentries
    result = await flows.async_init(
        (entry.entry_id, "recipient"),
        context={"source": SOURCE_RECONFIGURE, "subentry_id": _subentry(entry, name).subentry_id},
    )
    assert result["type"] == FlowResultType.MENU
    for user_input in ({"next_step_id": step}, *inputs):
        result = await flows.async_configure(result["flow_id"], user_input)
    await hass.async_block_till_done()
    return result


def _record_pushes(hass: HomeAssistant, *actions: str) -> list[str]:
    pushed: list[str] = []

    async def record(call: ServiceCall) -> None:
        pushed.append(call.service)

    for action in actions:
        hass.services.async_register("notify", action, record)
    return pushed


async def _notify(hass: HomeAssistant, target: str | list[str]) -> None:
    await hass.services.async_call(
        DOMAIN, "notify", {"message": "hello", "target": target, "force_resend": True}, blocking=True
    )
    await hass.async_block_till_done()


async def test_devices_shown_under_recipient_linked_to_original(hass: HomeAssistant) -> None:
    phone = _phone(hass)
    entry = await _entry(hass)

    (linked,) = _linked(hass, entry, "bob").values()
    assert linked.id != phone.id
    assert linked.name == "Bobs Phone"
    assert linked.identifiers == phone.identifiers
    assert not _linked(hass, entry, "alice")
    switch = er.async_get(hass).async_get(_switch(hass, phone))
    assert switch is not None
    assert switch.device_id == linked.id
    assert switch.entity_id == "switch.bobs_phone_notify"

    # the phone is still the one found, not the device linked to it, and stays so on a reload
    for _ in range(2):
        people = entry.runtime_data.context.people_registry
        assert list(people.people["person.bob"].devices) == [phone.id]
        people.refresh_mobile_devices()
        assert list(people.people["person.bob"].devices) == [phone.id]
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
    assert list(_linked(hass, entry, "bob").values()) == [linked]


async def test_switch_off_stored_without_reloading(hass: HomeAssistant) -> None:
    phone = _phone(hass)
    entry = await _entry(hass)
    engine = entry.runtime_data
    pushed = _record_pushes(hass, PHONE_APP)

    await _turn(hass, _switch(hass, phone), "off")
    assert entry.runtime_data is engine
    stored = {"device_id": phone.id, "mobile_app_id": PHONE_APP, "enabled": False}
    assert _subentry(entry, "bob").data["mobile_devices"] == [stored]
    await _notify(hass, "person.bob")
    assert pushed == []

    # and kept on a restart
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.runtime_data is not engine
    assert hass.states.get(_switch(hass, phone)).state == "off"  # type: ignore[union-attr]

    await _turn(hass, _switch(hass, phone), "on")
    await _notify(hass, "person.bob")
    assert pushed == [PHONE_APP]

    # where anything else changed does reload
    engine = entry.runtime_data
    bob = _subentry(entry, "bob")
    hass.config_entries.async_update_subentry(entry, bob, data={**bob.data, "email": "bob@example.com"})
    await hass.async_block_till_done()
    assert entry.runtime_data is not engine


async def test_send_when_idle_only_where_use_is_known(hass: HomeAssistant) -> None:
    phone = _phone(hass)
    laptop = _phone(hass, "Bobs Laptop")
    sensor = "binary_sensor.bobs_laptop_active"
    devices = [{"device_id": laptop.id, "mobile_app_id": "mobile_app_bobs_laptop", "in_use_entity": sensor}]
    entry = await _entry(hass, _recipient("bob", mobile_devices=devices))
    hass.states.async_set(sensor, "off")
    pushed = _record_pushes(hass, PHONE_APP, "mobile_app_bobs_laptop")

    assert er.async_get(hass).async_get_entity_id("switch", DOMAIN, f"device_{phone.id}_send_when_idle") is None
    switch = _switch(hass, laptop, "send_when_idle")
    assert hass.states.get(switch).state == "off"  # type: ignore[union-attr]
    await _notify(hass, "person.bob")
    assert pushed == [PHONE_APP]

    pushed.clear()
    await _turn(hass, switch, "on")
    (stored,) = _subentry(entry, "bob").data["mobile_devices"]
    assert stored["send_when_idle"] is True
    assert stored["in_use_entity"] == sensor
    await _notify(hass, "person.bob")
    assert sorted(pushed) == ["mobile_app_bobs_laptop", PHONE_APP]


def _sensor(
    hass: HomeAssistant, device: DeviceEntry, name: str, state: str = "off", platform: str = "mobile_app"
) -> str:
    """One of a device's own binary sensors"""
    entry = er.async_get(hass).async_get_or_create(
        "binary_sensor",
        platform,
        f"0123abcd_{name}",
        suggested_object_id=f"{device.name} {name}",
        device_id=device.id,
    )
    hass.states.async_set(entry.entity_id, state, {"friendly_name": f"{device.name} {name}"})
    return entry.entity_id


def _select(hass: HomeAssistant, device: DeviceEntry) -> str | None:
    return er.async_get(hass).async_get_entity_id("select", DOMAIN, f"device_{device.id}_in_use_entity")


async def _choose(hass: HomeAssistant, device: DeviceEntry, option: str) -> None:
    data = {"entity_id": _select(hass, device), "option": option}
    await hass.services.async_call("select", "select_option", data, blocking=True)
    await hass.async_block_till_done()


def _idle_switch(hass: HomeAssistant, device: DeviceEntry) -> str | None:
    return er.async_get(hass).async_get_entity_id("switch", DOMAIN, f"device_{device.id}_send_when_idle")


async def test_choose_in_use_sensor(hass: HomeAssistant) -> None:
    phone = _phone(hass)
    tablet = _phone(hass, "Bobs Tablet")
    screen = _sensor(hass, tablet, "is_interactive")
    _sensor(hass, tablet, "is_charging")
    entry = await _entry(hass)
    engine = entry.runtime_data
    pushed = _record_pushes(hass, PHONE_APP, "mobile_app_bobs_tablet")

    # only where there are sensors to choose from, and then nothing to switch until one is chosen
    assert _select(hass, phone) is None
    state = hass.states.get(_select(hass, tablet) or "")
    assert state is not None
    assert state.state == "not_set"
    assert state.attributes["options"] == ["not_set", "Bobs Tablet is_charging", "Bobs Tablet is_interactive"]
    assert _idle_switch(hass, tablet) is None
    await _notify(hass, "person.bob")
    assert sorted(pushed) == [PHONE_APP, "mobile_app_bobs_tablet"]

    pushed.clear()
    await _choose(hass, tablet, "Bobs Tablet is_interactive")
    assert entry.runtime_data is engine
    (stored,) = _subentry(entry, "bob").data["mobile_devices"]
    assert stored["in_use_entity"] == screen
    await _notify(hass, "person.bob")
    assert pushed == [PHONE_APP]

    pushed.clear()
    await _turn(hass, _switch(hass, tablet, "send_when_idle"), "on")
    await _notify(hass, "person.bob")
    assert sorted(pushed) == [PHONE_APP, "mobile_app_bobs_tablet"]
    await _turn(hass, _switch(hass, tablet, "send_when_idle"), "off")

    # kept on a restart
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(_select(hass, tablet)).state == "Bobs Tablet is_interactive"  # type: ignore[arg-type,union-attr]

    # and with none again, there's nothing to switch
    await _choose(hass, tablet, "not_set")
    (stored,) = _subentry(entry, "bob").data["mobile_devices"]
    assert "in_use_entity" not in stored
    assert _idle_switch(hass, tablet) is None
    assert _select(hass, tablet) is not None


async def test_no_sensor_to_choose_where_known(hass: HomeAssistant) -> None:
    mac = _phone(hass, "Bobs Mac")
    active = _sensor(hass, mac, "active")
    _sensor(hass, mac, "camera_in_use")
    entry = await _entry(hass)

    assert _select(hass, mac) is None
    assert _idle_switch(hass, mac) is not None
    bob = entry.runtime_data.context.people_registry.people["person.bob"]
    assert bob.devices[mac.id]["in_use_entity"] == active


async def test_apple_app_sensors_not_offered(hass: HomeAssistant) -> None:
    """Focus is off most of the time, so the iPhone would seem idle"""
    phone = _phone(hass, "Bobs iPhone")
    dr.async_get(hass).async_update_device(phone.id, manufacturer="Apple")
    _sensor(hass, phone, "focus")
    _sensor(hass, phone, "kiosk_mode")
    entry = await _entry(hass)
    assert _select(hass, phone) is None

    # only a sensor made for it
    _sensor(hass, phone, "in_use", platform="template")
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    state = hass.states.get(_select(hass, phone) or "")
    assert state is not None
    assert state.attributes["options"] == ["not_set", "Bobs iPhone in_use"]


async def test_controls_of_no_more_use_removed_on_restart(hass: HomeAssistant) -> None:
    """Such as an iPhone's choice of sensor from 2.22.0-beta2, or a sensor deleted while stopped"""
    tablet = _phone(hass, "Bobs Tablet")
    entry = await _entry(hass)
    assert await hass.config_entries.async_unload(entry.entry_id)
    registry = er.async_get(hass)
    notify = _switch(hass, tablet)
    for domain, setting in (("select", "in_use_entity"), ("switch", "send_when_idle")):
        registry.async_get_or_create(domain, DOMAIN, f"device_{tablet.id}_{setting}", config_entry=entry)
    assert _select(hass, tablet) is not None

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert _select(hass, tablet) is None
    assert _idle_switch(hass, tablet) is None
    assert _switch(hass, tablet) == notify


async def test_known_sensor_used_for_phone_of_another_login(hass: HomeAssistant) -> None:
    mac = _phone(hass, "Family Mac", owner="alice")
    active = _sensor(hass, mac, "active")
    entry = await _entry(
        hass, _recipient("bob", mobile_devices=[{"device_id": mac.id, "mobile_app_id": "mobile_app_family_mac"}])
    )

    bob = entry.runtime_data.context.people_registry.people["person.bob"]
    assert mac.id not in bob.discovered_device_ids
    assert bob.devices[mac.id]["in_use_entity"] == active
    assert _select(hass, mac) is None


async def test_other_sensor_than_known_can_be_unset(hass: HomeAssistant) -> None:
    """One from YAML, which need not be the device's own"""
    mac = _phone(hass, "Bobs Mac")
    active = _sensor(hass, mac, "active")
    device = {"device_id": mac.id, "mobile_app_id": "mobile_app_bobs_mac", "in_use_entity": "binary_sensor.desk"}
    entry = await _entry(hass, _recipient("bob", mobile_devices=[device]))

    assert hass.states.get(_select(hass, mac)).state == "binary_sensor.desk"  # type: ignore[arg-type,union-attr]
    await _choose(hass, mac, "not_set")
    bob = entry.runtime_data.context.people_registry.people["person.bob"]
    assert bob.devices[mac.id]["in_use_entity"] == active
    assert _select(hass, mac) is None


async def test_sensor_names_told_apart(hass: HomeAssistant) -> None:
    tablet = _phone(hass, "Bobs Tablet")
    sensors = [_sensor(hass, tablet, name) for name in ("one", "two")]
    for sensor in sensors:
        hass.states.async_set(sensor, "on", {"friendly_name": "Screen"})
    await _entry(hass)

    options = hass.states.get(_select(hass, tablet)).attributes["options"]  # type: ignore[arg-type,union-attr]
    assert options == ["not_set", *sensors]


@pytest.mark.parametrize("kind", ["phone", "pc"])
async def test_sensor_enabled_while_running(hass: HomeAssistant, kind: str) -> None:
    device = _phone(hass, "Bobs Tablet") if kind == "phone" else _pc(hass)
    if kind == "phone":
        await _entry(hass)
    else:
        await _pc_entry(hass, device)
    assert _select(hass, device) is None

    async def settle() -> None:
        await hass.async_block_till_done()
        async_fire_time_changed(hass, dt_util.utcnow() + dt.timedelta(seconds=15))
        await hass.async_block_till_done()

    sensor = _sensor(hass, device, "is_interactive")
    await settle()
    assert _select(hass, device) is not None

    er.async_get(hass).async_remove(sensor)
    await settle()
    assert _select(hass, device) is None


async def test_no_choice_of_sensor_for_device_nothing_notifies(hass: HomeAssistant) -> None:
    pc = _pc(hass)
    _sensor(hass, pc, "session", platform="hass_agent")
    await _entry(hass, _recipient("bob", mobile_devices=[{"device_id": pc.id}]))

    assert _select(hass, pc) is None


async def test_idle_pc_left_out_only_if_phone_notified(hass: HomeAssistant) -> None:
    pc = _pc(hass)
    phone = _phone(hass)
    session = _sensor(hass, pc, "session", platform="hass_agent")
    pushed = _record_pushes(hass, PHONE_APP)
    entry, sent = await _pc_entry(hass, pc)
    await _choose(hass, pc, "Bobs Desktop session")
    pushed.clear()

    await _notify(hass, "person.bob")
    assert (len(pushed), len(sent)) == (1, 0)
    data = {"message": "hello", "target": "person.bob", "data": {"debug": True, "force_resend": True}}
    await hass.services.async_call(DOMAIN, "notify", data, blocking=True)
    provenance = entry.runtime_data.last_notification.debug_trace.delivery_artefacts
    assert provenance["desk_pc"]["idle_mobile_devices"] == {pc.id: session}

    # in use, or with nothing to say
    for state in ("on", "unavailable"):
        hass.states.async_set(session, state, {"friendly_name": "Bobs Desktop session"})
        sent.clear()
        await _notify(hass, "person.bob")
        assert len(sent) == 1
    hass.states.async_set(session, "off", {"friendly_name": "Bobs Desktop session"})

    # critical
    sent.clear()
    data = {"message": "Fire", "target": "person.bob", "priority": "critical"}
    await hass.services.async_call(DOMAIN, "notify", data, blocking=True)
    assert len(sent) == 1

    # to be notified anyway
    sent.clear()
    await _turn(hass, _switch(hass, pc, "send_when_idle"), "on")
    await _notify(hass, "person.bob")
    assert len(sent) == 1
    await _turn(hass, _switch(hass, pc, "send_when_idle"), "off")

    # with the phone switched off, the PC is all there is
    sent.clear()
    pushed.clear()
    await _turn(hass, _switch(hass, phone), "off")
    await _notify(hass, "person.bob")
    assert (len(pushed), len(sent)) == (0, 1)


async def test_pc_in_use_from_last_active_time(hass: HomeAssistant) -> None:
    """The template helper in the docs for HASS.Agent, which gives a time of last use and not a flag"""
    docs = (Path(__file__).parents[3] / "docs/transports/generic.md").read_text()
    template = docs.split('title="In-use template for HASS.Agent"\n')[1].split("```")[0]
    pc = _pc(hass)
    _phone(hass)
    pushed = _record_pushes(hass, PHONE_APP)

    async def last_active(ago: dt.timedelta | None) -> None:
        state = (dt_util.utcnow() - ago).isoformat() if ago is not None else "unavailable"
        hass.states.async_set("sensor.bobs_desktop_lastactive", state, {"device_class": "timestamp"})
        await hass.async_block_till_done()

    await last_active(dt.timedelta(hours=1))
    hass.states.async_set("media_player.bobs_desktop", "idle")
    helper = MockConfigEntry(
        domain="template",
        title="PC in use",
        options={"name": "PC in use", "template_type": "binary_sensor", "state": template, "device_id": pc.id},
    )
    helper.add_to_hass(hass)
    assert await hass.config_entries.async_setup(helper.entry_id)
    await hass.async_block_till_done()
    _, sent = await _pc_entry(hass, pc)
    (option,) = (o for o in hass.states.get(_select(hass, pc)).attributes["options"] if o != "not_set")  # type: ignore[arg-type,union-attr]
    await _choose(hass, pc, option)

    async def pc_notified() -> bool:
        pushed.clear()
        sent.clear()
        await _notify(hass, "person.bob")
        assert len(pushed) == 1
        return len(sent) == 1

    assert not await pc_notified()
    hass.states.async_set("media_player.bobs_desktop", "playing")
    await hass.async_block_till_done()
    assert await pc_notified()
    hass.states.async_set("media_player.bobs_desktop", "idle")

    await last_active(dt.timedelta(minutes=1))
    assert await pc_notified()
    await last_active(None)
    assert await pc_notified()
    # wrong by 2**32 ms, after the PC has been up that long
    await last_active(dt.timedelta(milliseconds=2**32, minutes=1))
    assert await pc_notified()


@pytest.mark.parametrize(
    "snooze",
    [
        (QualifiedTargetType.MOBILE, PHONE_APP, RecipientType.USER),
        (QualifiedTargetType.TRANSPORT, "mobile_push", RecipientType.USER),
        (QualifiedTargetType.TRANSPORT, "mobile_push", RecipientType.EVERYONE),
    ],
)
async def test_idle_pc_notified_if_phone_snoozed(
    hass: HomeAssistant, snooze: tuple[QualifiedTargetType, str, RecipientType]
) -> None:
    pc = _pc(hass)
    _phone(hass)
    _sensor(hass, pc, "session", platform="hass_agent")
    pushed = _record_pushes(hass, PHONE_APP)
    entry, sent = await _pc_entry(hass, pc)
    await _choose(hass, pc, "Bobs Desktop session")
    target_type, target, recipient_type = snooze
    entry.runtime_data.context.snoozer.register_snooze(
        CommandType.SNOOZE, target_type, target, recipient_type, "person.bob", dt.timedelta(minutes=5)
    )

    await _notify(hass, "person.bob")

    assert (len(pushed), len(sent)) == (0, 1)


async def test_phones_come_and_go_while_running(hass: HomeAssistant) -> None:
    entry = await _entry(hass)
    people = entry.runtime_data.context.people_registry
    assert not _linked(hass, entry, "bob")

    phone = _phone(hass)
    people.refresh_mobile_devices()
    await hass.async_block_till_done()
    assert list(_linked(hass, entry, "bob")) == ["Bobs Phone"]
    await _turn(hass, _switch(hass, phone), "off")

    dr.async_get(hass).async_update_device(phone.id, name="Bobs Pixel")
    hass.services.async_register("notify", "mobile_app_bobs_pixel", lambda _call: None)
    people.refresh_mobile_devices()
    await hass.async_block_till_done()
    assert list(_linked(hass, entry, "bob")) == ["Bobs Pixel"]
    assert not people.people["person.bob"].enabled_mobile_devices

    # kept while its notify action is only away, as when it's slow to start, along with its switch
    await _turn(hass, _switch(hass, phone), "on")
    bob = _subentry(entry, "bob")
    hass.config_entries.async_update_subentry(entry, bob, data={**bob.data, "mobile_devices": []})
    await hass.async_block_till_done()
    people = entry.runtime_data.context.people_registry
    hass.services.async_remove("notify", "mobile_app_bobs_pixel")
    people.refresh_mobile_devices()
    await hass.async_block_till_done()
    assert not people.people["person.bob"].devices
    assert list(_linked(hass, entry, "bob")) == ["Bobs Pixel"]

    dr.async_get(hass).async_remove_device(phone.id)
    people.refresh_mobile_devices()
    await hass.async_block_till_done()
    assert not _linked(hass, entry, "bob")
    assert er.async_get(hass).async_get_entity_id("switch", DOMAIN, f"device_{phone.id}_enabled") is None


async def test_add_any_personal_device(hass: HomeAssistant) -> None:
    pc = _pc(hass)
    entry = await _entry(hass)

    result = await _change(hass, entry, "bob", "add_device", {"device_id": pc.id})
    assert result["reason"] == "reconfigure_successful"
    assert list(_linked(hass, entry, "bob")) == ["Bobs Desktop"]
    people = entry.runtime_data.context.people_registry
    assert people.people["person.bob"].target("any").device_ids == [pc.id]
    assert people.people["person.bob"].as_dict()["mobile_devices"][0]["device_id"] == pc.id

    await _turn(hass, _switch(hass, pc), "off")
    assert people.people["person.bob"].target("any").device_ids == []

    # the same one can't be added twice, even by the device that's linked to it
    for device_id in (pc.id, _linked(hass, entry, "bob")["Bobs Desktop"].id):
        result = await _change(hass, entry, "bob", "add_device", {"device_id": device_id})
        assert result["errors"] == {"device_id": "device_already_added"}


async def test_add_device_that_cant_be_notified(hass: HomeAssistant) -> None:
    hub = _pc(hass, entry_type=dr.DeviceEntryType.SERVICE)
    watch = _phone(hass, "Bobs Watch")
    hass.services.async_remove("notify", "mobile_app_bobs_watch")
    entry = await _entry(hass)
    for device, error in ((hub, "not_personal_device"), (watch, "device_not_notifiable")):
        result = await _change(hass, entry, "bob", "add_device", {"device_id": device.id})
        assert result["errors"] == {"device_id": error}


async def test_shared_device_reaches_secondary_recipients_once(hass: HomeAssistant) -> None:
    phone = _phone(hass)
    alices = _phone(hass, "Alices Phone", "alice")
    entry = await _entry(hass)
    pushed = _record_pushes(hass, PHONE_APP, "mobile_app_alices_phone")

    result = await _change(
        hass,
        entry,
        "bob",
        "change_device",
        {"device_id": phone.id},
        {"secondary": {"secondary_recipients": ["person.alice"]}},
    )
    assert result["reason"] == "reconfigure_successful"
    # still only Bob's, and only under him
    assert list(_linked(hass, entry, "bob")) == ["Bobs Phone"]
    assert list(_linked(hass, entry, "alice")) == ["Alices Phone"]

    await _notify(hass, "person.alice")
    assert sorted(pushed) == ["mobile_app_alices_phone", PHONE_APP]
    pushed.clear()
    await _notify(hass, ["person.alice", "person.bob"])
    assert sorted(pushed) == ["mobile_app_alices_phone", PHONE_APP]
    pushed.clear()

    # off for one is off for all
    await _turn(hass, _switch(hass, phone), "off")
    await _notify(hass, "person.alice")
    assert pushed == ["mobile_app_alices_phone"]
    await _turn(hass, _switch(hass, phone), "on")

    # the form has who it's shared with now, and emptying it stops that
    result = await _change(hass, entry, "bob", "change_device", {"device_id": phone.id})
    (field,) = result["data_schema"].schema["secondary"].schema.schema
    assert field.description["suggested_value"] == ["person.alice"]
    await _change(hass, entry, "bob", "change_device", {"device_id": phone.id}, {"secondary": {}})
    pushed.clear()
    await _notify(hass, "person.alice")
    assert pushed == ["mobile_app_alices_phone"]
    assert alices.id in entry.runtime_data.context.people_registry.people["person.alice"].devices


@pytest.mark.parametrize(
    "steps",
    [
        ["add_device"],
        ["change_device"],
        ["change_device", "device"],
    ],
)
async def test_supernotify_stopped_with_form_open(hass: HomeAssistant, steps: list[str]) -> None:
    """Devices aren't known any more, so it's back to the form for how to reach them"""
    phone = _phone(hass)
    entry = await _entry(hass)
    chosen = {"device_id": phone.id}
    result = await _change(hass, entry, "bob", steps[0], *[chosen for _ in steps[1:]])
    assert result["step_id"] == steps[-1]

    assert await hass.config_entries.async_unload(entry.entry_id)
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {} if steps[-1] == "device" else chosen
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "details"


async def test_move_discovered_device_to_another_recipient(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    """A tablet logged in to Home Assistant as a parent, but used by a child"""
    tablet = _phone(hass, "Tablet")
    entry = await _entry(hass)
    await _turn(hass, _switch(hass, tablet), "off")
    er.async_get(hass).async_update_entity(_switch(hass, tablet), new_entity_id="switch.kids_tablet")
    pushed = _record_pushes(hass, "mobile_app_tablet")

    result = await _change(hass, entry, "alice", "add_device", {"device_id": tablet.id})
    assert result["step_id"] == "move_device"
    assert result["description_placeholders"]["owner"] == "bob"
    assert list(_linked(hass, entry, "bob")) == ["Tablet"]

    result = await _change(hass, entry, "alice", "add_device", {"device_id": tablet.id}, {})
    assert result["reason"] == "reconfigure_successful"
    assert list(_linked(hass, entry, "alice")) == ["Tablet"]
    assert not _linked(hass, entry, "bob")
    assert hass.states.get("switch.kids_tablet").state == "on"  # type: ignore[union-attr]
    # Home Assistant wants to be told of a move, rather than finding the device added elsewhere
    assert "to a different config subentry" not in caplog.text
    assert _subentry(entry, "bob").data["mobile_devices"] == []
    await _notify(hass, "person.bob")
    assert pushed == []
    await _notify(hass, "person.alice")
    assert pushed == ["mobile_app_tablet"]


async def test_delete_device(hass: HomeAssistant) -> None:
    phone = _phone(hass)
    pc = _pc(hass)
    gone = {"mobile_app_id": "mobile_app_old_phone"}
    entry = await _entry(hass, _recipient("bob", mobile_devices=[{"device_id": pc.id}, gone]))
    linked = _linked(hass, entry, "bob")
    assert set(linked) == {"Bobs Phone", "Bobs Desktop", "mobile_app_old_phone"}

    # it would only be discovered again
    with pytest.raises(HomeAssistantError) as error:
        await async_remove_config_entry_device(hass, entry, linked["Bobs Phone"])
    assert error.value.translation_key == "device_discovered"

    for name in ("Bobs Desktop", "mobile_app_old_phone"):
        assert await async_remove_config_entry_device(hass, entry, linked[name])
        await hass.async_block_till_done()
        assert name not in _linked(hass, entry, "bob")
    assert _subentry(entry, "bob").data["mobile_devices"] == []
    registry = dr.async_get(hass)
    assert registry.async_get(pc.id) is not None
    assert registry.async_get(phone.id) is not None

    # nor the integration's own device
    own = registry.async_get_device_by_identifier((DOMAIN, entry.entry_id), entry.entry_id)
    assert own is not None
    assert not await async_remove_config_entry_device(hass, entry, own)


async def test_notify_device_picked_from_under_recipient(hass: HomeAssistant) -> None:
    """The device under a recipient is taken as the original, wherever a device can be given"""
    phone = _phone(hass)
    entry = await _entry(hass)
    devices = entry.runtime_data.context.hass_api.devices
    linked = _linked(hass, entry, "bob")["Bobs Phone"]
    assert devices.original(linked.id) == phone.id
    assert devices.original(phone.id) == phone.id
    assert devices.original("unknown") == "unknown"
    assert not devices.is_own_device(linked.id)


async def test_device_yaml_listed_for_two_people_is_shared(hass: HomeAssistant) -> None:
    phone = _phone(hass)
    listed = [{"mobile_app_id": PHONE_APP}]
    entry = await _entry(hass, _recipient("alice", mobile_devices=listed), _recipient("bob", mobile_devices=listed))
    # Bob's, since it's logged in as him
    known = {"device_id": phone.id, "mobile_app_id": PHONE_APP}
    assert _subentry(entry, "bob").data["mobile_devices"] == [{**known, "secondary_recipients": ["person.alice"]}]
    assert _subentry(entry, "alice").data["mobile_devices"] == []


async def test_device_yaml_switched_off_for_its_user_is_the_others(hass: HomeAssistant) -> None:
    phone = _phone(hass)
    entry = await _entry(
        hass,
        _recipient("bob", mobile_devices=[{"mobile_app_id": PHONE_APP, "enabled": False}]),
        _recipient("alice", mobile_devices=[{"mobile_app_id": PHONE_APP}]),
    )
    assert _subentry(entry, "bob").data["mobile_devices"] == []
    assert _subentry(entry, "alice").data["mobile_devices"] == [{"device_id": phone.id, "mobile_app_id": PHONE_APP}]
    people = entry.runtime_data.context.people_registry.people
    assert not people["person.bob"].mobile_devices
    assert list(people["person.alice"].enabled_mobile_devices) == [PHONE_APP]


PC_DELIVERY: dict[str, Any] = {
    "transport": "generic",
    "action": "notify.bobs_desktop",
    "target_required": "never",
    "options": {"handle_as_domain": "hass_agent"},
}
MISSING_DELIVERY_ISSUE = "recipient_bob_device_delivery_not_found"


async def _pc_entry(
    hass: HomeAssistant, pc: DeviceEntry, shared_with: list[str] | None = None, **delivery: Any
) -> tuple[MockConfigEntry, list[dict[str, Any]]]:
    """Bob's desktop, notified by its own delivery, and what's sent to it"""
    sent: list[dict[str, Any]] = []

    async def record(call: ServiceCall) -> None:
        sent.append(dict(call.data))

    hass.services.async_register("notify", "bobs_desktop", record)
    device = {"device_id": pc.id, "delivery": "desk_pc", "secondary_recipients": shared_with or []}
    entry = await _entry(
        hass,
        _recipient("bob", mobile_devices=[device], email="bob@example.com", phone_number="+447979123456"),
        _recipient("alice"),
        config={"delivery": {"desk_pc": {**PC_DELIVERY, **delivery}}},
    )
    return entry, sent


async def test_add_device_with_its_delivery(hass: HomeAssistant) -> None:
    pc = _pc(hass)
    phone = _phone(hass)
    email = {"transport": "generic", "action": "notify.x", "options": {"target_categories": "email"}}
    sent = _record_pushes(hass, "bobs_desktop", "x")
    entry = await _entry(hass, config={"delivery": {"desk_pc": PC_DELIVERY, "emailer": email}})

    # only those that a device could be for are offered, and not for a phone
    result = await _change(hass, entry, "alice", "add_device")
    assert [o["value"] for o in result["data_schema"].schema["delivery"].config["options"]] == ["desk_pc"]
    result = await _change(hass, entry, "alice", "add_device", {"device_id": phone.id, "delivery": "desk_pc"})
    assert result["errors"] == {"delivery": "delivery_not_for_mobile_app"}

    result = await _change(hass, entry, "bob", "add_device", {"device_id": pc.id, "delivery": "desk_pc"})
    assert result["reason"] == "reconfigure_successful"
    await _notify(hass, "person.bob")
    assert sent == ["bobs_desktop"]
    sent.clear()

    # moved to someone else, with its delivery
    result = await _change(hass, entry, "alice", "add_device", {"device_id": pc.id}, {})
    assert result["reason"] == "reconfigure_successful"
    await _notify(hass, "person.bob")
    assert sent == []
    await _notify(hass, "person.alice")
    assert sent == ["bobs_desktop"]


async def test_no_repair_for_inclusion_on_new_install(hass: HomeAssistant) -> None:
    await _entry(
        hass, config={"delivery": {"desk_pc": PC_DELIVERY}}, created_at=dt.datetime(2026, 11, 1, tzinfo=dt.UTC)
    )
    assert ir.async_get(hass).async_get_issue(DOMAIN, "delivery_desk_pc_lost_implicit_inclusion") is None


async def test_no_repair_for_inclusion_of_delivery_for_device(hass: HomeAssistant) -> None:
    """It's included for the device, so there's nothing for the user to do"""
    pc = _pc(hass)
    _record_pushes(hass, "bobs_desktop")
    # installed before v2.11.0 changed the default
    before = dt.datetime(2026, 9, 1, tzinfo=dt.UTC)
    entry = await _entry(hass, config={"delivery": {"desk_pc": PC_DELIVERY}}, created_at=before)
    issues = ir.async_get(hass)
    assert issues.async_get_issue(DOMAIN, "delivery_desk_pc_lost_implicit_inclusion") is not None
    await _change(hass, entry, "bob", "add_device", {"device_id": pc.id, "delivery": "desk_pc"})
    assert issues.async_get_issue(DOMAIN, "delivery_desk_pc_lost_implicit_inclusion") is None


@pytest.mark.parametrize("inclusion", ["explicit", "scenario"])
async def test_device_delivery_used_whatever_its_inclusion(hass: HomeAssistant, inclusion: str) -> None:
    pc = _pc(hass)
    _, sent = await _pc_entry(hass, pc, inclusion=inclusion)
    await _notify(hass, "person.bob")
    assert len(sent) == 1


async def test_change_delivery_of_device(hass: HomeAssistant) -> None:
    pc = _pc(hass)
    phone = _phone(hass)
    entry, sent = await _pc_entry(hass, pc)

    result = await _change(hass, entry, "bob", "change_device", {"device_id": pc.id})
    (field, *_others) = result["data_schema"].schema
    assert field == "delivery"
    assert field.description["suggested_value"] == "desk_pc"
    result = await _change(hass, entry, "bob", "change_device", {"device_id": pc.id}, {})
    assert result["reason"] == "reconfigure_successful"
    await _notify(hass, "person.bob")
    assert sent == []

    # a phone has no delivery to choose
    result = await _change(hass, entry, "bob", "change_device", {"device_id": phone.id})
    assert list(result["data_schema"].schema) == ["secondary"]


async def test_only_recipient_can_change_delivery_but_not_share(hass: HomeAssistant) -> None:
    pc = _pc(hass)
    _phone(hass)
    _record_pushes(hass, "bobs_desktop")
    entry = await _entry(
        hass, _recipient("bob", mobile_devices=[{"device_id": pc.id}]), config={"delivery": {"desk_pc": PC_DELIVERY}}
    )
    result = await _change(hass, entry, "bob", "change_device")
    assert [o["value"] for o in result["data_schema"].schema["device_id"].config["options"]] == [pc.id]


async def test_device_delivery_used_for_its_recipients_only(hass: HomeAssistant) -> None:
    pc = _pc(hass)
    entry, sent = await _pc_entry(hass, pc)

    # without anything of Bob's that its action knows nothing of
    await _notify(hass, "person.bob")
    assert sent == [{"message": "hello"}]
    sent.clear()

    await _notify(hass, "person.alice")
    assert sent == []

    # for everyone, so Bob too, whose notify entity records it
    await hass.services.async_call(DOMAIN, "notify", {"message": "all", "force_resend": True}, blocking=True)
    assert len(sent) == 1
    notification = entry.runtime_data.last_notification
    (envelope,) = notification.deliveries["desk_pc"]["success"]
    assert envelope.target.person_ids == ["person.bob"]
    sent.clear()

    # a notification that chooses its own deliveries doesn't use it
    await hass.services.async_call(
        DOMAIN, "notify", {"message": "x", "target": "person.bob", "delivery_selection": "explicit"}, blocking=True
    )
    assert sent == []

    await _turn(hass, _switch(hass, pc), "off")
    await _notify(hass, "person.bob")
    assert sent == []


async def test_shared_device_delivery_sent_once(hass: HomeAssistant) -> None:
    pc = _pc(hass)
    _, sent = await _pc_entry(hass, pc, shared_with=["person.alice"])
    await _notify(hass, "person.alice")
    assert len(sent) == 1
    sent.clear()
    await _notify(hass, ["person.alice", "person.bob"])
    assert len(sent) == 1


@pytest.mark.parametrize("target_required", ["never", "optional", "always"])
async def test_device_delivery_not_sent_while_snoozed(hass: HomeAssistant, target_required: str) -> None:
    pc = _pc(hass)
    entry, sent = await _pc_entry(hass, pc, shared_with=["person.alice"], target_required=target_required)
    await hass.services.async_call(DOMAIN, "snooze", {"person": "person.bob", "minutes": 60}, blocking=True)
    await _notify(hass, "person.bob")
    assert sent == []
    assert entry.runtime_data.last_notification.missed == 0
    # though it still is for someone else reached on it
    await _notify(hass, ["person.bob", "person.alice"])
    assert len(sent) == 1


async def test_device_delivery_follows_occupancy(hass: HomeAssistant) -> None:
    pc = _pc(hass)
    _, sent = await _pc_entry(hass, pc, occupancy="only_in")
    hass.states.async_set("person.bob", "not_home", {"user_id": "bob_user"})
    # Alice is in, but it isn't hers
    await hass.services.async_call(DOMAIN, "notify", {"message": "one"}, blocking=True)
    assert sent == []
    hass.states.async_set("person.bob", "home", {"user_id": "bob_user"})
    await hass.services.async_call(DOMAIN, "notify", {"message": "two, at home"}, blocking=True)
    assert len(sent) == 1


async def test_device_delivery_sent_once_if_also_selected(hass: HomeAssistant) -> None:
    pc = _pc(hass)
    _, sent = await _pc_entry(hass, pc, inclusion="default")
    await _notify(hass, "person.bob")
    assert len(sent) == 1


async def test_repair_for_device_whose_delivery_has_gone(hass: HomeAssistant) -> None:
    pc = _pc(hass)
    _record_pushes(hass, "bobs_desktop")
    entry = await _entry(
        hass,
        _recipient("bob", mobile_devices=[{"device_id": pc.id, "delivery": "old_pc"}]),
        _recipient("alice"),
        config={"delivery": {"desk_pc": PC_DELIVERY}},
    )
    issues = ir.async_get(hass)
    issue = issues.async_get_issue(DOMAIN, MISSING_DELIVERY_ISSUE)
    assert issue is not None
    assert issue.translation_placeholders == {"recipient": "Bob", "delivery": "old_pc"}
    await _notify(hass, "person.bob")  # without failing

    await _change(hass, entry, "bob", "change_device", {"device_id": pc.id}, {"delivery": "desk_pc"})
    assert issues.async_get_issue(DOMAIN, MISSING_DELIVERY_ISSUE) is None
