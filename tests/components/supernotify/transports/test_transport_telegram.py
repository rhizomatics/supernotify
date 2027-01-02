"""Tests for Telegram transport in SuperNotify."""

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.const import CONF_TARGET
from homeassistant.core import HomeAssistant

from custom_components.supernotify.const import (
    ATTR_ACTIONS,
    ATTR_PHONE,
    ATTR_PRIORITY,
    CONF_TRANSPORT,
    PRIORITY_CRITICAL,
    PRIORITY_HIGH,
    PRIORITY_LOW,
    PRIORITY_MEDIUM,
    PRIORITY_MINIMUM,
    TRANSPORT_TELEGRAM,
)
from custom_components.supernotify.delivery import Delivery
from custom_components.supernotify.envelope import Envelope
from custom_components.supernotify.model import DebugTrace, SuppressionReason, Target, TransportFeature
from custom_components.supernotify.notification import Notification
from custom_components.supernotify.transports.telegram import (
    TelegramTransport,
    _build_inline_keyboard,
    _normalise_inline_keyboard,
)
from tests.components.supernotify.hass_setup_lib import TestingContext
from tests.components.supernotify.transports.schema_usage import SchemaCase, assert_schema_usage, sizes

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _ctx() -> TestingContext:
    return TestingContext(
        deliveries={"telegram_test": {CONF_TRANSPORT: TRANSPORT_TELEGRAM}},
        transport_types=[TelegramTransport],
    )


def _mock_hass_api() -> MagicMock:
    mock = MagicMock()
    mock.call_service = AsyncMock(return_value={})
    mock.media_web_path = None
    return mock


def _envelope(
    ctx: TestingContext,
    message: str = "Test telegram",
    title: str | None = None,
    data: dict | None = None,
    media: dict | None = None,
    priority: str | None = None,
    chat_id: str | None = "123456789",
) -> Envelope:
    """Build a real Envelope for deliver(). chat_id delivered via telegram_chat_id data key."""
    action_data: dict = {}
    if priority:
        action_data[ATTR_PRIORITY] = priority
    if media:
        action_data["media"] = media

    merged: dict = {}
    if chat_id is not None:
        merged["telegram_chat_id"] = chat_id
    if data:
        merged.update(data)  # caller data overrides the default chat_id

    uut = ctx.transport(TRANSPORT_TELEGRAM)
    return Envelope(
        Delivery("telegram_test", ctx.delivery_config("telegram_test"), uut),
        Notification(ctx, message=message, title=title, action_data=action_data or None),
        data=merged or None,
    )


# ---------------------------------------------------------------------------
# Supported features
# ---------------------------------------------------------------------------


def test_supported_features() -> None:
    ctx = _ctx()
    uut = TelegramTransport(ctx)
    features = uut.supported_features
    assert features & TransportFeature.MESSAGE
    assert features & TransportFeature.TITLE
    assert features & TransportFeature.IMAGES
    assert features & TransportFeature.ACTIONS
    assert features & TransportFeature.SNAPSHOT_IMAGE


def test_default_config() -> None:
    ctx = _ctx()
    uut = TelegramTransport(ctx)
    config = uut.default_config
    assert config.delivery_defaults.action == "telegram_bot.send_message"


# ---------------------------------------------------------------------------
# Implicit selection off a telegram_chat_id target (target-driven implicit selection)
# ---------------------------------------------------------------------------


async def test_implicit_standard_delivery_skipped_without_chat_id_target() -> None:
    """The auto-generated standard `telegram` delivery is `default` inclusion, but without
    an explicit call/scenario/recipient ask and no `telegram_chat_id:` target, it's a
    routine non-event, not an attempt."""
    ctx = TestingContext()
    await ctx.test_initialize()
    n = Notification(ctx, message="no chat id here")
    await n.initialize()
    await n.deliver()

    assert n.delivered == 0
    assert n.missed == 0
    ctx.hass.services.async_call.assert_not_called()  # type: ignore


async def test_implicit_standard_delivery_fires_with_dict_chat_id_target() -> None:
    """The same standard delivery fires once a `telegram_chat_id:` target makes it relevant -
    dict shape."""
    ctx = TestingContext()
    await ctx.test_initialize()
    n = Notification(ctx, message="hello", target={"telegram_chat_id": "215678938"})
    await n.initialize()
    await n.deliver()

    assert n.delivered == 1
    service_data = ctx.hass.services.async_call.call_args.kwargs["service_data"]  # type: ignore
    assert service_data["chat_id"] == [215678938]


@pytest.mark.parametrize(
    ("chat_id", "expected"),
    [
        pytest.param("215678938", 215678938, id="private_chat_positive_id"),
        pytest.param("-987654321", -987654321, id="group_chat_negative_id"),
    ],
)
async def test_implicit_standard_delivery_fires_with_flat_list_prefixed_target(chat_id: str, expected: int) -> None:
    """The primary, documented way to trigger this: a flat target list with a
    `telegram_chat_id:` prefix, no other config or action data needed - see CHANGELOG.
    Telegram group/channel chat_ids are negative integers, unlike private chat ids - both
    must survive the `category:value` prefix parsing (`Target.__init__`'s flat-list branch)
    and the transport's own `int(raw_target)` conversion unmangled."""
    ctx = TestingContext()
    await ctx.test_initialize()
    n = Notification(ctx, message="hello", target=[f"telegram_chat_id:{chat_id}"])
    await n.initialize()
    await n.deliver()

    assert n.delivered == 1
    service_data = ctx.hass.services.async_call.call_args.kwargs["service_data"]  # type: ignore
    assert service_data["chat_id"] == [expected]


# ---------------------------------------------------------------------------
# Happy path delivery
# ---------------------------------------------------------------------------


async def test_deliver_basic_message() -> None:
    ctx = _ctx()
    await ctx.test_initialize()
    uut = ctx.transport(TRANSPORT_TELEGRAM)
    mock_api = _mock_hass_api()
    uut.hass_api = mock_api

    result = await uut.deliver(_envelope(ctx, message="Hello from SuperNotify"))

    assert result is True
    mock_api.call_service.assert_called_once()


async def test_link_left_out_is_in_the_debug_trace() -> None:
    ctx = _ctx()
    await ctx.test_initialize()
    uut = ctx.transport(TRANSPORT_TELEGRAM)
    uut.hass_api = _mock_hass_api()
    envelope = _envelope(ctx, message="Hello")
    envelope.buttons = MagicMock(return_value=[{"action": "URI", "title": "Open", "uri": "http://my.home/x"}])  # type: ignore[method-assign]
    trace = DebugTrace("Hello", None, None, None)

    assert await uut.deliver(envelope, trace)

    links = trace.delivery_artefacts[envelope.delivery.name]["links_not_https"]
    assert links == [{"title": "Open", "uri": "http://my.home/x"}]


async def test_deliver_message_with_title() -> None:
    ctx = _ctx()
    await ctx.test_initialize()
    uut = ctx.transport(TRANSPORT_TELEGRAM)
    mock_api = _mock_hass_api()
    uut.hass_api = mock_api

    e = _envelope(ctx, message="This is the body", title="Important Alert", priority="high")
    result = await uut.deliver(e)

    assert result is True
    service_data = mock_api.call_service.call_args.kwargs["service_data"]
    # Title is prepended to message, not a separate key
    assert "Important Alert" in service_data["message"]
    assert "This is the body" in service_data["message"]


async def test_deliver_critical_priority() -> None:
    ctx = _ctx()
    await ctx.test_initialize()
    uut = ctx.transport(TRANSPORT_TELEGRAM)
    mock_api = _mock_hass_api()
    uut.hass_api = mock_api

    result = await uut.deliver(_envelope(ctx, message="CRITICAL ALERT", priority=PRIORITY_CRITICAL))

    assert result is True
    service_data = mock_api.call_service.call_args.kwargs["service_data"]
    # critical priority maps to disable_notification=False → key absent
    assert service_data.get("disable_notification") is not True


async def test_deliver_minimum_priority() -> None:
    ctx = _ctx()
    await ctx.test_initialize()
    uut = ctx.transport(TRANSPORT_TELEGRAM)
    mock_api = _mock_hass_api()
    uut.hass_api = mock_api

    result = await uut.deliver(_envelope(ctx, message="Low priority message", priority=PRIORITY_MINIMUM))

    assert result is True


# ---------------------------------------------------------------------------
# Telegram-specific data keys
# ---------------------------------------------------------------------------


async def test_deliver_with_parse_mode_html() -> None:
    ctx = _ctx()
    await ctx.test_initialize()
    uut = ctx.transport(TRANSPORT_TELEGRAM)
    mock_api = _mock_hass_api()
    uut.hass_api = mock_api

    e = _envelope(ctx, message="<b>Bold text</b>", data={"telegram_parse_mode": "HTML"})
    result = await uut.deliver(e)

    assert result is True
    service_data = mock_api.call_service.call_args.kwargs["service_data"]
    assert service_data.get("parse_mode") == "html"  # normalised to lowercase
    assert "telegram_parse_mode" not in service_data


async def test_deliver_with_parse_mode_markdown() -> None:
    ctx = _ctx()
    await ctx.test_initialize()
    uut = ctx.transport(TRANSPORT_TELEGRAM)
    mock_api = _mock_hass_api()
    uut.hass_api = mock_api

    e = _envelope(ctx, message="**Bold text**", data={"telegram_parse_mode": "Markdown"})
    result = await uut.deliver(e)

    assert result is True
    service_data = mock_api.call_service.call_args.kwargs["service_data"]
    assert service_data.get("parse_mode") == "markdown"


async def test_deliver_with_disable_notification() -> None:
    ctx = _ctx()
    await ctx.test_initialize()
    uut = ctx.transport(TRANSPORT_TELEGRAM)
    mock_api = _mock_hass_api()
    uut.hass_api = mock_api

    e = _envelope(ctx, message="Silent message", data={"telegram_disable_notification": True})
    result = await uut.deliver(e)

    assert result is True
    service_data = mock_api.call_service.call_args.kwargs["service_data"]
    assert service_data.get("disable_notification") is True


async def test_deliver_with_protect_content() -> None:
    """protect_content is accepted but intentionally NOT forwarded to the HA service."""
    ctx = _ctx()
    await ctx.test_initialize()
    uut = ctx.transport(TRANSPORT_TELEGRAM)
    mock_api = _mock_hass_api()
    uut.hass_api = mock_api

    e = _envelope(ctx, message="Protected content", data={"telegram_protect_content": True})
    result = await uut.deliver(e)

    assert result is True
    service_data = mock_api.call_service.call_args.kwargs["service_data"]
    assert "protect_content" not in service_data
    assert "telegram_protect_content" not in service_data


async def test_deliver_with_chat_id_override() -> None:
    ctx = _ctx()
    await ctx.test_initialize()
    uut = ctx.transport(TRANSPORT_TELEGRAM)
    mock_api = _mock_hass_api()
    uut.hass_api = mock_api

    # telegram_chat_id in data overrides the default chat_id from _envelope
    e = _envelope(ctx, message="Override test", data={"telegram_chat_id": "987654321"})
    result = await uut.deliver(e)

    assert result is True
    service_data = mock_api.call_service.call_args.kwargs["service_data"]
    assert service_data["chat_id"] == [987654321]


async def test_deliver_with_reply_to_message_id() -> None:
    ctx = _ctx()
    await ctx.test_initialize()
    uut = ctx.transport(TRANSPORT_TELEGRAM)
    mock_api = _mock_hass_api()
    uut.hass_api = mock_api

    e = _envelope(ctx, message="Reply to previous message", data={"telegram_reply_to_message_id": 42})
    result = await uut.deliver(e)

    assert result is True
    service_data = mock_api.call_service.call_args.kwargs["service_data"]
    assert service_data.get("reply_to_message_id") == 42


# ---------------------------------------------------------------------------
# Image handling
# ---------------------------------------------------------------------------


async def test_deliver_with_attached_image() -> None:
    ctx = _ctx()
    await ctx.test_initialize()
    uut = ctx.transport(TRANSPORT_TELEGRAM)
    mock_api = _mock_hass_api()
    uut.hass_api = mock_api

    image_path = "/tmp/snapshot.jpg"
    e = _envelope(ctx, message="Here's the snapshot", title="Test Title", data={"telegram_attach_image": True})
    with __import__("unittest.mock", fromlist=["patch"]).patch.object(
        e, "grab_image", new_callable=AsyncMock, return_value=Path(image_path)
    ):
        result = await uut.deliver(e)

    assert result is True
    call_args = mock_api.call_service.call_args
    assert call_args.args[1] == "send_photo"
    service_data = call_args.kwargs["service_data"]
    assert service_data["file"] == image_path
    assert "Test Title" in service_data["caption"]
    assert "Here's the snapshot" in service_data["caption"]
    assert service_data["parse_mode"] == "plain_text"


async def test_deliver_with_image_as_document() -> None:
    ctx = _ctx()
    await ctx.test_initialize()
    uut = ctx.transport(TRANSPORT_TELEGRAM)
    mock_api = _mock_hass_api()
    uut.hass_api = mock_api

    image_path = "/tmp/snapshot.jpg"
    e = _envelope(
        ctx,
        message="Document format image",
        title="Test Title",
        data={"telegram_attach_image": True, "telegram_image_as_document": True},
    )
    with __import__("unittest.mock", fromlist=["patch"]).patch.object(
        e, "grab_image", new_callable=AsyncMock, return_value=Path(image_path)
    ):
        result = await uut.deliver(e)

    assert result is True
    call_args = mock_api.call_service.call_args
    assert call_args.args[1] == "send_document"
    service_data = call_args.kwargs["service_data"]
    assert service_data["file"] == image_path
    assert service_data["parse_mode"] == "plain_text"


async def test_deliver_image_not_found() -> None:
    """grab_image returning None falls back to text message delivery."""
    ctx = _ctx()
    await ctx.test_initialize()
    uut = ctx.transport(TRANSPORT_TELEGRAM)
    mock_api = _mock_hass_api()
    uut.hass_api = mock_api

    e = _envelope(ctx, message="Image unavailable", data={"telegram_attach_image": True})
    with __import__("unittest.mock", fromlist=["patch"]).patch.object(
        e, "grab_image", new_callable=AsyncMock, return_value=None
    ):
        result = await uut.deliver(e)

    assert result is True
    call_args = mock_api.call_service.call_args
    assert call_args.args[1] == "send_message"
    service_data = call_args.kwargs["service_data"]
    assert "file" not in service_data


# ---------------------------------------------------------------------------
# Action buttons (inline keyboard)
# ---------------------------------------------------------------------------


async def test_deliver_with_action_buttons() -> None:
    ctx = _ctx()
    await ctx.test_initialize()
    uut = ctx.transport(TRANSPORT_TELEGRAM)
    mock_api = _mock_hass_api()
    uut.hass_api = mock_api

    actions = [{"title": "Accept", "action": "accept"}, {"title": "Decline", "action": "decline"}]
    e = Envelope(
        Delivery("telegram_test", ctx.delivery_config("telegram_test"), uut),
        Notification(ctx, message="Please respond", action_data={ATTR_ACTIONS: actions}),
        data={"telegram_chat_id": "123456789"},
    )
    result = await uut.deliver(e)

    assert result is True
    service_data = mock_api.call_service.call_args.kwargs["service_data"]
    keyboard = service_data.get("inline_keyboard")
    assert keyboard is not None
    assert len(keyboard) > 0


async def test_deliver_single_action_button() -> None:
    ctx = _ctx()
    await ctx.test_initialize()
    uut = ctx.transport(TRANSPORT_TELEGRAM)
    mock_api = _mock_hass_api()
    uut.hass_api = mock_api

    actions = [{"title": "Open", "action": "open"}]
    e = Envelope(
        Delivery("telegram_test", ctx.delivery_config("telegram_test"), uut),
        Notification(ctx, message="Single button", action_data={ATTR_ACTIONS: actions}),
        data={"telegram_chat_id": "123456789"},
    )
    result = await uut.deliver(e)

    assert result is True
    service_data = mock_api.call_service.call_args.kwargs["service_data"]
    keyboard = service_data.get("inline_keyboard")
    assert keyboard is not None


# ---------------------------------------------------------------------------
# Error conditions
# ---------------------------------------------------------------------------


async def test_deliver_missing_chat_id() -> None:
    ctx = _ctx()
    await ctx.test_initialize()
    uut = ctx.transport(TRANSPORT_TELEGRAM)
    mock_api = _mock_hass_api()
    uut.hass_api = mock_api

    # No chat_id in data and no delivery target configured
    e = _envelope(ctx, message="No target", chat_id=None)
    result = await uut.deliver(e)

    assert result is False
    assert e.skip_reason == SuppressionReason.NO_TARGET
    assert uut.error_count == 0
    mock_api.call_service.assert_not_called()


async def test_deliver_service_call_exception() -> None:
    ctx = _ctx()
    await ctx.test_initialize()
    uut = ctx.transport(TRANSPORT_TELEGRAM)
    mock_api = _mock_hass_api()
    mock_api.call_service.side_effect = Exception("Connection timeout")
    uut.hass_api = mock_api

    e = _envelope(ctx, message="Will fail")
    result = await uut.deliver(e)

    assert result is False
    assert len(e.failed_calls) > 0


async def test_deliver_invalid_parse_mode() -> None:
    ctx = _ctx()
    await ctx.test_initialize()
    uut = ctx.transport(TRANSPORT_TELEGRAM)
    mock_api = _mock_hass_api()
    uut.hass_api = mock_api

    e = _envelope(ctx, message="Invalid mode", data={"telegram_parse_mode": "InvalidMode"})
    result = await uut.deliver(e)

    # Invalid parse_mode falls back to plain_text; delivery still succeeds
    assert result is True
    service_data = mock_api.call_service.call_args.kwargs["service_data"]
    assert service_data.get("parse_mode") == "plain_text"


async def test_deliver_empty_message() -> None:
    ctx = _ctx()
    await ctx.test_initialize()
    uut = ctx.transport(TRANSPORT_TELEGRAM)
    mock_api = _mock_hass_api()
    uut.hass_api = mock_api

    result = await uut.deliver(_envelope(ctx, message=""))

    assert isinstance(result, bool)


# ---------------------------------------------------------------------------
# Data isolation & security
# ---------------------------------------------------------------------------


async def test_deliver_telegram_keys_not_passed_to_service() -> None:
    ctx = _ctx()
    await ctx.test_initialize()
    uut = ctx.transport(TRANSPORT_TELEGRAM)
    mock_api = _mock_hass_api()
    uut.hass_api = mock_api

    e = _envelope(
        ctx,
        message="Security check",
        data={
            "telegram_parse_mode": "HTML",
            "telegram_disable_notification": True,
            "telegram_chat_id": "987654321",
            "generic_key": "generic_value",
        },
        chat_id=None,  # rely solely on telegram_chat_id in data
    )
    result = await uut.deliver(e)

    assert result is True
    service_data = mock_api.call_service.call_args.kwargs["service_data"]
    assert "telegram_parse_mode" not in service_data
    assert "telegram_disable_notification" not in service_data
    assert "telegram_chat_id" not in service_data
    # not a telegram_bot key, so dropped - the schema would reject the call
    assert "generic_key" not in service_data


async def test_deliver_only_telegram_bot_keys_passed_on() -> None:
    """A notification's data reaches every delivery, so keys meant for others, which the
    telegram_bot schema rejects, are left out"""
    ctx = _ctx()
    await ctx.test_initialize()
    uut = ctx.transport(TRANSPORT_TELEGRAM)
    mock_api = _mock_hass_api()
    uut.hass_api = mock_api

    e = _envelope(
        ctx,
        message="Generic data",
        data={"clickAction": "/lovelace", "message_thread_id": 7, "disable_web_page_preview": True},
    )
    result = await uut.deliver(e)

    assert result is True
    service_data = mock_api.call_service.call_args.kwargs["service_data"]
    assert "clickAction" not in service_data
    assert service_data["message_thread_id"] == 7
    assert service_data["disable_web_page_preview"] is True


# ---------------------------------------------------------------------------
# Priority mapping
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "priority",
    [PRIORITY_MINIMUM, PRIORITY_LOW, PRIORITY_MEDIUM, PRIORITY_HIGH, PRIORITY_CRITICAL],
)
async def test_priority_mapping_all_levels(priority: str) -> None:
    ctx = _ctx()
    await ctx.test_initialize()
    uut = ctx.transport(TRANSPORT_TELEGRAM)
    mock_api = _mock_hass_api()
    uut.hass_api = mock_api

    result = await uut.deliver(_envelope(ctx, message=f"Priority {priority}", priority=priority))

    assert result is True
    assert mock_api.call_service.call_args is not None


# ---------------------------------------------------------------------------
# Edge cases & message handling
# ---------------------------------------------------------------------------


async def test_deliver_very_long_message() -> None:
    ctx = _ctx()
    await ctx.test_initialize()
    uut = ctx.transport(TRANSPORT_TELEGRAM)
    mock_api = _mock_hass_api()
    uut.hass_api = mock_api

    result = await uut.deliver(_envelope(ctx, message="A" * 5000))

    assert isinstance(result, bool)


async def test_deliver_message_with_special_characters() -> None:
    ctx = _ctx()
    await ctx.test_initialize()
    uut = ctx.transport(TRANSPORT_TELEGRAM)
    mock_api = _mock_hass_api()
    uut.hass_api = mock_api

    result = await uut.deliver(_envelope(ctx, message="Test <b>bold</b> & 'quotes' \"double\" <tag>"))

    assert result is True


async def test_deliver_message_with_unicode() -> None:
    ctx = _ctx()
    await ctx.test_initialize()
    uut = ctx.transport(TRANSPORT_TELEGRAM)
    mock_api = _mock_hass_api()
    uut.hass_api = mock_api

    result = await uut.deliver(_envelope(ctx, message="Hello 世界 🌍 مرحبا мир"))

    assert result is True


async def test_deliver_message_with_newlines() -> None:
    ctx = _ctx()
    await ctx.test_initialize()
    uut = ctx.transport(TRANSPORT_TELEGRAM)
    mock_api = _mock_hass_api()
    uut.hass_api = mock_api

    result = await uut.deliver(_envelope(ctx, message="Line 1\nLine 2\nLine 3"))

    assert result is True
    service_data = mock_api.call_service.call_args.kwargs["service_data"]
    assert "Line 1" in service_data["message"]


async def test_deliver_none_priority() -> None:
    ctx = _ctx()
    await ctx.test_initialize()
    uut = ctx.transport(TRANSPORT_TELEGRAM)
    mock_api = _mock_hass_api()
    uut.hass_api = mock_api

    result = await uut.deliver(_envelope(ctx, message="Default priority", priority=None))

    assert result is True


async def test_deliver_none_data_dict() -> None:
    """None data dict is handled gracefully; delivery still succeeds with default chat_id."""
    ctx = _ctx()
    await ctx.test_initialize()
    uut = ctx.transport(TRANSPORT_TELEGRAM)
    mock_api = _mock_hass_api()
    uut.hass_api = mock_api

    # _envelope adds telegram_chat_id by default; pass data=None to confirm no crash
    e = _envelope(ctx, message="No data", data=None)
    result = await uut.deliver(e)

    assert result is True
    service_data = mock_api.call_service.call_args.kwargs["service_data"]
    assert "message" in service_data


async def test_deliver_empty_actions_list() -> None:
    ctx = _ctx()
    await ctx.test_initialize()
    uut = ctx.transport(TRANSPORT_TELEGRAM)
    mock_api = _mock_hass_api()
    uut.hass_api = mock_api

    result = await uut.deliver(_envelope(ctx, message="No actions"))

    assert result is True


# ---------------------------------------------------------------------------
# Service call verification
# ---------------------------------------------------------------------------


async def test_deliver_calls_telegram_bot_service() -> None:
    ctx = _ctx()
    await ctx.test_initialize()
    uut = ctx.transport(TRANSPORT_TELEGRAM)
    mock_api = _mock_hass_api()
    uut.hass_api = mock_api

    result = await uut.deliver(_envelope(ctx, message="Service call test"))

    assert result is True
    call_args = mock_api.call_service.call_args
    assert call_args.args[0] == "telegram_bot"
    assert call_args.args[1] == "send_message"


async def test_deliver_action_data_structure() -> None:
    ctx = _ctx()
    await ctx.test_initialize()
    uut = ctx.transport(TRANSPORT_TELEGRAM)
    mock_api = _mock_hass_api()
    uut.hass_api = mock_api

    result = await uut.deliver(_envelope(ctx, message="Structure test", title="Title"))

    assert result is True
    service_data = mock_api.call_service.call_args.kwargs["service_data"]
    assert "message" in service_data
    assert "chat_id" in service_data


# ---------------------------------------------------------------------------
# simplify() text normalization
# ---------------------------------------------------------------------------


def test_simplify_strips_urls() -> None:
    ctx = _ctx()
    uut = TelegramTransport(ctx)
    result = uut.simplify("Visit https://example.com for more info", strip_urls=True)

    assert result is not None
    assert "https://example.com" not in result


def test_simplify_preserves_urls_by_default() -> None:
    ctx = _ctx()
    uut = TelegramTransport(ctx)
    result = uut.simplify("Visit https://example.com for more info", strip_urls=False)

    if result:
        assert result.startswith("https://example.com") or "example.com" in result


def test_simplify_none_input() -> None:
    ctx = _ctx()
    uut = TelegramTransport(ctx)
    result = uut.simplify(None)

    assert result is None or result == ""


# ---------------------------------------------------------------------------
# Transport registration
# ---------------------------------------------------------------------------


def test_transport_name_constant() -> None:
    ctx = _ctx()
    uut = TelegramTransport(ctx)
    assert uut.name
    assert isinstance(uut.name, str)
    assert len(uut.name) > 0


def test_transport_has_deliver_method() -> None:
    ctx = _ctx()
    uut = TelegramTransport(ctx)
    assert hasattr(uut, "deliver")
    assert callable(uut.deliver)


# ---------------------------------------------------------------------------
# validate_action
# ---------------------------------------------------------------------------


def test_validate_action_none() -> None:
    ctx = _ctx()
    uut = TelegramTransport(ctx)
    assert uut.validate_action(None) is False


def test_validate_action_empty_string() -> None:
    ctx = _ctx()
    uut = TelegramTransport(ctx)
    assert uut.validate_action("") is False


def test_validate_action_unsupported() -> None:
    ctx = _ctx()
    uut = TelegramTransport(ctx)
    assert uut.validate_action("telegram_bot.delete_message") is False


# ---------------------------------------------------------------------------
# _normalise_inline_keyboard / _build_inline_keyboard helpers
# ---------------------------------------------------------------------------


def test_normalise_inline_keyboard_not_a_list() -> None:
    assert _normalise_inline_keyboard("not-a-list") == []  # type: ignore[arg-type]


def test_normalise_inline_keyboard_ha_native_shape() -> None:
    keyboard = [[["OK", "/ok"], ["Cancel", "/cancel"]]]
    assert _normalise_inline_keyboard(keyboard) == [[["OK", "/ok"], ["Cancel", "/cancel"]]]


def test_normalise_inline_keyboard_telegram_api_dict_shape() -> None:
    keyboard = [[{"text": "OK", "callback_data": "/ok"}]]
    assert _normalise_inline_keyboard(keyboard) == [[["OK", "/ok"]]]


def test_normalise_inline_keyboard_skips_malformed_rows_and_buttons() -> None:
    keyboard = [
        "not-a-row",
        [{"text": "Missing callback"}, {"text": "OK", "callback_data": "/ok"}],
    ]
    assert _normalise_inline_keyboard(keyboard) == [[["OK", "/ok"]]]


async def test_deliver_with_custom_inline_keyboard() -> None:
    ctx = _ctx()
    await ctx.test_initialize()
    uut = ctx.transport(TRANSPORT_TELEGRAM)
    mock_api = _mock_hass_api()
    uut.hass_api = mock_api

    keyboard = [[{"text": "Yes", "callback_data": "yes"}]]
    e = _envelope(ctx, message="Custom keyboard", data={"telegram_inline_keyboard": keyboard})
    result = await uut.deliver(e)

    assert result is True
    service_data = mock_api.call_service.call_args.kwargs["service_data"]
    assert service_data["inline_keyboard"] == [[["Yes", "yes"]]]


def test_build_inline_keyboard_no_actions() -> None:
    assert _build_inline_keyboard(None) == []  # type: ignore[arg-type]
    assert _build_inline_keyboard("not-a-list") == []  # type: ignore[arg-type]


def test_build_inline_keyboard_truncates_to_five_actions() -> None:
    actions = [{"title": f"Action {i}", "action": f"a{i}"} for i in range(7)]
    result = _build_inline_keyboard(actions)
    assert len(result[0]) == 5


def test_build_inline_keyboard_skips_non_dict_action() -> None:
    actions = ["not-a-dict", {"title": "OK", "action": "ok"}]
    result = _build_inline_keyboard(actions)
    assert result == [[["OK", "ok"]]]


def test_build_inline_keyboard_skips_action_missing_title_or_action() -> None:
    actions = [{"title": "No action key"}, {"action": "no_title"}, {"title": "OK", "action": "ok"}]
    result = _build_inline_keyboard(actions)
    assert result == [[["OK", "ok"]]]


def test_build_inline_keyboard_uri_action_is_a_link() -> None:
    """The Companion App's `URI` action, which telegram_bot makes a link of given an https URL as its callback"""
    long_url = "https://my.home/api/frigate/notifications/1792602227.86265-dyoaxn/snapshot.jpg"
    actions = [
        {"action": "URI", "title": "Snapshot", "uri": long_url},
        {"action": "URI", "title": "Cameras", "uri": "/lovelace/cameras"},
    ]
    assert _build_inline_keyboard(actions, lambda path: f"https://my.home{path}") == [
        [["Snapshot", long_url], ["Cameras", "https://my.home/lovelace/cameras"]]
    ]


@pytest.mark.parametrize("uri", ["http://192.168.1.2:8123/x", "app://com.example", "/lovelace/cameras", None])
def test_build_inline_keyboard_leaves_out_links_telegram_cannot_open(uri: str | None) -> None:
    """Without taking one of the 5 places"""
    actions = [{"action": "URI", "title": "Open", "uri": uri}, *({"action": f"a{i}", "title": "A"} for i in range(5))]
    left_out: list[dict[str, str]] = []
    result = _build_inline_keyboard(actions, lambda path: f"http://my.home{path}", left_out)
    assert [link["title"] for link in left_out] == ["Open"]
    assert [callback for _, callback in result[0]] == ["a0", "a1", "a2", "a3", "a4"]


def test_build_inline_keyboard_truncates_long_callback_data() -> None:
    long_callback = "x" * 100
    actions = [{"title": "OK", "action": long_callback}]
    result = _build_inline_keyboard(actions)
    callback = result[0][0][1]
    assert len(callback.encode("utf-8")) <= 64


# ---------------------------------------------------------------------------
# Target resolution from envelope.delivery.target
# ---------------------------------------------------------------------------


async def test_deliver_target_from_delivery_target_phone_category() -> None:
    ctx = _ctx()
    await ctx.test_initialize()
    uut = ctx.transport(TRANSPORT_TELEGRAM)
    mock_api = _mock_hass_api()
    uut.hass_api = mock_api

    delivery = Delivery("telegram_test", {CONF_TARGET: {ATTR_PHONE: ["123456789"]}}, uut)
    e = Envelope(delivery, Notification(ctx, message="Target from delivery"), data=None)
    result = await uut.deliver(e)

    assert result is True
    service_data = mock_api.call_service.call_args.kwargs["service_data"]
    assert service_data["chat_id"] == [123456789]


async def test_deliver_target_from_delivery_target_other_category_ignored() -> None:
    """Only a chat id, or the old `phone` convention, is taken from the delivery's own target"""
    ctx = _ctx()
    await ctx.test_initialize()
    uut = ctx.transport(TRANSPORT_TELEGRAM)
    mock_api = _mock_hass_api()
    uut.hass_api = mock_api

    delivery = Delivery("telegram_test", {CONF_TARGET: {"email": ["me@home.net"]}}, uut)
    e = Envelope(delivery, Notification(ctx, message="Fallback target"), data=None)
    result = await uut.deliver(e)

    assert result is False
    mock_api.call_service.assert_not_called()


async def test_deliver_every_chat_id_sent_to() -> None:
    ctx = _ctx()
    await ctx.test_initialize()
    uut = ctx.transport(TRANSPORT_TELEGRAM)
    mock_api = _mock_hass_api()
    uut.hass_api = mock_api

    e = _envelope(ctx, message="Two chats", data={"telegram_chat_id": ["111", "-222", "not-a-number"]})
    assert await uut.deliver(e) is True

    service_data = mock_api.call_service.call_args.kwargs["service_data"]
    assert service_data["chat_id"] == [111, -222]
    assert "target" not in service_data


async def test_deliver_to_telegram_notify_entity() -> None:
    ctx = _ctx()
    await ctx.test_initialize()
    uut = ctx.transport(TRANSPORT_TELEGRAM)
    mock_api = _mock_hass_api()
    uut.hass_api = mock_api

    e = Envelope(
        Delivery("telegram_test", ctx.delivery_config("telegram_test"), uut),
        Notification(ctx, message="To the family chat"),
        target=Target(["notify.family_chat"]),
    )
    assert await uut.deliver(e) is True

    service_data = mock_api.call_service.call_args.kwargs["service_data"]
    assert service_data["entity_id"] == ["notify.family_chat"]
    assert "chat_id" not in service_data


def test_selects_only_telegram_notify_entities() -> None:
    ctx = _ctx()
    uut = TelegramTransport(ctx)
    ctx.hass_api.platform_for_entity = lambda entity_id: {"notify.family_chat": "telegram_bot"}.get(entity_id)  # type: ignore
    delivery = Delivery("telegram_test", {}, uut)

    assert delivery.select_targets(Target(["notify.family_chat", "notify.kitchen_echo"])).entity_ids == [
        "notify.family_chat"
    ]


async def test_deliver_non_numeric_chat_id() -> None:
    ctx = _ctx()
    await ctx.test_initialize()
    uut = ctx.transport(TRANSPORT_TELEGRAM)
    mock_api = _mock_hass_api()
    uut.hass_api = mock_api

    e = _envelope(ctx, message="Bad chat id", chat_id="not-a-number")
    result = await uut.deliver(e)

    assert result is False
    assert e.skip_reason == SuppressionReason.NO_TARGET
    mock_api.call_service.assert_not_called()


# ---------------------------------------------------------------------------
# Title + parse_mode combinations
# ---------------------------------------------------------------------------


async def test_deliver_html_parse_mode_with_title_escapes_title() -> None:
    ctx = _ctx()
    await ctx.test_initialize()
    uut = ctx.transport(TRANSPORT_TELEGRAM)
    mock_api = _mock_hass_api()
    uut.hass_api = mock_api

    e = _envelope(ctx, message="body", title="<Alert>", data={"telegram_parse_mode": "HTML"})
    result = await uut.deliver(e)

    assert result is True
    service_data = mock_api.call_service.call_args.kwargs["service_data"]
    assert "<b>&lt;Alert&gt;</b>" in service_data["message"]


async def test_deliver_markdown_parse_mode_with_title() -> None:
    ctx = _ctx()
    await ctx.test_initialize()
    uut = ctx.transport(TRANSPORT_TELEGRAM)
    mock_api = _mock_hass_api()
    uut.hass_api = mock_api

    e = _envelope(ctx, message="body", title="Alert", data={"telegram_parse_mode": "Markdown"})
    result = await uut.deliver(e)

    assert result is True
    service_data = mock_api.call_service.call_args.kwargs["service_data"]
    assert "*Alert*" in service_data["message"]


async def test_deliver_markdownv2_title_escaped() -> None:
    ctx = _ctx()
    await ctx.test_initialize()
    uut = ctx.transport(TRANSPORT_TELEGRAM)
    mock_api = _mock_hass_api()
    uut.hass_api = mock_api

    e = _envelope(ctx, message="body", title="Alert! 3.5 degrees", data={"telegram_parse_mode": "MarkdownV2"})
    assert await uut.deliver(e) is True

    service_data = mock_api.call_service.call_args.kwargs["service_data"]
    assert service_data["message"].startswith("*Alert\\! 3\\.5 degrees*")


async def test_deliver_truncated_formatted_message_sent_as_plain_text() -> None:
    """A cut can leave a tag open, which Telegram rejects"""
    ctx = _ctx()
    await ctx.test_initialize()
    uut = ctx.transport(TRANSPORT_TELEGRAM)
    mock_api = _mock_hass_api()
    uut.hass_api = mock_api

    e = _envelope(ctx, message="<b>" + "x" * 5000 + "</b>", data={"telegram_parse_mode": "HTML"})
    assert await uut.deliver(e) is True

    service_data = mock_api.call_service.call_args.kwargs["service_data"]
    assert len(service_data["message"]) == 4096
    assert service_data["parse_mode"] == "plain_text"


# ---------------------------------------------------------------------------
# Image grab failure
# ---------------------------------------------------------------------------


async def test_deliver_grab_image_raises_falls_back_to_text() -> None:
    ctx = _ctx()
    await ctx.test_initialize()
    uut = ctx.transport(TRANSPORT_TELEGRAM)
    mock_api = _mock_hass_api()
    uut.hass_api = mock_api

    e = _envelope(ctx, message="Image grab fails", data={"telegram_attach_image": True})
    with patch.object(e, "grab_image", new_callable=AsyncMock, side_effect=RuntimeError("boom")):
        result = await uut.deliver(e)

    assert result is True
    call_args = mock_api.call_service.call_args
    assert call_args.args[1] == "send_message"
    service_data = call_args.kwargs["service_data"]
    assert "file" not in service_data


SCHEMA_CASES: dict[str, SchemaCase] = {
    "message": SchemaCase(
        TelegramTransport,
        {"telegram_chat_id": ["123456789"]},
        {"telegram_bot.send_message"},
        maximal_data={
            "telegram_parse_mode": "html",
            "telegram_disable_notification": True,
            "telegram_reply_to_message_id": 42,
            "telegram_inline_keyboard": [[{"text": "Open", "callback_data": "/open"}]],
        },
        # the maximal notification has a camera, so its image is sent as a photo
        maximal_expected={"telegram_bot.send_photo"},
    ),
    "photo": SchemaCase(
        TelegramTransport,
        {"telegram_chat_id": ["123456789"]},
        {"telegram_bot.send_photo"},
        data={"telegram_attach_image": True},
        maximal_data={"telegram_parse_mode": "html", "telegram_disable_notification": True},
        image=True,
    ),
    "document": SchemaCase(
        TelegramTransport,
        {"telegram_chat_id": ["123456789"]},
        {"telegram_bot.send_document"},
        data={"telegram_attach_image": True, "telegram_image_as_document": True},
        maximal_data={"telegram_parse_mode": "html", "telegram_disable_notification": True},
        image=True,
    ),
}


@sizes
@pytest.mark.parametrize("case", SCHEMA_CASES.values(), ids=SCHEMA_CASES.keys())
async def test_schema_usage(hass: HomeAssistant, case: SchemaCase, maximal: bool) -> None:
    await assert_schema_usage(hass, case, maximal)
