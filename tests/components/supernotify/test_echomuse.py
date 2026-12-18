"""Recipient light settings, discovery, and pending state projection."""

from types import SimpleNamespace as NS
from unittest.mock import patch


from custom_components.supernotify import echomuse as em
from custom_components.supernotify.schema import vol

CONTROLLER = "02ec00000001"
OFFICE = "02ec00000002"
KITCHEN = "02ec00000003"
COLOR = [0, 255, 255]


def test_choices_and_target_validation() -> None:
    with patch.object(em, "discover", return_value=({}, {})):
        assert not em.recipient_fields(None, {})
    dots = {OFFICE: ("Office", CONTROLLER), KITCHEN: ("Kitchen", CONTROLLER)}
    with patch.object(em, "discover", return_value=({CONTROLLER: "Home"}, dots)):
        fields = vol.Schema(em.recipient_fields(None, {}))
        blank = fields({"echomuse": {}})["echomuse"]
        assert "color" not in blank
        assert em.validate_route(None, {"controller": CONTROLLER, "dots": [OFFICE]}, {})
        for selected in [[OFFICE], [OFFICE, KITCHEN], [KITCHEN], ["*"]]:
            route = {"controller": CONTROLLER, "dots": selected, "color": COLOR}
            assert fields({"echomuse": route})["echomuse"] == route
            assert em.validate_route(None, route, {})
            assert em.ROUTE(route) == route
            assert vol.Schema(em.recipient_fields(None, route))({"echomuse": {}})["echomuse"] == route
        for invalid in [[], ["*", OFFICE], ["020000000099"]]:
            assert not em.validate_route(None, {**route, "dots": invalid}, {})
        assert not em.validate_route(None, {**route, "color": [0, 0, 0]}, {})
        assert em.validate_route(None, {"controller": "off"}, route)


def test_managed_profiles_and_activation_revisions() -> None:
    route = {
        "controller": CONTROLLER,
        "dots": [OFFICE, KITCHEN],
        "color": COLOR,
        "motion": "spin",
        "period": "3000",
        "volume": "10",
        "frequency": "3",
        "sound": "inherit",
    }
    assert em.ROUTE(route) == route
    person = "person.example"
    sub = NS(subentry_type="recipient", title="Recipient - Example", data={"person": person, "echomuse": route})
    items = {
        0: NS(person=None, status="pending"),
        1: NS(person=person, status="snoozed", priority="medium", notification_id="private", revision="a"),
    }
    recipient = NS(enabled=True)
    inbox = NS(items=items, people=NS(people={person: recipient}))
    entry = NS(entry_id="sn", subentries={"one": sub}, runtime_data=NS(inbox=inbox))
    state = em.snapshots(entry)[CONTROLLER]
    assert not state["active"]
    group = em.opaque_id("sn", "one")
    assert state["profiles"][group] == dict(
        label="Example", dots=[OFFICE, KITCHEN], color=COLOR, motion="spin", period=3000, volume=10, frequency=3
    )
    items[1].status = "pending"
    items[2] = NS(person=person, status="pending", priority="medium", notification_id="other", revision="b")
    refs = em.snapshots(entry)[CONTROLLER]["active"]
    assert list(refs.values()) == [group + "/medium"] * 2
    assert "private" not in str(refs)
    items[1].status = "acknowledged"
    items[2].revision = "new"
    assert not set(refs).intersection(em.snapshots(entry)[CONTROLLER]["active"])
    recipient.enabled = False
    assert not em.snapshots(entry)


def test_discovery_excludes_proxies_and_other_hosts() -> None:
    def node(mac: str, host: str, name: str, model: str) -> NS:
        return NS(
            unique_id=mac,
            data={"host": host},
            entry_id=NS(name=name, model=model, manufacturer="EchoMuse", name_by_user=None, disabled_by=None),
            disabled_by=None,
        )

    nodes = [
        node(CONTROLLER, "home", "EchoMuse Controller", "Controller"),
        node(OFFICE, "home", "Office Voice Assistant", "Echo Dot Gen 2"),
        node(KITCHEN, "away", "Kitchen Voice Assistant", "Echo Dot Gen 2"),
        node("02ec00000004", "home", "Office BT Proxy", "Echo Dot Gen 2"),
    ]
    hass = NS(config_entries=NS(async_entries=lambda domain: nodes))
    with (
        patch.object(em.dr, "async_get"),
        patch.object(em.dr, "async_entries_for_config_entry", side_effect=lambda _, d: [d]),
    ):
        assert em.discover(hass) == ({CONTROLLER: "EchoMuse Controller (home)"}, {OFFICE: ("Office", CONTROLLER)})


async def test_controller_receives_profiles_then_references_and_clear(hass) -> None:
    """Exercise the HA service boundary without a second pairing or a physical Dot."""
    import json

    from homeassistant.core import callback

    calls = []
    unload = []

    @callback
    def record(call):
        calls.append((call.service, dict(call.data)))

    profiles = f"echomuse_controller_managed_profiles_{CONTROLLER}"
    active = f"echomuse_controller_managed_active_{CONTROLLER}"
    for service in (profiles, active):
        hass.services.async_register("esphome", service, record)
    state = {"profiles": {"test": {"label": "Test", "dots": ["*"]}}, "active": {"one": "test/medium"}}
    with patch.object(em, "snapshots", return_value={CONTROLLER: state}):
        em.attach(hass, NS(async_on_unload=unload.append))
        await hass.async_block_till_done()
        assert [service for service, _ in calls] == [profiles, active]
        assert json.loads(calls[0][1]["profiles"]) == state["profiles"]
        assert calls[1][1] == {"source": "supernotify", "active": json.dumps(state["active"], separators=(",", ":"))}
        state["active"].clear()
        hass.bus.async_fire("supernotify_inbox_changed")
        await hass.async_block_till_done()
        assert calls[2:] == [(active, {"source": "supernotify", "active": "{}"})]
        for remove in unload:
            remove()
