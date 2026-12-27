from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, Mock

import homeassistant.util.dt as dt_util
import pytest
from homeassistant.components import person
from homeassistant.const import STATE_HOME, STATE_NOT_HOME
from homeassistant.core import Context, State
from pytest_unordered import unordered

from custom_components.supernotify.const import CONF_PERSON, CONF_USER_ID
from custom_components.supernotify.hass_api import HomeAssistantAPI
from custom_components.supernotify.model import ConditionVariables
from custom_components.supernotify.notification import Notification
from custom_components.supernotify.people import PeopleRegistry, Recipient, RecipientNotifyEntity
from custom_components.supernotify.transports.mobile_push import MobilePushTransport

from .hass_setup_lib import TestingContext, register_mobile_app

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers import device_registry, entity_registry


async def test_people_registry_finds_people(hass: HomeAssistant) -> None:
    ctx = TestingContext(homeassistant=hass, components={"person": {}})
    await ctx.test_initialize()
    await person.async_create_person(hass, "Joe McTest")
    await person.async_create_person(hass, "Mae McTest")

    uut = PeopleRegistry([], ctx.hass_api)
    # only hass_api required, not initialized people registry
    assert uut.find_people() == ["person.joe_mctest", "person.mae_mctest"]


async def test_autoresolve_mobile_devices_for_no_devices(hass: HomeAssistant) -> None:
    hass_api: HomeAssistantAPI = HomeAssistantAPI(hass)
    uut = PeopleRegistry([], hass_api)
    await uut.initialize()
    assert uut.mobile_devices_for_person("person.test_user") == []


async def test_autoresolve_mobile_devices_for_devices(
    hass: HomeAssistant,
    device_registry: device_registry.DeviceRegistry,
    entity_registry: entity_registry.EntityRegistry,
) -> None:
    hass_api: HomeAssistantAPI = HomeAssistantAPI(hass)
    uut = PeopleRegistry([], hass_api)
    await uut.initialize()
    device = register_mobile_app(hass_api, person="person.test_user", device_name="Bobs Phone")
    assert device is not None
    mobiles = uut.mobile_devices_for_person("person.test_user")
    assert len(mobiles) == 1
    mobile = mobiles[0]

    assert mobile.manufacturer == "xUnit"
    assert mobile.model == "PyTest001"
    assert mobile.action == "notify.mobile_app_bobs_phone"
    assert mobile.mobile_app_id == "mobile_app_bobs_phone"
    assert mobile.device_tracker == "device_tracker.bobs_phone"
    assert mobile.device_id == device.id
    assert mobile.device_name == "Bobs Phone"


async def test_autoresolve_mobile_devices_blended_with_manual_registration(hass: HomeAssistant) -> None:
    ctx = TestingContext(
        homeassistant=hass,
        recipients="""
    - person: person.test_user
      mobile_devices:
        - mobile_app_id: mobile_app_old_laptop
        - mobile_app_id: mobile_app_ipad11
        - mobile_app_id: mobile_app_bobs_watch
        - mobile_app_id: mobile_app_bobs_broken_phone
          enabled: False
""",
        components={"person": {}},
        transport_types=[MobilePushTransport],
    )
    register_mobile_app(ctx.hass_api, person="person.test_user", device_name="Bobs Phone")
    register_mobile_app(ctx.hass_api, person="person.test_user", device_name="Bobs Watch")
    register_mobile_app(ctx.hass_api, person="person.test_user", device_name="Bobs Broken Phone")
    register_mobile_app(ctx.hass_api, person="person.test_user", device_name="Bobs Other Phone")
    await ctx.test_initialize()

    bob: Recipient = ctx.people_registry.people["person.test_user"]
    assert list(bob.enabled_mobile_devices) == unordered(
        "mobile_app_old_laptop",
        "mobile_app_ipad11",
        "mobile_app_bobs_watch",
        "mobile_app_bobs_phone",
        "mobile_app_bobs_other_phone",
    )

    n: Notification = Notification(ctx, "testing 123")
    await n.initialize()
    await n.deliver()
    assert n.delivered_envelopes[0].target.mobile_app_ids == unordered(
        "mobile_app_old_laptop",
        "mobile_app_ipad11",
        "mobile_app_bobs_watch",
        "mobile_app_bobs_phone",
        "mobile_app_bobs_other_phone",
    )


async def test_notification_delivers_to_recipient_with_only_a_user_id(hass: HomeAssistant) -> None:
    """A recipient configured with just user_id (no person:) still receives deliveries -
    mobile_app in real HA is owned by a User, a Person record is a separate, optional layer."""
    ctx = TestingContext(
        homeassistant=hass,
        recipients="""
    - user_id: known-user-id
      alias: Casual User
""",
        transport_types=[MobilePushTransport],
    )
    register_mobile_app(ctx.hass_api, person="person.unrelated", device_name="Casual Phone", user_id="known-user-id")
    await ctx.test_initialize()

    casual_user: Recipient = ctx.people_registry.people["user.casual_user"]
    assert list(casual_user.enabled_mobile_devices) == ["mobile_app_casual_phone"]

    n: Notification = Notification(ctx, "testing 123")
    await n.initialize()
    await n.deliver()
    assert n.delivered_envelopes[0].target.mobile_app_ids == ["mobile_app_casual_phone"]


def test_recipient_without_person_gets_synthetic_entity_id() -> None:
    """A recipient can be identified by user_id alone - HA's mobile_app integration itself
    only requires a User, a Person record is a separate, optional layer. entity_id here is
    never a real, registered HA entity - just this recipient's internal key."""
    recipient = Recipient({CONF_USER_ID: "abc123", "alias": "Casual User"})
    assert recipient.entity_id == "user.casual_user"
    assert recipient.user_id == "abc123"
    assert recipient.name == "casual_user"


async def test_autoresolve_mobile_devices_for_user_id_without_person(hass: HomeAssistant) -> None:
    hass_api: HomeAssistantAPI = HomeAssistantAPI(hass)
    register_mobile_app(hass_api, person="person.test_user", device_name="Bobs Phone", user_id="known-user-id")

    uut = PeopleRegistry([{CONF_USER_ID: "known-user-id", "alias": "Bob"}], hass_api)
    await uut.initialize()

    bob = uut.people["user.bob"]
    assert list(bob.enabled_mobile_devices) == ["mobile_app_bobs_phone"]


async def test_filter_recipients(hass: HomeAssistant) -> None:
    ctx = TestingContext(homeassistant=hass, components={"person": {}})
    await ctx.test_initialize()
    await person.async_create_person(hass, "Joe McTest")
    await person.async_create_person(hass, "Mae McTest")
    await hass.async_block_till_done()
    hass.states.async_set("person.joe_mctest", "home")
    hass.states.async_set("person.mae_mctest", "not_home")
    uut = PeopleRegistry([], ctx.hass_api, discover=True)
    await uut.initialize()

    assert len(uut.filter_recipients_by_occupancy("all_in")) == 0
    assert len(uut.filter_recipients_by_occupancy("all_out")) == 0
    assert len(uut.filter_recipients_by_occupancy("any_in")) == 2
    assert len(uut.filter_recipients_by_occupancy("any_out")) == 2
    assert len(uut.filter_recipients_by_occupancy("only_in")) == 1
    assert len(uut.filter_recipients_by_occupancy("only_out")) == 1

    assert {r.entity_id for r in uut.filter_recipients_by_occupancy("only_out")} == {"person.mae_mctest"}
    assert {r.entity_id for r in uut.filter_recipients_by_occupancy("only_in")} == {"person.joe_mctest"}


async def test_occupancy_permits_delivery(hass: HomeAssistant) -> None:
    """Unlike filter_recipients_by_occupancy() (which narrows which recipients a delivery
    reaches), occupancy_permits_delivery() decides whether the delivery is relevant at all -
    the check a delivery with its own fixed target (no recipients to filter) needs. only_in/
    only_out collapse to any_in/any_out here: they only make sense as a recipient filter."""
    ctx = TestingContext(homeassistant=hass, components={"person": {}})
    await ctx.test_initialize()
    await person.async_create_person(hass, "Joe McTest")
    await person.async_create_person(hass, "Mae McTest")
    await hass.async_block_till_done()
    hass.states.async_set("person.joe_mctest", "home")
    hass.states.async_set("person.mae_mctest", "not_home")
    uut = PeopleRegistry([], ctx.hass_api, discover=True)
    await uut.initialize()
    occupancy = uut.determine_occupancy()

    assert uut.occupancy_permits_delivery("all", occupancy) is True
    assert uut.occupancy_permits_delivery("none", occupancy) is False
    assert uut.occupancy_permits_delivery("all_in", occupancy) is False  # Mae is away
    assert uut.occupancy_permits_delivery("all_out", occupancy) is False  # Joe is home
    assert uut.occupancy_permits_delivery("any_in", occupancy) is True
    assert uut.occupancy_permits_delivery("any_out", occupancy) is True
    assert uut.occupancy_permits_delivery("only_in", occupancy) is True
    assert uut.occupancy_permits_delivery("only_out", occupancy) is True

    hass.states.async_set("person.joe_mctest", "not_home")
    occupancy = uut.determine_occupancy()
    assert uut.occupancy_permits_delivery("any_in", occupancy) is False
    assert uut.occupancy_permits_delivery("only_in", occupancy) is False
    assert uut.occupancy_permits_delivery("all_out", occupancy) is True


@pytest.mark.parametrize(
    ("joe_state", "occupancy", "any_in", "all_out", "only_in"),
    [
        ("home", ["ALL_HOME", "LONE_HOME", "SOME_HOME"], 2, 0, ["person.joe_mctest"]),
        ("not_home", ["ALL_AWAY"], 0, 2, []),
    ],
)
async def test_recipient_without_person_left_out_of_occupancy(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    joe_state: str,
    occupancy: list[str],
    any_in: int,
    all_out: int,
    only_in: list[str],
) -> None:
    """A user-only recipient, like a wall tablet's account, is neither home nor away - issue #221"""
    hass.states.async_set("person.joe_mctest", joe_state)
    uut = PeopleRegistry(
        [{CONF_PERSON: "person.joe_mctest"}, {CONF_USER_ID: "tablet-user-id", "alias": "Tablet"}],
        HomeAssistantAPI(hass),
    )
    await uut.initialize()
    assert uut.people["user.tablet"].enabled

    occupiers = uut.determine_occupancy()

    assert [r.entity_id for r in occupiers[STATE_HOME] + occupiers[STATE_NOT_HOME]] == ["person.joe_mctest"]
    assert ConditionVariables(occupiers=occupiers).occupancy == occupancy
    assert len(uut.filter_recipients_by_occupancy("any_in")) == any_in
    assert len(uut.filter_recipients_by_occupancy("all_out")) == all_out
    assert [r.entity_id for r in uut.filter_recipients_by_occupancy("only_in")] == only_in
    assert "Unexpected state" not in caplog.text


def test_recipient_notify_entity_record_notification(hass: HomeAssistant) -> None:
    """record_notification() is how Notification.record_result() reflects a delivery that went
    through supernotify.notify's main pipeline rather than a direct notify.recipient_alice call.
    On HA >= 2026.3 (where NotifyEntity._async_record_notification() exists) this uses the
    entity's own native `state`; on HA < 2026.3 it falls back to a separate last_notified
    attribute - see the docstring on RecipientNotifyEntity.record_notification() for why both
    paths exist. This test runs unmodified on both lanes and checks whichever mechanism this HA
    version actually provides."""
    recipient = Recipient({CONF_PERSON: "person.alice"})
    uut = RecipientNotifyEntity("entry123_recipient_alice", recipient, Mock())
    uut.hass = hass
    native = hasattr(uut, "_async_record_notification")

    if native:
        assert uut.state is None
    else:
        assert uut.extra_state_attributes == {"last_notified": None}

    before = dt_util.utcnow()
    uut.record_notification()
    after = dt_util.utcnow()

    if native:
        assert uut.state is not None
        recorded = dt_util.parse_datetime(uut.state)
        assert recorded is not None
        assert before <= recorded <= after
        assert hass.states.get("notify.recipient_alice").state == uut.state
    else:
        assert uut.extra_state_attributes is not None
        last_notified = uut.extra_state_attributes["last_notified"]
        recorded = dt_util.parse_datetime(last_notified)
        assert recorded is not None
        assert before <= recorded <= after
        assert hass.states.get("notify.recipient_alice").attributes["last_notified"] == last_notified


def test_recipient_notify_entity_record_notification_keeps_calling_context(hass: HomeAssistant) -> None:
    """The state change is attributed to the action call that caused it, so it shows against that
    call (and its user) in the logbook rather than as an unexplained change"""
    recipient = Recipient({CONF_PERSON: "person.alice"})
    uut = RecipientNotifyEntity("entry123_recipient_alice", recipient, Mock())
    uut.hass = hass
    calling_context = Context(user_id="user123", parent_id="parent456")

    uut.record_notification(calling_context)

    state = hass.states.get("notify.recipient_alice")
    assert state is not None
    assert state.context.id == calling_context.id
    assert state.context.user_id == "user123"
    assert state.context.parent_id == "parent456"


def test_recipient_notify_entity_record_notification_without_context(hass: HomeAssistant) -> None:
    recipient = Recipient({CONF_PERSON: "person.alice"})
    uut = RecipientNotifyEntity("entry123_recipient_alice", recipient, Mock())
    uut.hass = hass
    unrelated_context = Context()

    uut.record_notification()

    state = hass.states.get("notify.recipient_alice")
    assert state is not None
    assert state.context.id != unrelated_context.id


async def test_recipient_notify_entity_links_itself_to_recipient_on_added_to_hass(hass: HomeAssistant) -> None:
    """The Recipient needs a live reference to its RecipientNotifyEntity (not just the
    entity_id) so Envelope.record_recipient_notifications() can call record_notification()
    directly without a registry lookup - set/cleared alongside the pre-existing notify_entity_id
    tracking."""
    recipient = Recipient({CONF_PERSON: "person.alice"})
    uut = RecipientNotifyEntity("entry123_recipient_alice", recipient, Mock())
    uut.hass = hass
    uut.async_get_last_state = AsyncMock(return_value=None)  # type: ignore[method-assign]

    await uut.async_added_to_hass()

    assert recipient.notify_entity is uut
    assert recipient.notify_entity_id == "notify.recipient_alice"

    await uut.async_will_remove_from_hass()

    assert recipient.notify_entity is None
    assert recipient.notify_entity_id is None


async def test_recipient_notify_entity_restores_last_notified_on_added_to_hass(hass: HomeAssistant) -> None:
    """The recorded notification timestamp survives a restart via HA's own restore-state
    mechanism (NotifyEntity is already a RestoreEntity), same as the notification/failure
    counters restore themselves via SupernotifyCounterSensor. On HA >= 2026.3 this restore is
    native (NotifyEntity.async_internal_added_to_hass(), reading state.state); on HA < 2026.3 -
    where there's no such native mechanism - RecipientNotifyEntity.async_added_to_hass() does it
    manually from the last_notified attribute, same as before the refactor. This test runs
    unmodified on both lanes."""
    recipient = Recipient({CONF_PERSON: "person.alice"})
    uut = RecipientNotifyEntity("entry123_recipient_alice", recipient, Mock())
    uut.hass = hass
    native = hasattr(uut, "_async_record_notification")

    if native:
        restored_state = State("notify.recipient_alice", "2026-09-07T09:00:00+00:00")
        uut.async_get_last_state = AsyncMock(return_value=restored_state)  # type: ignore[method-assign]
        # async_internal_added_to_hass() (unlike async_added_to_hass()) is normally only called
        # by the entity platform machinery, which sets self.platform first - stub the bit of it
        # this method actually touches.
        uut.platform = Mock(platform_name="notify", config_entry=None)
        await uut.async_internal_added_to_hass()
        assert uut.state == "2026-09-07T09:00:00+00:00"
    else:
        restored_state = State(
            "notify.recipient_alice", "2026-09-07T09:00:00+00:00", {"last_notified": "2026-09-07T09:00:00+00:00"}
        )
        uut.async_get_last_state = AsyncMock(return_value=restored_state)  # type: ignore[method-assign]
        await uut.async_added_to_hass()
        assert uut.extra_state_attributes == {"last_notified": "2026-09-07T09:00:00+00:00"}


async def test_repair_raised_for_mobile_device_with_no_notify_action(hass: HomeAssistant) -> None:
    from homeassistant.helpers import issue_registry as ir

    from tests.components.supernotify.ha_testing import async_mock_service

    async_mock_service(hass, "notify", "mobile_app_ipad11")
    ctx = TestingContext(
        homeassistant=hass,
        recipients="""
    - person: person.test_user
      mobile_devices:
        - mobile_app_id: mobile_app_ipad11
        - mobile_app_id: mobile_app_jphone
        - mobile_app_id: mobile_app_bobs_broken_phone
          enabled: False
""",
        components={"person": {}},
    )
    await ctx.test_initialize()

    issues = [i for (domain, i) in ir.async_get(hass).issues if domain == "supernotify" and "mobile_app" in i]
    assert issues == ["recipient_test_user_mobile_app_mobile_app_jphone_not_found"]
    issue = ir.async_get(hass).async_get_issue("supernotify", issues[0])
    assert issue is not None
    assert issue.translation_key == "recipient_mobile_app_not_found"
    assert issue.translation_placeholders == {"recipient": "person.test_user", "mobile_app": "mobile_app_jphone"}
    assert issue.is_fixable is False


async def test_refresh_mobile_devices_follows_a_re_paired_phone(hass: HomeAssistant) -> None:
    from homeassistant.helpers import device_registry as dr
    from homeassistant.helpers import issue_registry as ir

    ctx = TestingContext(
        homeassistant=hass,
        recipients="""
    - person: person.test_user
      mobile_devices:
        - mobile_app_id: mobile_app_ipad11
""",
        components={"person": {}},
        transport_types=[MobilePushTransport],
    )
    watch = register_mobile_app(ctx.hass_api, person="person.test_user", device_name="Bobs Watch")
    assert watch is not None
    await ctx.test_initialize()
    bob: Recipient = ctx.people_registry.people["person.test_user"]
    assert list(bob.enabled_mobile_devices) == unordered("mobile_app_ipad11", "mobile_app_bobs_watch")

    def issues() -> list[str]:
        return [i for (domain, i) in ir.async_get(hass).issues if domain == "supernotify" and "mobile_app" in i]

    assert issues() == ["recipient_test_user_mobile_app_mobile_app_ipad11_not_found"]

    # the watch is re-paired under a new name, and the configured iPad's app turns up
    dr.async_get(hass).async_remove_device(watch.id)
    hass.services.async_remove("notify", "mobile_app_bobs_watch")
    register_mobile_app(ctx.hass_api, person="person.test_user", device_name="Orologio")
    hass.services.async_register("notify", "mobile_app_ipad11", lambda _call: None)

    ctx.people_registry.refresh_mobile_devices()

    assert list(bob.enabled_mobile_devices) == unordered("mobile_app_ipad11", "mobile_app_orologio")
    assert bob.target("mobile_push").mobile_app_ids == unordered("mobile_app_ipad11", "mobile_app_orologio")
    assert issues() == []


async def test_discovered_mobile_device_with_no_notify_action_is_left_out(hass: HomeAssistant) -> None:
    """An Apple Watch registers as a mobile app with no push token, so never has a notify action"""
    from homeassistant.helpers import issue_registry as ir

    ctx = TestingContext(homeassistant=hass, recipients="- person: person.test_user", components={"person": {}})
    register_mobile_app(ctx.hass_api, person="person.test_user", device_name="Bobs Phone")
    register_mobile_app(ctx.hass_api, person="person.test_user", device_name="Bobs Watch")
    hass.services.async_remove("notify", "mobile_app_bobs_watch")
    await ctx.test_initialize()
    bob: Recipient = ctx.people_registry.people["person.test_user"]

    assert list(bob.mobile_devices) == ["mobile_app_bobs_phone"]
    assert [i for (domain, i) in ir.async_get(hass).issues if domain == "supernotify" and "mobile_app" in i] == []

    # picked up if its notify action turns up later
    hass.services.async_register("notify", "mobile_app_bobs_watch", lambda _call: None)
    ctx.people_registry.refresh_mobile_devices()
    assert list(bob.mobile_devices) == unordered("mobile_app_bobs_phone", "mobile_app_bobs_watch")

    # and no repair if a discovered device's notify action goes away again, only a configured one's
    hass.services.async_remove("notify", "mobile_app_bobs_watch")
    bob.check_mobile_actions(ctx.hass_api)
    assert [i for (domain, i) in ir.async_get(hass).issues if domain == "supernotify" and "mobile_app" in i] == []


async def test_recipient_notify_entity_ignores_unknown_arguments(mock_hass_api: HomeAssistantAPI) -> None:
    """From 2027.1 Home Assistant may pass keyword arguments beyond message and title"""
    recipient = Recipient({CONF_PERSON: "person.alice"})
    engine = AsyncMock()
    uut = RecipientNotifyEntity("entry123_recipient_alice", recipient, engine)

    await uut.async_send_message("Dinner", title="Kitchen", later_argument="x")

    engine.async_send_message.assert_awaited_once()
    assert engine.async_send_message.await_args.args == ("Dinner",)
    assert engine.async_send_message.await_args.kwargs["title"] == "Kitchen"
    assert "later_argument" not in engine.async_send_message.await_args.kwargs
