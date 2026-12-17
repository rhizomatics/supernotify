"""Mobile actions for any transport, and the events fired when they're pressed (#397)"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import Context as HAContext

from custom_components.supernotify.envelope import Envelope
from custom_components.supernotify.notification import Notification
from custom_components.supernotify.target import Target
from custom_components.supernotify.transports.generic import GenericTransport
from custom_components.supernotify.transports.mobile_push import MobilePushTransport
from custom_components.supernotify.transports.telegram import TelegramTransport

from .hass_setup_lib import TestingContext
from .integration.framework import House

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from custom_components.supernotify.transport import Transport

GROUPS: dict[str, list[dict[str, Any]]] = {
    "garage": [
        {"action": "OPEN_DOOR", "title": "Open garage"},
        {"action_template": "LOG_{{ notification_priority | upper }}", "title": "Log it"},
        {"level": "notification", "uri": "https://my.home/garage"},
    ],
    "shed": [{"action": "OPEN_DOOR", "title": "Open shed"}],
    "unused": [{"action": "UNUSED", "title": "Not chosen"}],
}
AD_HOC = [{"action": "CLOSE_DOOR", "title": "Close it"}, {"level": "notification", "uri": "/lovelace/garage"}]


async def _sent(
    transport: type[Transport],
    conf: dict[str, Any],
    target: list[str] | None = None,
    data: dict[str, Any] | None = None,
    **action_data: Any,
) -> dict[str, Any]:
    ctx = TestingContext(
        deliveries={"uut": {"transport": transport.name, **conf}},
        mobile_actions=GROUPS,
        viable_transport_types=[transport],
    )
    await ctx.test_initialize()
    delivery = ctx.delivery("uut")
    notification = Notification(ctx, message="hello", action_data=action_data)
    await notification.initialize()
    envelope = Envelope(delivery, notification, target=Target(target or []), data=data, context=ctx)
    with patch.object(delivery.transport, "call_action", AsyncMock(return_value=True)) as call:
        await delivery.transport.deliver(envelope)
    sent: dict[str, Any] = call.call_args.kwargs["action_data"]
    return sent


def _generic(**options: Any) -> dict[str, Any]:
    return {"action": "notify.desk_pc", "options": {"features": {"actions": True}, **options}}


async def test_generic_sends_ad_hoc_and_group_actions() -> None:
    """The same action in two groups is two buttons, templates are rendered, notification level left out"""
    sent = await _sent(GenericTransport, _generic(), actions=AD_HOC, action_groups=["garage", "shed"])
    assert sent["data"]["actions"] == [
        {"action": "CLOSE_DOOR", "title": "Close it"},
        {"action": "OPEN_DOOR", "title": "Open garage"},
        {"action": "LOG_MEDIUM", "title": "Log it"},
        {"action": "OPEN_DOOR", "title": "Open shed"},
    ]


async def test_generic_keeps_given_actions_which_win_a_clash() -> None:
    given = [{"action": "CLOSE_DOOR", "title": "Mine"}, {"action": "OPEN_DOOR", "title": "Also mine"}]
    data = {"actions": given, "colour": "red"}
    sent = await _sent(GenericTransport, _generic(), data=data, actions=AD_HOC, action_groups=["shed"])
    # not in the same group, so the shed's isn't a clash
    assert sent["data"] == {"actions": [*given, {"action": "OPEN_DOOR", "title": "Open shed"}], "colour": "red"}
    assert len(given) == 2


@pytest.mark.parametrize(
    "conf",
    [
        {"action": "notify.desk_pc"},
        _generic(raw=True),
        {"action": "script.alert", "options": {"features": {"actions": True}}},
    ],
)
async def test_generic_without_actions_is_unchanged(conf: dict[str, Any]) -> None:
    given = {"actions": [{"action": "CLOSE_DOOR", "title": "Mine"}]}
    sent = await _sent(GenericTransport, conf, data=given, actions=AD_HOC, action_groups=["garage"])
    assert sent.get("data", sent)["actions"] == given["actions"]


HASS_AGENT: dict[str, Any] = {"action": "notify.desk_pc", "options": {"handle_as_domain": "hass_agent"}}


async def test_hass_agent_sends_only_the_fields_it_has() -> None:
    link = {"action": "URI", "title": "Open", "uri": "https://my.home", "icon": "sfsymbols:bell", "destructive": True}
    given = [{"action": "MINE", "title": "Mine", "other": "kept"}]
    sent = await _sent(
        GenericTransport,
        HASS_AGENT,
        data={"actions": given, "duration": 10},
        actions=[link, *AD_HOC],
        action_groups=["shed"],
    )
    assert sent["message"] == "hello"
    assert sent["data"] == {
        "actions": [
            *given,
            {"action": "URI", "title": "Open", "uri": "https://my.home"},
            {"action": "CLOSE_DOOR", "title": "Close it"},
            {"action": "OPEN_DOOR", "title": "Open shed"},
        ],
        "duration": 10,
    }


@pytest.mark.parametrize(("given", "added"), [(0, 5), (3, 2), (6, 0)])
async def test_hass_agent_limited_to_what_windows_shows(
    given: int, added: int, caplog: pytest.LogCaptureFixture
) -> None:
    sent = await _sent(
        GenericTransport,
        HASS_AGENT,
        data={"actions": [{"action": f"GIVEN_{i}", "title": "Given"} for i in range(given)]},
        actions=[{"action": f"ADDED_{i}", "title": "Added"} for i in range(6)],
    )
    assert [a["title"] for a in sent["data"]["actions"]] == ["Given"] * given + ["Added"] * added
    assert "more than 5 actions" in caplog.text


async def test_hass_agent_features_can_be_overridden() -> None:
    conf = {"action": "notify.desk_pc", "options": {"handle_as_domain": "hass_agent", "features": {"actions": False}}}
    sent = await _sent(GenericTransport, conf, actions=AD_HOC)
    assert "data" not in sent


@pytest.mark.parametrize(
    ("options", "event"),
    [
        ({}, None),
        ({"handle_as_domain": "light"}, None),
        ({"handle_as_domain": "hass_agent"}, "hass_agent_notifications"),
        ({"handle_as_domain": "hass_agent", "action_event": "my_event"}, "my_event"),
    ],
)
async def test_generic_action_event(options: dict[str, Any], event: str | None) -> None:
    ctx = TestingContext(
        deliveries={"uut": {"transport": "generic", "action": "notify.desk_pc", "options": options}},
        viable_transport_types=[GenericTransport],
    )
    await ctx.test_initialize()
    delivery = ctx.delivery("uut")
    assert delivery.transport.action_event(delivery.options) == event


async def test_links_to_different_places_do_not_clash() -> None:
    """`URI` is how the Companion App says to open a link, so isn't the name of one action"""
    given = [{"action": "URI", "title": "Mine", "uri": "https://a.example"}]
    actions = [
        {"action": "URI", "title": "Same link", "uri": "https://a.example"},
        {"action": "URI", "title": "Other link", "uri": "https://b.example"},
        {"title": "No action"},
    ]
    sent = await _sent(MobilePushTransport, {}, target=["mobile_app_pixel"], data={"actions": given}, actions=actions)
    assert [a["title"] for a in sent["data"]["actions"]] == ["Mine", "Other link", "No action"]


async def test_mobile_push_given_actions_win_and_groups_get_link_titles() -> None:
    with patch.object(MobilePushTransport, "action_title", AsyncMock(return_value="A Page")):
        sent = await _sent(
            MobilePushTransport,
            {},
            target=["mobile_app_pixel"],
            data={"actions": [{"action": "CLOSE_DOOR", "title": "Mine"}]},
            actions=[*AD_HOC, {"action": "VIEW", "title": "View", "action_url": "https://my.home/page"}],
            action_groups=["shed"],
        )
    assert sent["data"]["actions"] == [
        {"action": "CLOSE_DOOR", "title": "Mine"},
        {"action": "VIEW", "title": "View", "action_url": "https://my.home/page", "action_url_title": "A Page"},
        {"action": "OPEN_DOOR", "title": "Open shed"},
    ]


async def test_telegram_gets_group_actions() -> None:
    sent = await _sent(
        TelegramTransport, {}, data={"telegram_chat_id": "123456789"}, actions=AD_HOC, action_groups=["garage"]
    )
    assert sent["inline_keyboard"] == [
        [
            ["Close it", "CLOSE_DOOR"],
            ["Open garage", "OPEN_DOOR"],
            ["Log it", "LOG_MEDIUM"],
        ]
    ]


HOUSE = """
action_groups:
  snoozes:
    - action: SUPERNOTIFY_SNOOZE_EVERYONE_EVERYTHING
      title: Quiet please
delivery:
  desk_pc:
    transport: generic
    action: notify.desk_pc
    target_required: never
    options:
      action_event: hass_agent_notifications
      features:
        actions: true
"""


async def test_hass_agent_snooze_for_the_person_at_the_pc(hass: HomeAssistant) -> None:
    """HASS.Agent fires the event over the Home Assistant API, so as the user whose token it has"""
    house = House(
        users={"Joe": "joe", "Jane": "jane"},
        config="""
delivery:
  desk_pc:
    transport: generic
    action: notify.desk_pc
    options:
      handle_as_domain: hass_agent
""",
        stub_actions=["notify.desk_pc"],
    )
    await house.setup(hass)
    try:
        hass.bus.async_fire(
            "hass_agent_notifications",
            {"device_name": "DESK", "action": "SUPERNOTIFY_SNOOZE_USER_EVERYTHING", "input": None, "uri": None},
            context=HAContext(user_id=house.user_ids["Jane"]),
        )
        await hass.async_block_till_done()
        snoozer = hass.config_entries.async_entries("supernotify")[0].runtime_data.context.snoozer
        assert [s.recipient for s in snoozer.snoozes.values()] == ["person.jane"]
    finally:
        house.cleanup()


async def test_only_configured_events_snooze(hass: HomeAssistant) -> None:
    house = House(
        users={"My User": "my_user"}, android_apps={"pixel": "My User"}, config=HOUSE, stub_actions=["notify.desk_pc"]
    )
    await house.setup(hass)
    try:
        await house.call("""
            message: Intruder
            delivery: desk_pc
            action_groups: snoozes
        """)
        await hass.async_block_till_done()
        assert house.service_calls["notify"][0].data["data"]["actions"] == [
            {"action": "SUPERNOTIFY_SNOOZE_EVERYONE_EVERYTHING", "title": "Quiet please"}
        ]
        snoozer = hass.config_entries.async_entries("supernotify")[0].runtime_data.context.snoozer
        pressed = {"device_name": "desk", "action": "SUPERNOTIFY_SNOOZE_EVERYONE_EVERYTHING"}

        hass.bus.async_fire("some_other_event", pressed)
        hass.bus.async_fire("hass_agent_notifications", {"action": "OPEN_DOOR"})
        hass.bus.async_fire("hass_agent_notifications", {"action": 3})
        await hass.async_block_till_done()
        assert not snoozer.snoozes

        hass.bus.async_fire("hass_agent_notifications", pressed)
        await hass.async_block_till_done()
        assert snoozer.is_global_snooze()

        snoozer.clear()
        hass.bus.async_fire("mobile_app_notification_action", pressed)
        await hass.async_block_till_done()
        assert snoozer.is_global_snooze()
    finally:
        house.cleanup()
