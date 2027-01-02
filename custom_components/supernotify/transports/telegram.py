"""Telegram transport for SuperNotify.

Sends push notifications via Telegram using Home Assistant's telegram_bot integration.
Supports text messages, photos (with optional captions), and inline action buttons.
Uses telegram_bot service for granular control over formatting, media types, and protection.

Targets are chat ids, as `telegram_chat_id` targets, or the `notify` entity the integration
creates for each chat, which also identifies the bot when there's more than one.

Supported data keys (all optional):
    telegram_parse_mode         str         "HTML" | "Markdown" | "MarkdownV2" (default: plain text)
    telegram_disable_notification bool      Override silent mode (overrides priority mapping)
    telegram_protect_content    bool       Accepted, but has no effect (see below)
    telegram_chat_id            str|int|list Override target chat ids (default: None)
    telegram_reply_to_message_id int       Reply to message ID (default: None)
    telegram_inline_keyboard    list       Custom action buttons in [[{text, callback_data}]] format
    telegram_attach_image       bool       Attach camera snapshot (default: True)
    telegram_image_as_document  bool       Send image as document without compression (default: False)

Notes on the HA telegram_bot service schema:
- Chat ids are sent as `chat_id`, not `target`, which HA has deprecated, raising a repair
  issue for every call using it.
- The schema rejects unknown keys, and a notification's `data` reaches every delivery, so
  only the keys in PASSTHROUGH_KEYS are passed on from it.
- `parse_mode` accepts only lowercase values: 'html', 'markdown',
  'markdownv2', 'plain_text'. We normalise the user-provided value to
  lowercase before forwarding.
- `protect_content` is a Telegram Bot API parameter but the HA
  `telegram_bot` integration only accepts it for `send_media_group`, not the
  services used here. We accept the data key for forward-compatibility but
  do NOT forward it to the service.
- `inline_keyboard` for HA is a list of rows where each row is a list of
  `[label, callback_or_url]` 2-element lists (NOT dicts with
  `text`/`callback_data` keys). Example: `[[["OK","/ok"],["Cancel","/cancel"]]]`.
"""

from __future__ import annotations

import html
import logging
from typing import TYPE_CHECKING, Any, ClassVar, cast

from custom_components.supernotify.common import boolify
from custom_components.supernotify.const import (
    ACTION_LEVEL_NOTIFICATION,
    ATTR_PHONE,
    ATTR_TELEGRAM_CHAT_ID,
    CONF_LEVEL,
    CONF_URI,
    TRANSPORT_TELEGRAM,
)
from custom_components.supernotify.model import DebugTrace, SuppressionReason, TransportConfig, TransportFeature
from custom_components.supernotify.options import MEDIA_OPTIONS, DeliveryOption
from custom_components.supernotify.target import TargetEntityCategory
from custom_components.supernotify.transport import Transport

if TYPE_CHECKING:
    from collections.abc import Callable

    from custom_components.supernotify.envelope import Envelope
    from custom_components.supernotify.hass_api import HomeAssistantAPI
from homeassistant.helpers.typing import ConfigType

_LOGGER = logging.getLogger(__name__)

HA_TELEGRAM_BOT_DOMAIN = "telegram_bot"

_PRIORITY_MAP = {
    "critical": False,  # notify (sound + vibration)
    "high": False,  # notify (sound)
    "medium": False,  # notify (sound)
    "low": True,  # silent
    "minimum": True,  # silent
}

# Telegram Bot API limits
_MAX_MESSAGE_LENGTH = 4096
_MAX_CAPTION_LENGTH = 1024
MAX_BUTTONS = 5

# the Companion App's action for a button that opens its `uri`
ACTION_URI = "URI"

# telegram_bot service keys a notification's own `data` may set, beyond those the transport sets itself
PASSTHROUGH_KEYS = (
    "config_entry_id",
    "disable_web_page_preview",
    "keyboard",
    "message_tag",
    "message_thread_id",
    "one_time_keyboard",
    "resize_keyboard",
)
# characters with a meaning in each markdown flavour, escaped in a title
_MARKDOWN_SPECIAL = {"markdown": "_*`[", "markdownv2": "_*[]()~`>#+-=|{}.!\\"}


def _escape_html(text: str) -> str:
    """Escape HTML special characters for Telegram HTML parse mode."""
    return html.escape(text) if text else ""


def _escape_markdown(text: str, parse_mode: str) -> str:
    """Escape markdown special characters, which Telegram otherwise fails to parse"""
    special = _MARKDOWN_SPECIAL[parse_mode]
    return "".join(f"\\{c}" if c in special else c for c in text)


def _fit(text: str, limit: int, parse_mode: str) -> tuple[str, str]:
    """Cut text to Telegram's limit, as plain text if it was formatted, since a cut can leave
    a tag or markup open, which Telegram rejects"""
    if len(text) <= limit:
        return text, parse_mode
    _LOGGER.debug("SUPERNOTIFY telegram: message truncated to %d chars", limit)
    return text[:limit], "plain_text"


def _normalise_inline_keyboard(keyboard: Any) -> list[Any]:  # ruff: ignore[any-type]
    """Normalise a user-supplied inline keyboard to the HA telegram_bot shape.

    Accepts:
    - HA-native: list of rows where each row is a list of `[label, callback]`
      2-element lists. Returned unchanged.
    - Telegram Bot API native: list of rows where each row is a list of
      `{"text": label, "callback_data": callback}` dicts. Converted to the
      HA shape.
    - Mixed rows are tolerated (each button is normalised independently).

    Returns the keyboard in the HA shape, or `[]` if the input is malformed.
    """
    if not isinstance(keyboard, list):
        return []
    out: list[Any] = []
    for row in keyboard:
        if not isinstance(row, list):
            continue
        out_row: list[Any] = []
        for btn in row:
            if isinstance(btn, list) and len(btn) >= 2:
                # Already in HA shape: [label, callback_or_url]
                out_row.append([str(btn[0]), str(btn[1])])
            elif isinstance(btn, dict):
                label = btn.get("text") or btn.get("title") or btn.get("label")
                callback = btn.get("callback_data") or btn.get("action") or btn.get("url")
                if label and callback:
                    out_row.append([str(label), str(callback)])
        if out_row:
            out.append(out_row)
    return out


def _build_inline_keyboard(
    actions: list[Any],
    absolute: Callable[[str | None], str | None] | None = None,
    left_out: list[dict[str, str]] | None = None,
) -> list[Any]:
    """Convert SuperNotify actions to HA telegram_bot inline keyboard format.

    SuperNotify actions are dicts with keys "title" (button label)
    and "action" (callback identifier). The HA telegram_bot service expects
    a list of rows where each row is a list of [label, callback_or_url]
    2-element lists (NOT dicts with text/callback_data keys).
    Example shape: [[["OK", "/ack_ok"], ["Open HA", "/open"]]]

    The Companion App's `URI` action becomes a link button, a path made into a full URL by `absolute`.
    telegram_bot only makes links of `https` URLs, so a button for any other is left out, and added to `left_out`.

    Limits to max 5 buttons (single row) and 64-byte callback_data.
    """
    if not actions or not isinstance(actions, list):
        return []

    row: list[list[str]] = []
    for action in actions:
        if not isinstance(action, dict):
            _LOGGER.warning("SUPERNOTIFY telegram: action not a dict, skipped")
            continue

        if action.get(CONF_LEVEL) == ACTION_LEVEL_NOTIFICATION:
            # opens on tapping the notification, which Telegram has no way to do, and not a button
            continue

        # SuperNotify action keys: "title" for label, "action" for callback id.
        # Also tolerate Telegram-native "text"/"callback_data" for users who
        # craft the action list manually.
        label = action.get("title") or action.get("text") or action.get("label")
        callback = action.get("action") or action.get("callback_data") or action.get("id")

        if not label or not callback:
            _LOGGER.warning("SUPERNOTIFY telegram: action missing 'title' or 'action' key, skipped")
            continue

        if callback == ACTION_URI:
            uri = str(action.get(CONF_URI) or "")
            if uri.startswith("/") and absolute:
                uri = absolute(uri) or ""
            if not uri.startswith("https://"):
                _LOGGER.debug("SUPERNOTIFY telegram: %s left out, only https links can be buttons: %s", label, uri)
                if left_out is not None:
                    left_out.append({"title": str(label), "uri": uri})
                continue

        if len(row) >= MAX_BUTTONS:
            _LOGGER.warning("SUPERNOTIFY telegram: more than %s actions, leaving out the rest", MAX_BUTTONS)
            break

        if callback == ACTION_URI:
            # a link, not limited as callback_data is
            row.append([str(label), uri])
            continue

        # Truncate callback_data to 64 bytes UTF-8 per Telegram API
        callback_str = str(callback)
        encoded = callback_str.encode("utf-8")
        if len(encoded) > 64:
            callback_str = encoded[:64].decode("utf-8", errors="ignore")
            _LOGGER.warning("SUPERNOTIFY telegram: callback_data truncated to 64 bytes: %s", callback_str)

        # HA format: [label, callback_or_url] 2-element list
        row.append([str(label), callback_str])

    return [row] if row else []


class TelegramTransport(Transport):
    """Notify via Telegram using Home Assistant telegram_bot integration."""

    name = TRANSPORT_TELEGRAM
    integration_domain = HA_TELEGRAM_BOT_DOMAIN
    declared_options: ClassVar[list[DeliveryOption]] = [*MEDIA_OPTIONS]

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)

    @property
    def supported_features(self) -> TransportFeature:
        return (
            TransportFeature.MESSAGE
            | TransportFeature.TITLE
            | TransportFeature.IMAGES
            | TransportFeature.ACTIONS
            | TransportFeature.SNAPSHOT_IMAGE
        )

    @property
    def default_config(self) -> TransportConfig:
        config = super().default_config
        config.delivery_defaults.action = "telegram_bot.send_message"
        return config

    @property
    def unique_target_categories(self) -> list[str | TargetEntityCategory]:
        # a numeric chat ID has no shape distinct enough for automatic matching (see
        # deliver()'s own numeric-ness check below), so it's only ever reachable here via
        # explicit qualification - telegram_chat_id is nonetheless a dedicated category name
        # no other transport uses, so a value explicitly qualified with it is unambiguous.
        # The notify entity for each chat is the integration's own, claimed ahead of the
        # generic notify_entity transport, like html5's
        return [ATTR_TELEGRAM_CHAT_ID, TargetEntityCategory(domain="notify", platform=HA_TELEGRAM_BOT_DOMAIN)]

    def is_viable(self, hass_api: HomeAssistantAPI) -> bool:
        return hass_api.find_config_entry_data(HA_TELEGRAM_BOT_DOMAIN) is not None

    def build_standard_deliveries(self, hass_api: HomeAssistantAPI) -> dict[str, ConfigType]:
        return {self.name: {}}

    def validate_action(self, action: str | None) -> bool:
        """Validate that action is one of the supported telegram_bot services."""
        if not action:
            return False
        return action in (
            "telegram_bot.send_message",
            "telegram_bot.send_photo",
            "telegram_bot.send_document",
        )

    async def deliver(self, envelope: Envelope, debug_trace: DebugTrace | None = None) -> bool:
        _LOGGER.debug("SUPERNOTIFY telegram %s", envelope.message)

        raw_data: dict[str, Any] = dict(envelope.data) if envelope.data else {}

        # Pop Telegram-specific data keys
        parse_mode: str | None = raw_data.pop("telegram_parse_mode", None)
        disable_notification_override = raw_data.pop("telegram_disable_notification", None)
        # `telegram_protect_content` is accepted but currently NOT forwarded
        # because the HA telegram_bot service schema rejects it. Pop to keep
        # it out of the residual raw_data merge below.
        raw_data.pop("telegram_protect_content", None)
        chat_id_override = raw_data.pop("telegram_chat_id", None)
        reply_to_message_id = raw_data.pop("telegram_reply_to_message_id", None)
        custom_keyboard = raw_data.pop("telegram_inline_keyboard", None)
        attach_image = boolify(raw_data.pop("telegram_attach_image", True), default=True)
        image_as_document = boolify(raw_data.pop("telegram_image_as_document", False), default=False)

        # Chat ids from the data override, else the envelope's own `telegram_chat_id` targets, else
        # the delivery's own configured target, where `phone` was once used for a chat id
        raw_chat_ids: list[Any] = []
        if chat_id_override:
            raw_chat_ids = chat_id_override if isinstance(chat_id_override, list) else [chat_id_override]
        elif envelope.target and envelope.target.targets.get(ATTR_TELEGRAM_CHAT_ID):
            raw_chat_ids = envelope.target.targets[ATTR_TELEGRAM_CHAT_ID]
        elif envelope.delivery and envelope.delivery.target:
            delivery_targets = envelope.delivery.target.targets
            raw_chat_ids = delivery_targets.get(ATTR_TELEGRAM_CHAT_ID) or delivery_targets.get(ATTR_PHONE) or []

        # telegram_bot expects integers. Group chat IDs are negative; channel usernames
        # (@channel) would be strings but are not accepted by the telegram_bot schema
        chat_ids: list[int] = []
        for raw_chat_id in raw_chat_ids:
            try:
                chat_ids.append(int(cast("str | int", raw_chat_id)))
            except TypeError, ValueError:
                _LOGGER.warning("SUPERNOTIFY telegram: chat_id %r is not numeric (expected int), skipped", raw_chat_id)
        entity_ids: list[str] = envelope.target.domain_entity_ids("notify") if envelope.target else []

        if not chat_ids and not entity_ids:
            _LOGGER.warning("SUPERNOTIFY telegram: no chat_id or telegram notify entity to send to")
            envelope.skipped = 1
            envelope.skip_reason = SuppressionReason.NO_TARGET
            return False

        # Validate and normalise parse_mode. The HA telegram_bot service
        # schema accepts only lowercase values: html / markdown / markdownv2
        # / plain_text. We accept the camel-cased aliases the user may type
        # (HTML, Markdown, MarkdownV2) and normalise.
        # If the user does NOT specify a parse_mode, we default to plain_text
        # rather than relying on the telegram_bot service default (markdown),
        # because plain text bodies often contain `_` or `*` characters
        # (e.g. "protect_content") that markdown would interpret as opening
        # italic/bold and trigger "Can't parse entities" errors at Telegram.
        if parse_mode:
            normalised = str(parse_mode).lower()
            if normalised not in ("html", "markdown", "markdownv2", "plain_text"):
                _LOGGER.warning("SUPERNOTIFY telegram: invalid parse_mode '%s', ignoring", parse_mode)
                parse_mode = "plain_text"
            else:
                parse_mode = normalised
        else:
            parse_mode = "plain_text"

        # Map priority to disable_notification boolean
        if disable_notification_override is not None:
            disable_notification = boolify(disable_notification_override, default=False)
        else:
            disable_notification = _PRIORITY_MAP.get(envelope.priority or "medium", False)

        # Build message text with title if present
        message_text = envelope.message or ""
        if envelope.title:
            if parse_mode == "html":
                # The body may already contain HTML the user wrote intentionally
                # (e.g. <b>...</b>). Only escape the title (which is typically
                # plain text) and prepend it bolded.
                message_text = f"<b>{_escape_html(envelope.title)}</b>\n\n{message_text}"
            elif parse_mode in ("markdown", "markdownv2"):
                message_text = f"*{_escape_markdown(envelope.title, parse_mode)}*\n\n{message_text}"
            else:
                message_text = f"{envelope.title}\n\n{message_text}"

        # Convert actions to inline keyboard. The HA telegram_bot service
        # expects rows of [label, callback_or_url] 2-element lists. If the
        # user passes a Telegram Bot API native dict shape
        # ([[{text, callback_data}, ...], ...]), normalise it on the fly.
        inline_keyboard = None
        if custom_keyboard:
            inline_keyboard = _normalise_inline_keyboard(custom_keyboard)
        else:
            left_out: list[dict[str, str]] = []
            inline_keyboard = _build_inline_keyboard(envelope.buttons(), self.hass_api.abs_url, left_out)
            if left_out and debug_trace:
                debug_trace.record_delivery_artefact(envelope.delivery.name, "links_not_https", left_out)

        # Recipients: chat ids, and notify entities, which also tell HA which bot to use.
        # send_message/send_photo/send_document all accept the same keys.
        action_data: dict[str, Any] = {}
        if chat_ids:
            action_data["chat_id"] = chat_ids
        if entity_ids:
            action_data["entity_id"] = entity_ids

        # Determine if we have an image to attach
        image_path = None
        if attach_image:
            image_path = await self.safe_grab_image(envelope)
            _LOGGER.debug("SUPERNOTIFY telegram: image grabbed at %s", image_path)

        # Select service and build service-specific payload
        service_action = "telegram_bot.send_message"

        if image_path and image_as_document:
            # Send image as document (no compression). The telegram_bot HA
            # service schema uses `file` for both send_photo and send_document
            # (local path or http(s) URL).
            service_action = "telegram_bot.send_document"
            action_data["file"] = str(image_path)
            if message_text:
                action_data["caption"], action_data["parse_mode"] = _fit(message_text, _MAX_CAPTION_LENGTH, parse_mode)
        elif image_path:
            # Send image as photo with caption (`file` is the schema field
            # name; the telegram_bot service infers content-type).
            service_action = "telegram_bot.send_photo"
            action_data["file"] = str(image_path)
            if message_text:
                action_data["caption"], action_data["parse_mode"] = _fit(message_text, _MAX_CAPTION_LENGTH, parse_mode)
        else:
            # Send text message
            action_data["message"], action_data["parse_mode"] = _fit(message_text, _MAX_MESSAGE_LENGTH, parse_mode)

        # Add optional parameters
        if disable_notification:
            action_data["disable_notification"] = True

        # protect_content is intentionally NOT forwarded - the HA telegram_bot
        # service schema only accepts it for send_media_group. Kept as a
        # documented data key for forward-compatibility once HA exposes it.

        if reply_to_message_id:
            action_data["reply_to_message_id"] = reply_to_message_id

        if inline_keyboard:
            action_data["inline_keyboard"] = inline_keyboard

        # Only what the telegram_bot schema accepts, since it rejects any other key, and a
        # notification's own `data` is shared with every delivery
        dropped: list[str] = sorted(k for k in raw_data if k not in PASSTHROUGH_KEYS)
        if dropped:
            _LOGGER.debug("SUPERNOTIFY telegram: dropping data keys telegram_bot doesn't accept: %s", dropped)
        action_data.update({k: v for k, v in raw_data.items() if k in PASSTHROUGH_KEYS})

        # Use the base-class call_action() to invoke the dynamically chosen
        # telegram_bot service (send_message / send_photo / send_document).
        # call_action() handles call-record tracking, error capture, and the
        # envelope.delivered/calls bookkeeping that SuperNotify uses to
        # decide success vs. fallback. `implied_target=True` tells SuperNotify
        # the target is implied by the in-payload chat_id/entity_id (so the
        # `TargetRequired.ALWAYS` check does not skip the delivery).
        return await self.call_action(
            envelope,
            qualified_action=service_action,
            action_data=action_data,
            implied_target=True,
        )
