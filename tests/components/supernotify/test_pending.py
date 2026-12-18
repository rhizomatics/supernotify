"""The pending notification lifecycle through the actual Home Assistant actions."""

import asyncio
import datetime as dt
from contextvars import ContextVar
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import Context, Event, HomeAssistant, ServiceCall, SupportsResponse, callback
from homeassistant.exceptions import ServiceValidationError

from custom_components.supernotify.sentences import async_respond

from .test_live import _later
from .test_sentences import JEY_USER_ID, _setup


async def call(hass: HomeAssistant, action: str, **data: Any) -> dict[str, Any]:
    result = await hass.services.async_call("supernotify", action, data, blocking=True, return_response=True)
    assert result is not None
    return dict(result)


async def test_pending_lifecycle(hass: HomeAssistant) -> None:
    engine, _ = await _setup(hass)
    events = []

    @callback
    def record(event: Event) -> None:
        events.append(event)

    for name in ("created", "updated", "read", "acknowledged", "dismissed", "expired"):
        hass.bus.async_listen(f"supernotify_notification_{name}", record)
    await call(hass, "notify", message="Ordinary")
    data = {"notification_id": "laundry", "persistent": True, "title": "Laundry"}
    await call(hass, "notify", message="Preview", dry_run="simulate", **data)
    assert (await call(hass, "get_pending_notifications"))["notifications"] == []
    await call(hass, "notify", message="Done", **data)
    await call(hass, "notify", message="Still waiting", **data)
    result = await call(hass, "get_pending_notifications")
    assert result["count"] == 1
    assert result["notifications"][0]["message"] == "Still waiting"
    assert "Still waiting" in await async_respond(engine, "pending_read", {}, Context())
    assert (await call(hass, "get_pending_notifications"))["notifications"][0]["read"]
    await async_respond(engine, "pending_clear_one", {"name": "laundry"}, Context())
    assert (await call(hass, "get_pending_notifications"))["count"] == 0
    await hass.async_block_till_done()
    assert [e.event_type.split("_")[-1] for e in events] == ["created", "updated", "read", "dismissed"]


async def test_private_and_clear_on_read(hass: HomeAssistant) -> None:
    engine, _ = await _setup(hass)
    await call(
        hass,
        "notify",
        message="Private",
        notification_id="mail",
        persistent=True,
        pending_for="person.jey_burrows",
        clear_on_read=True,
    )
    assert "Private" not in await async_respond(engine, "pending_read", {}, Context())
    await async_respond(engine, "pending_clear_all", {}, Context())
    user = Context(user_id=JEY_USER_ID)
    assert "Private" in await async_respond(engine, "pending_read", {}, user)
    assert "Private" not in await async_respond(engine, "pending_read", {}, user)


async def test_reload_and_expiry(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    await _setup(hass)
    await call(hass, "notify", persistent=True, notification_id="wash", message="Dry", expires_in="00:02:00")
    await call(hass, "mark_notification_read", notification_id="wash")
    await hass.async_block_till_done()
    entry = hass.config_entries.async_entries("supernotify")[0]
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    events = []
    hass.bus.async_listen("supernotify_notification_expired", events.append)
    assert (await call(hass, "get_pending_notifications"))["notifications"][0]["read"]
    await _later(hass, freezer, dt.timedelta(minutes=3))
    assert (await call(hass, "get_pending_notifications"))["count"] == 0
    assert [e.data["notification_id"] for e in events] == ["wash"]


async def test_voice_priority_and_ambiguity(hass: HomeAssistant) -> None:
    engine, _ = await _setup(hass)
    for key, priority in (("washer", "medium"), ("leak", "critical")):
        await call(
            hass, "notify", persistent=True, notification_id=key, title="Laundry", message=key, priority=priority
        )
    assert "2" in await async_respond(engine, "pending_count", {}, Context())
    assert "2" in await async_respond(engine, "pending_count", {}, Context(), "it")
    assert "Nothing" in await async_respond(engine, "pending_clear_one", {"name": "Laundry"}, Context())
    assert await async_respond(engine, "pending_critical", {}, Context()) == "leak"
    assert (await call(hass, "dismiss_all_notifications"))["count"] == 1
    assert (await call(hass, "get_pending_notifications", priority="critical"))["count"] == 1
    await async_respond(engine, "pending_ack", {"name": "leak"}, Context())
    assert (await call(hass, "get_pending_notifications"))["count"] == 0


@pytest.mark.parametrize("operation", ["acknowledged", "dismissed"])
async def test_mobile_revision(hass: HomeAssistant, operation: str) -> None:
    await _setup(hass)

    def press(revision: str) -> None:
        hass.bus.async_fire("mobile_app_notification_action", {"action": f"SUPERNOTIFY_PENDING_{operation}_{revision}"})

    data = {"persistent": True, "mobile_ack": True, "notification_id": "wash"}
    first = await call(hass, "notify", message="Done", **data)
    second = await call(hass, "notify", message="Still waiting", **data)
    press(first["id"])
    await hass.async_block_till_done()
    assert (await call(hass, "get_pending_notifications"))["count"] == 1
    press(second["id"])
    await hass.async_block_till_done()
    assert (await call(hass, "get_pending_notifications"))["count"] == 0


async def test_personal_visibility(hass: HomeAssistant) -> None:
    engine, _ = await _setup(hass)
    for opts in (
        {},
        {"notification_id": "test", "pending_for": "person.unknown"},
        {"notification_id": "test", "target": "person.bob"},
        {"notification_id": "test", "expires_in": "00:00:00"},
    ):
        with pytest.raises(ServiceValidationError):
            await call(hass, "notify", persistent=True, message="test", **opts)
    events = []
    hass.bus.async_listen("supernotify_notification_created", events.append)
    await call(
        hass,
        "notify",
        persistent=True,
        notification_id="test",
        pending_for="person.jey_burrows",
        message="Secret",
        title="Secret",
    )
    await hass.async_block_till_done()
    assert "Secret" not in str(events[0].data)
    with pytest.raises(ServiceValidationError):
        await call(hass, "notify", persistent=True, notification_id="test", message="Public")
    for command in ("last", "pending_read", "pending_clear_all"):
        assert "Secret" not in await async_respond(engine, command, {}, Context(user_id=JEY_USER_ID), shared=True)
    assert (await call(hass, "dismiss_notification", notification_id="test"))["count"] == 0
    assert "Secret" in await async_respond(engine, "pending_read", {}, Context(user_id=JEY_USER_ID))


async def test_acknowledge_and_dismiss(hass: HomeAssistant) -> None:
    await _setup(hass)
    for op in ("acknowledge_notification", "dismiss_notification"):
        await call(
            hass, "notify", message="Your mail arrived", force_resend=True, persistent=True, notification_id="mail"
        )
        assert (await call(hass, op, notification_id="mail"))["count"] == 1
        assert (await call(hass, op, notification_id="mail"))["count"] == 0


def test_sentence_matches() -> None:
    from custom_components.supernotify.sentences import SENTENCES

    hassil = pytest.importorskip("hassil")
    for language, phrases in {
        "en": {
            "clear the laundry notification": "pending_clear_one",
            "read my notifications": "pending_read",
            "snooze the laundry notification for ten minutes": "pending_snooze",
            "acknowledge and snooze the laundry notification": "pending_snooze",
            "read my critical notifications": "pending_critical",
            "clear my notifications": "pending_clear_all",
            "do I have any notifications": "pending_count",
            "repeat the last notification": "last",
        },
        "it": {"leggi le mie notifiche": "pending_read", "cancella la notifica bucato": "pending_clear_one"},
    }.items():
        intents = hassil.Intents.from_dict({
            "language": language,
            "intents": {
                k: {"data": [{"sentences": v}]}
                for k, v in SENTENCES[language].items()
                if k.startswith("pending") or k == "last"
            },
            "lists": {"name": {"wildcard": True}, "minutes": {"wildcard": True}},
        })
        for phrase, command in phrases.items():
            result = hassil.recognize(phrase, intents)
            assert result and result.intent.name == command
            if command == "pending_clear_one":
                assert result.entities["name"].value in ("laundry", "bucato")


async def test_shared_voice_requests(hass: HomeAssistant) -> None:
    initialize = AsyncMock(return_value=lambda: None)
    with (
        patch("custom_components.supernotify.sentences.async_validate_trigger_config", AsyncMock()),
        patch("custom_components.supernotify.sentences.async_initialize_triggers", initialize),
    ):
        engine, _ = await _setup(hass, sentence_commands=True)
    action = initialize.call_args.args[2]
    inbox = engine.inbox
    jey = inbox.people.people["person.jey_burrows"]
    bob = inbox.people.people["person.bob"]
    jey.voice_match_speaker = "office"
    bob.voice_match_speaker = "studio"
    for key, person in [("laundry", "household"), ("post", jey.entity_id), ("parcel", bob.entity_id)]:
        await call(hass, "notify", message=key, notification_id=key, persistent=True, pending_for=person)

    current: ContextVar[str | None] = ContextVar("test_speaker")
    sentences: list[str] = []

    async def lookup(call: ServiceCall) -> dict[str, str | None]:
        sentences.append(call.data["sentence"])
        await asyncio.sleep(0)
        if current.get() == "failure":
            raise ServiceValidationError("unavailable")
        return {"speaker": current.get()}

    async def ask(profile: str | None, command: str = "pending_read", name: str = "") -> str:
        current.set(profile)
        result = await action({
            "trigger": {
                "id": f"en.{command}",
                "sentence": "Read my notifications!",
                "slots": {"name": name},
                "satellite_id": "assist_satellite.kitchen",
                "user_input": {"context": {"user_id": JEY_USER_ID}},
            }
        })
        return str(result.conversation_response)

    assert await ask("office") == "laundry"
    hass.services.async_register("voice_match_speaker", "lookup", lookup, supports_response=SupportsResponse.ONLY)
    first, second = await asyncio.gather(ask("office"), ask("studio"))
    assert sentences == ["Read my notifications!"] * 2
    assert "post" in first and "laundry" in first and "parcel" not in first
    assert "parcel" in second and "laundry" in second and "post" not in second
    assert "2" in await ask("studio", "pending_count")
    assert "parcel" in await ask("studio", "last")
    assert "parcel" not in await ask("office", "last")
    for profile in (None, "failure", "Bob", "STUDIO"):
        assert await ask(profile) == "laundry"
    jey.voice_match_speaker = "studio"
    assert await ask("studio") == "laundry"
    jey.voice_match_speaker = "office"
    bob.enabled = False
    assert await ask("studio") == "laundry"
    bob.enabled = True
    await ask("office", "pending_ack", "parcel")
    await ask("office", "pending_clear_all")
    assert set(inbox.items) == {("parcel", "person.bob")}
    await ask("studio", "pending_clear_one", "parcel")
    assert not inbox.items


async def test_acknowledge_and_snooze(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    """A temporary acknowledgment wins over clear-on-read, survives reload and wakes only once."""
    engine, calls = await _setup(hass)
    sent = await call(
        hass,
        "notify",
        persistent=True,
        notification_id="library",
        message="Reserved book",
        default_snooze="00:05:00",
        clear_on_read=True,
        reminder_delivery="chat",
        remind_in="00:01:00",
    )
    user = Context(user_id=JEY_USER_ID)
    payload = {"notification_id": sent["id"], "snooze": True}
    await hass.services.async_call("supernotify", "acknowledge", payload, blocking=True, context=user)
    assert not engine.inbox.visible(user)
    assert not (await call(hass, "dismiss_all_notifications"))["count"]
    row = (await call(hass, "get_pending_notifications", include_snoozed=True))["notifications"][0]
    assert row["status"] == "snoozed" and row["acknowledged_at"]
    assert not (await call(hass, "get_notification_history"))["count"]
    await hass.async_block_till_done()
    entry = hass.config_entries.async_entries("supernotify")[0]
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    await _later(hass, freezer, dt.timedelta(minutes=4))
    assert len(calls) == 1
    assert not (await call(hass, "get_pending_notifications"))["count"]
    await _later(hass, freezer, dt.timedelta(minutes=1, seconds=1))
    row = (await call(hass, "get_pending_notifications"))["notifications"][0]
    assert row["status"] == "pending" and row["reminder_result"] == "sent"
    assert len(calls) == 2 and calls[1].data["message"] == "A message is waiting."
    assert len(row["reminder_ids"]) == 1
    await hass.services.async_call(
        "supernotify", "acknowledge", {"notification_id": row["reminder_ids"][0]}, blocking=True, context=user
    )
    await _later(hass, freezer, dt.timedelta(hours=1))
    assert len(calls) == 2
    assert not (await call(hass, "get_pending_notifications"))["count"]
    assert (await call(hass, "get_notification_history"))["notifications"][0]["status"] == "acknowledged"
    await _later(hass, freezer, dt.timedelta(days=31))
    assert not (await call(hass, "get_notification_history"))["count"]


async def test_independent_recipients(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    engine, _ = await _setup(hass)
    jey = "person.jey_burrows"
    bob = "person.bob"
    sent = await call(hass, "notify", message="Book", pending_for=[jey, bob], persistent=True, notification_id="book")
    user = Context(user_id=JEY_USER_ID)
    inbox = engine.inbox
    data = {"notification_id": sent["id"], "snooze_for": "00:02:00"}
    for ctx, extra in [(Context(), {}), (user, {"person": bob}), (Context(user_id="unknown"), {"person": jey})]:
        await hass.services.async_call("supernotify", "acknowledge", {**data, **extra}, blocking=True, context=ctx)
    assert len(inbox.visible(user)) == 1
    await hass.services.async_call("supernotify", "acknowledge", data, blocking=True, context=user)
    assert not inbox.visible(user)
    assert len(inbox.visible_for(bob, None)) == 1
    await _later(hass, freezer, dt.timedelta(seconds=121))
    assert len(inbox.visible(user)) == 1
    await hass.services.async_call(
        "supernotify", "acknowledge", {"notification_id": sent["id"]}, blocking=True, context=user
    )
    assert len(inbox.visible_for(bob, None)) == 1 and not inbox.visible(user)
    assert not (await call(hass, "get_notification_history"))["count"]
    history = await hass.services.async_call(
        "supernotify", "get_notification_history", {}, blocking=True, return_response=True, context=user
    )
    assert history and history["notifications"][0]["person"] == jey


async def test_default_override_resume_expiry(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    engine, calls = await _setup(hass)
    data = {"notification_id": "library"}
    sent = await call(
        hass,
        "notify",
        **data,
        persistent=True,
        message="Book",
        mobile_ack=True,
        expires_in="00:15:00",
        reminder_delivery="chat",
    )
    key = sent["id"]
    assert (await call(hass, "acknowledge_notification", **data, revision="old", snooze=True))["count"] == 0
    hass.bus.async_fire("mobile_app_notification_action", {"action": f"SUPERNOTIFY_PENDING_snooze_{key}"})
    await hass.async_block_till_done()
    item = engine.inbox.items[("library", None)]
    assert item.status == "snoozed" and item.default_snooze == 3600
    assert (await call(hass, "resume_notification", **data))["count"] == 1
    assert item.status == "pending" and item.remind_at is None
    assert (await call(hass, "acknowledge_notification", **data, snooze_for="00:02:00"))["count"] == 1
    await _later(hass, freezer, dt.timedelta(seconds=121))
    assert item.status == "pending" and len(calls) == 2
    assert (await call(hass, "snooze_notification", **data))["count"] == 1
    await _later(hass, freezer, dt.timedelta(hours=2))
    assert len(calls) == 2 and item.status == "expired"


async def test_voice_snooze(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    engine, _ = await _setup(hass)
    await call(hass, "notify", persistent=True, notification_id="laundry", message="Done", default_snooze="00:01:00")
    for minutes, seconds in [("", 61), ("ten", 601)]:
        reply = await async_respond(engine, "pending_snooze", {"name": "laundry", "minutes": minutes}, Context())
        assert "snoozed" in reply
        await _later(hass, freezer, dt.timedelta(seconds=seconds - 2))
        assert not engine.inbox.visible(None)
        await _later(hass, freezer, dt.timedelta(seconds=2))
        assert len(engine.inbox.visible(None)) == 1


async def test_scheduled_reminder(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    engine, calls = await _setup(hass)
    data = {"persistent": True, "notification_id": "alarm", "message": "Alarm", "remind_in": "00:02:00"}
    for extra in ({}, {"reminder_delivery": "unknown"}, {"reminder_delivery": "chat", "expires_in": "00:01:00"}):
        with pytest.raises(ServiceValidationError):
            await call(hass, "notify", **data, **extra)
    await call(hass, "notify", **data, reminder_delivery="chat")
    await _later(hass, freezer, dt.timedelta(minutes=3))
    assert len(calls) == 2 and len(engine.inbox.items) == 1
    await _later(hass, freezer, dt.timedelta(hours=1))
    assert len(calls) == 2


async def test_standalone_inbox_and_panel(hass: HomeAssistant) -> None:
    from homeassistant.components.frontend import async_panel_exists

    hass.config.components.add("frontend")
    engine, calls = await _setup(hass)
    assert async_panel_exists(hass, "supernotify-inbox")
    await call(hass, "notify", message="Preview", inbox_only=True, dry_run="simulate")
    assert not engine.inbox.items
    result = await call(hass, "notify", message="Library", inbox_only=True)
    assert not calls
    item = engine.inbox.visible(None)[0]
    assert result["pending_id"] == item.notification_id and result["id"] == item.revision
    assert item.priority == "medium"
    entry = hass.config_entries.async_entries("supernotify")[0]
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert async_panel_exists(hass, "supernotify-inbox")
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert not async_panel_exists(hass, "supernotify-inbox")


async def test_overdue_snooze_and_cancelled_delivery(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    engine, calls = await _setup(hass)
    data = {"inbox_only": True, "message": "Library", "notification_id": "book", "reminder_delivery": "chat"}
    original = await call(hass, "notify", **data)
    await call(hass, "acknowledge_notification", notification_id="book", snooze=True)
    await hass.async_block_till_done()
    entry = hass.config_entries.async_entries("supernotify")[0]
    assert await hass.config_entries.async_unload(entry.entry_id)
    freezer.tick(dt.timedelta(hours=2))
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await _later(hass, freezer, dt.timedelta(seconds=2))
    assert len(calls) == 1
    await call(hass, "notify", **data, remind_in="00:01:00")
    await hass.services.async_call(
        "supernotify",
        "acknowledge",
        {"notification_id": original["id"]},
        blocking=True,
        context=Context(user_id=JEY_USER_ID),
    )
    assert (await call(hass, "get_pending_notifications"))["count"] == 1
    await call(hass, "dismiss_notification", notification_id="book")
    await _later(hass, freezer, dt.timedelta(minutes=2))
    assert len(calls) == 1
    assert engine.inbox.stopped


async def test_inbox_write_and_duration_validation(hass: HomeAssistant) -> None:
    import voluptuous as vol
    from homeassistant.exceptions import Unauthorized

    _, calls = await _setup(hass)
    data = {"inbox_only": True, "message": "Library", "notification_id": "book"}
    with pytest.raises(Unauthorized):
        await hass.services.async_call("supernotify", "notify", data, blocking=True, context=Context(user_id="unknown"))
    for invalid in (
        {"delivery": "chat"},
        {"pending_for": ["person.bob", "household"]},
        {"pending_for": ["person.bob", "person.bob"]},
    ):
        with pytest.raises(ServiceValidationError):
            await call(hass, "notify", **data, **invalid)
    await call(hass, "notify", **data)
    for delay in ("00:00:00", "-00:01:00", {"days": 366}):
        with pytest.raises(vol.Invalid):
            await call(hass, "acknowledge_notification", notification_id="book", snooze_for=delay)
    assert not calls
    assert (await call(hass, "get_pending_notifications"))["count"] == 1


async def test_read_during_snooze_preserves_wake(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    """A delayed mark-read must not turn a temporary acknowledgment into a permanent one."""
    engine, calls = await _setup(hass)
    key = {"notification_id": "library"}
    await call(hass, "notify", **key, inbox_only=True, message="Library", clear_on_read=True, default_snooze="00:05:00")
    await call(hass, "acknowledge_notification", **key, snooze=True)
    assert (await call(hass, "mark_notification_read", **key))["count"] == 0
    await _later(hass, freezer, dt.timedelta(minutes=5, seconds=1))
    assert not calls
    assert [item.notification_id for item in engine.inbox.visible(None)] == ["library"]
    assert (await call(hass, "mark_notification_read", **key))["count"] == 1
    assert not engine.inbox.visible(None)


async def test_snooze_retains_priority_and_default(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    engine, calls = await _setup(hass)
    key = {"notification_id": "pickup"}
    await call(
        hass,
        "notify",
        **key,
        inbox_only=True,
        message="Pickup",
        priority="high",
        reminder_delivery="chat",
        default_snooze="00:05:00",
    )
    await call(hass, "acknowledge_notification", **key, snooze_for="00:01:00")
    await _later(hass, freezer, dt.timedelta(seconds=61))
    assert len(calls) == 1
    reminder = engine.last_notification
    assert reminder and reminder.priority == "high"
    assert reminder.pending_id == "pickup"
    await call(hass, "acknowledge_notification", **key, snooze=True)
    await _later(hass, freezer, dt.timedelta(minutes=4))
    assert len(calls) == 1
    await _later(hass, freezer, dt.timedelta(minutes=1, seconds=1))
    assert len(calls) == 2
