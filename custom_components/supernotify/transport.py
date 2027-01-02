from __future__ import annotations

import datetime as dt
import logging
import re
import time
import unicodedata
from abc import abstractmethod
from traceback import format_exception
from typing import TYPE_CHECKING, Any, ClassVar

from homeassistant.const import (
    ATTR_ENTITY_ID,
    ATTR_FRIENDLY_NAME,
    ATTR_NAME,
)
from homeassistant.core import callback
from homeassistant.exceptions import IntegrationError, ServiceNotFound
from homeassistant.util import dt as dt_util

from custom_components.supernotify.model import (
    DebugTrace,
    TargetRequired,
    TransportConfig,
    TransportFeature,
)
from custom_components.supernotify.schema import SelectionRank
from custom_components.supernotify.target import Target, TargetEntityCategory

from . import DOMAIN
from .common import CallRecord
from .const import (
    ATTR_ACTION,
    ATTR_ENABLED,
    ATTR_MEDIA_CROP,
    ATTR_MEDIA_SNAPSHOT_URL,
    ATTR_TARGET,
    CONF_DELIVERY_DEFAULTS,
    INCLUSION_DEFAULT,
    INCLUSION_EXPLICIT,
)
from .model import DeliveryConfig, SuppressionReason
from .options import DeliveryOption


def default_target_required(
    unique: list[str | TargetEntityCategory],
    fallback: list[str | TargetEntityCategory],
    other: list[str | TargetEntityCategory],
) -> TargetRequired:
    """A transport that declares no target categories at all never has anything to resolve
    a target from, so it can't need one; a transport that declares any does, by default."""
    return TargetRequired.NEVER if not (unique or fallback or other) else TargetRequired.ALWAYS


def default_selection_rank(
    unique: list[str | TargetEntityCategory], fallback: list[str | TargetEntityCategory]
) -> SelectionRank:
    """A transport that can definitively claim a unique target category should be tried before
    a fallback one; which is presumed to be either more broadly defined in terms of platforms
    supported, or not as capable as the unique handler. Designed for Notify Entity."""
    if unique:
        return SelectionRank.FIRST
    if fallback:
        return SelectionRank.LAST
    return SelectionRank.ANY


def default_inclusion(
    unique: list[str | TargetEntityCategory], fallback: list[str | TargetEntityCategory]
) -> list[str]:
    """A transport that can never definitively claim anything (no unique/fallback category)
    has no way to prove a given notification is relevant to it, so it requires explicit
    enablement by config / scenario / action to be considered for delivery"""
    return [INCLUSION_DEFAULT] if (unique or fallback) else [INCLUSION_EXPLICIT]


if TYPE_CHECKING:
    from anyio import Path
    from homeassistant.core import Context as HomeAssistantContext
    from homeassistant.core import Event
    from homeassistant.helpers.typing import ConfigType

    from .context import Context
    from .delivery import Delivery, DeliveryRegistry
    from .envelope import Envelope
    from .hass_api import HomeAssistantAPI
    from .people import PeopleRegistry

# Markup that spoken transports hand straight to the voice assistant. Simplification
# strips angle brackets, so SSML has to be passed through untouched or the assistant
# ends up speaking the tag names out loud.
RE_MARKUP_TAG = re.compile(r"(</?[A-Za-z][\w.:-]*(?:\s[^<>]*?)?/?>)")
# a URL, with any brackets or quotes before it
RE_URL_WORD = re.compile(r"[\W_]*[a-z][a-z0-9+.-]*://\S", re.IGNORECASE)
RE_MARKUP_TAG_NAME = re.compile(r"</?([A-Za-z][\w.:-]*)")
SSML_TAG_NAMES = frozenset({
    "alexa:name",
    "amazon:domain",
    "amazon:effect",
    "amazon:emotion",
    "audio",
    "break",
    "emphasis",
    "lang",
    "mark",
    "phoneme",
    "prosody",
    "say-as",
    "speak",
    "sub",
    "voice",
})

# Emoji prefix per priority, for a transport that offers one (medium: no prefix)
PRIORITY_PREFIX: dict[str, str] = {
    "critical": "\U0001f6a8 ",  # police car light
    "high": "⚠️ ",  # warning sign
    "low": "\U0001f539 ",  # small blue diamond
    "minimum": "\U0001f539 ",  # small blue diamond
}

# Sign characters kept even though their Unicode category (Sm) would otherwise be stripped,
# so numeric values like "+3" or "-3" aren't left indistinguishable from "3".
SIGN_CHARS = frozenset("+-=%")

_LOGGER = logging.getLogger(__name__)


class Transport:
    """Base class for delivery transports.

    Sub classes integrste with Home Assistant notification services
    or alternative notification mechanisms.
    """

    name: str
    # the Home Assistant integration this transport depends on, if any - only used to judge
    # how loudly to log when the transport isn't viable
    integration_domain: ClassVar[str | None] = None
    declared_options: ClassVar[list[DeliveryOption]] = []
    # a transport sending only through an action the configuration names, with no way of finding one itself,
    # whose standard delivery is the transport's own when its `delivery_defaults` has an action
    action_configured: ClassVar[bool] = False
    # whether its deliveries can be sent any kind of target, so one can be chosen to notify a recipient's device
    any_target: ClassVar[bool] = False
    # whether it makes its own network connection, set up by its `connection` configuration
    uses_connection: ClassVar[bool] = False

    @abstractmethod
    def __init__(self, context: Context, transport_config: ConfigType | None = None) -> None:
        self.hass_api: HomeAssistantAPI = context.hass_api
        self.people_registry: PeopleRegistry = context.people_registry
        self.delivery_registry: DeliveryRegistry = context.delivery_registry
        self.context: Context = context
        transport_config = transport_config or {}
        self.transport_config = TransportConfig(transport_config, class_config=self.default_config)

        self.delivery_defaults: DeliveryConfig = self.transport_config.delivery_defaults
        self.config_enabled = self.transport_config.enabled
        self.enabled = self.config_enabled
        self.alias = self.transport_config.alias
        self.last_error_at: dt.datetime | None = None
        self.last_error_in: str | None = None
        self.last_error_message: str | None = None
        self.error_count: int = 0
        self._unavailable: bool = False

    async def initialize(self) -> None:
        """Async post-construction initialization"""
        if self.name is None:
            raise IntegrationError("Invalid nameless transport adaptor subclass")

    def setup_delivery_options(self, options: dict[str, Any], delivery_name: str) -> dict[str, Any]:
        return {}

    @property
    def supported_features(self) -> TransportFeature:
        return TransportFeature.MESSAGE | TransportFeature.TITLE

    def features_for(self, action: str | None, options: dict[str, Any]) -> TransportFeature:
        """What a delivery with this action and options supports, before its own `features` option is applied"""
        return self.supported_features

    def replaces_tracked(self, delivery: Delivery) -> bool:
        """Whether a notification sent by this delivery takes the place of the last one with the same tracker

        Where it does, it's never a duplicate of that one. Anywhere else it would only be a repeat.
        """
        return False

    def clears_tracked(self, delivery: Delivery) -> bool:
        """Whether this delivery clears what was last sent with the same tracker, rather than sending another"""
        return False

    def action_event(self, options: dict[str, Any]) -> str | None:
        """The type of event fired when an action button sent by a delivery with these options is pressed, if any"""
        return None

    @callback
    def on_action_event(self, event: Event) -> None:
        """Snooze or silence notifications, where that's what the button pressed was for"""
        action: Any = event.data.get(ATTR_ACTION)
        if isinstance(action, str) and action.startswith("SUPERNOTIFY_"):
            self.context.snoozer.handle_command_event(event, self.people_registry.enabled_recipients())

    @property
    def targets(self) -> Target:
        return self.delivery_defaults.target if self.delivery_defaults.target is not None else Target()

    @property
    def unique_target_categories(self) -> list[str | TargetEntityCategory]:
        """Target categories nothing else could claim - a value shape/prefix unique to this
        transport (e.g. `ATTR_EMAIL`), or an entity domain+platform combination unique to it.

        This is what drives implicit selection (`Notification.select_deliveries()`): a
        delivery whose transport declares one of these, and whose category is actually
        present in the notification's target or an available recipient's own capabilities,
        becomes an auto-selection candidate - the same way giving an email address has always
        implied the `email` delivery. Empty by default; a transport with nothing here is
        never implicitly selected on its own, only by an explicit call/scenario/recipient ask.
        """
        return []

    @property
    def fallback_target_categories(self) -> list[str | TargetEntityCategory]:
        """Target categories this transport will claim once nothing more specific did -
        e.g. `notify_entity`'s bare `notify.*` domain match, after html5/alexa_devices' own
        platform-scoped (and therefore `unique`) matches on the same domain get first refusal.

        Also drives implicit selection, like `unique_target_categories`, but ranked to lose
        selection-order ties to a delivery selected via a `unique` match (see
        `default_selection_rank()`).
        """
        return []

    @property
    def other_target_categories(self) -> list[str | TargetEntityCategory]:
        """Target categories this transport understands well enough to build a full envelope
        from, but that are too ambiguous to drive auto-selection on their own - several
        transports competing for the same bare entity domain (`media_player`, matched by
        kodi/tts/the `media` transport/alexa_media_player/chime), where an entity alone
        doesn't say which one of them was actually meant.
        """
        return []

    @property
    def target_categories(self) -> list[str | TargetEntityCategory]:
        """The target categories this transport understands, independent of any delivery -
        the union of `unique_target_categories`, `fallback_target_categories` and
        `other_target_categories`, for envelope-building (`Delivery.target_categories`/
        `Delivery.select_targets()`). Selection itself only ever looks at the first two.
        """
        return [*self.unique_target_categories, *self.fallback_target_categories, *self.other_target_categories]

    @property
    def default_config(self) -> TransportConfig:
        config = TransportConfig()
        config.delivery_defaults.target_required = default_target_required(
            self.unique_target_categories, self.fallback_target_categories, self.other_target_categories
        )
        config.delivery_defaults.selection_rank = default_selection_rank(
            self.unique_target_categories, self.fallback_target_categories
        )
        config.delivery_defaults.inclusion = default_inclusion(
            self.unique_target_categories, self.fallback_target_categories
        )
        return config

    def is_viable(self, hass_api: HomeAssistantAPI) -> bool:
        """Whether this transport currently has what it needs to auto-configure a delivery.

        Always True for an `action_configured` transport: an explicit delivery can supply its own action
        regardless of whether the service is discoverable here, and is_viable() can't see delivery-level
        config, so it can't rule that out - DeliveryRegistry prunes the transport entirely once it's
        confirmed no delivery (explicit or auto) uses it.

        Default implementation just defers to `build_standard_deliveries()` and checks for
        a non-empty result - correct for any transport, but builds (and discards) the
        `DeliveryConfig`s to answer what's otherwise a yes/no question. Override with a
        standalone check (matching `build_standard_deliveries()`'s own condition) in a
        transport where that's cheap and doesn't require mutating `self.delivery_defaults`
        to find out - most transports that gate purely on hass_api state (a config entry, a
        registered service, discovered entities) can. Skip the override where viability can
        only be discovered by doing the same service/entity lookup
        `build_standard_deliveries()` itself needs to build the config (e.g. `discord`,
        `pushover`, `sms` - discovering *which* service is available - or `email`, which
        also decides *how* to send based on what's found).
        """
        return self.action_configured or bool(self.build_standard_deliveries(hass_api))

    def build_standard_deliveries(self, hass_api: HomeAssistantAPI) -> dict[str, ConfigType]:
        """Build every 'standard' (auto-generatable) delivery this transport contributes,
        keyed by name: its own default (keyed by `self.name`) plus any extras.

        Only ever called once `is_viable()` has returned True for the same `hass_api` -
        callers must check that first. Most overrides trust this and skip re-checking
        their own viability condition; the exception is a transport whose viability can
        only be discovered by doing the very lookup this method needs anyway (see
        `is_viable()`'s docstring) - those keep their own guard and still return an empty
        dict, simply because there's nothing to gain by trusting the caller there.
        """
        if self.action_configured and self.delivery_defaults.action:
            return {self.name: {}}
        return {}

    def validate_action(self, action: str | None) -> bool:
        """Override in subclass if transport has fixed action or doesn't require one"""
        return action == self.delivery_defaults.action

    def priority_prefix(self, envelope: Envelope) -> str:
        """Emoji to start a message with for its priority, or nothing for medium"""
        return PRIORITY_PREFIX.get(envelope.priority or "medium", "")

    def validate_notify_action(self, action: str | None) -> bool:
        """For a transport sending through an integration's `notify.<name>` action, named as the user chose"""
        if action and action.startswith("notify.") and action.split(".", 1)[1]:
            return True
        _LOGGER.warning("SUPERNOTIFY %s: action must be a notify.* service, got: %r", self.name, action)
        return False

    @classmethod
    def live_capable(cls, os_name: str | None, os_version: str | None) -> bool:
        """Whether a device can show a live activity, for a transport with the LIVE feature"""
        return False

    async def send_live(
        self,
        targets: list[str],
        key: str,
        content: dict[str, Any],
        context: HomeAssistantContext | None = None,
        final: bool = False,
    ) -> None:
        """Show a live activity on these targets, or update it in place, for a transport with the LIVE feature"""
        raise NotImplementedError

    async def clear_live(self, targets: list[str], key: str, context: HomeAssistantContext | None = None) -> None:
        """Take a live activity off these targets, for a transport with the LIVE feature"""
        raise NotImplementedError

    async def safe_grab_image(self, envelope: Envelope) -> Path | None:
        """The notification's image, or None, a failure to get one not stopping the delivery"""
        try:
            return await envelope.grab_image()
        except Exception as e:
            _LOGGER.warning("SUPERNOTIFY %s: failed to grab image: %s", self.name, e)
            return None

    def absolute_url(self, url: str) -> str | None:
        """A URL the recipient's device can fetch, for one that may be relative to Home Assistant"""
        return self.hass_api.abs_url(url)

    async def image_url(self, envelope: Envelope, grab: bool = True) -> str | None:
        """A URL the recipient's device can fetch the notification's image from - its `snapshot_url`,
        or else, with `grab`, an image grabbed from its camera and served from the media folder, as is
        one with a `crop`, which the device fetching the URL wouldn't do"""
        media: dict[str, Any] = envelope.media or {}
        snapshot_url: str | None = media.get(ATTR_MEDIA_SNAPSHOT_URL)
        if snapshot_url and not (grab and media.get(ATTR_MEDIA_CROP)):
            return self.absolute_url(str(snapshot_url))
        if not grab:
            return None
        url: str | None = None
        image_path: Path | None = await self.safe_grab_image(envelope)
        if image_path is not None:
            try:
                url = await self.context.media_storage.object_url(image_path)
            except Exception as e:
                _LOGGER.debug("SUPERNOTIFY %s: no url for %s: %s", self.name, image_path, e)
        # a cropped image that couldn't be grabbed or served falls back to all of it
        return url or (self.absolute_url(str(snapshot_url)) if snapshot_url else None)

    def attributes(self) -> dict[str, Any]:
        attrs: dict[str, Any] = {
            ATTR_NAME: self.name,
            ATTR_ENABLED: self.enabled,
            CONF_DELIVERY_DEFAULTS: self.delivery_defaults,
        }
        if self.alias:
            attrs[ATTR_FRIENDLY_NAME] = self.alias
        if self.last_error_at:
            attrs["last_error_at"] = self.last_error_at
            attrs["last_error_in"] = self.last_error_in
            attrs["last_error_message"] = self.last_error_message
        attrs["error_count"] = self.error_count
        attrs.update(self.extra_attributes())
        return attrs

    def extra_attributes(self) -> dict[str, Any]:
        return {}

    @abstractmethod
    async def deliver(self, envelope: Envelope, debug_trace: DebugTrace | None = None) -> bool:
        """Delivery implementation

        Args:
        ----
            envelope (Envelope): envelope to be delivered
            debug_trace (DebugTrace): debug info collector

        """

    async def common_string(self, key: str) -> str:
        """Text for the recipient from the `common` translations, in the Home Assistant language"""
        strings: dict[str, str] = await self.hass_api.translations("common")
        return strings[f"component.{DOMAIN}.common.{key}"]

    def set_action_data(self, action_data: dict[str, Any], key: str, data: Any | None) -> dict[str, Any]:  # ruff: ignore[any-type]
        if data is not None:
            action_data[key] = data
        return action_data

    async def call_action(
        self,
        envelope: Envelope,
        qualified_action: str | None = None,
        action_data: dict[str, Any] | None = None,
        target_data: dict[str, Any] | None = None,
        implied_target: bool = False,  # True if the qualified action implies a target
        single_target: bool = False,  # True if the action reaches only one target, so not finding it isn't an error
    ) -> bool:
        action_data = action_data or {}
        start_time = time.time()
        domain = service = None
        delivery: Delivery = envelope.delivery
        try:
            qualified_action = qualified_action or delivery.action
            if not qualified_action:
                _LOGGER.debug(
                    "SUPERNOTIFY Skipping %s action call with no service, targets %s",
                    envelope.delivery.name,
                    action_data.get(ATTR_TARGET),
                )
                envelope.skipped = 1
                envelope.skip_reason = SuppressionReason.NO_ACTION
                return False
            if (
                delivery.target_required == TargetRequired.ALWAYS
                and not action_data.get(ATTR_TARGET)
                and not action_data.get(ATTR_ENTITY_ID)
                and not implied_target
                and not target_data
            ):
                _LOGGER.debug(
                    "SUPERNOTIFY Skipping %s action call for service %s, missing targets",
                    envelope.delivery.name,
                    qualified_action,
                )
                envelope.skipped = 1
                envelope.skip_reason = SuppressionReason.NO_TARGET
                return False

            domain, service = qualified_action.split(".", 1)
            # a delivery with a fallback, or used as one, waits for its call, so that an error in the
            # service is seen and the next one can be tried - otherwise only a missing service or bad
            # data would be
            wait: dict[str, Any] = {"blocking": True} if (delivery.fallback or delivery.is_fallback) else {}
            start_time = time.time()
            timestamp: dt.datetime | None = None
            if target_data:
                # home-assistant messes with the service_data passed by ref
                service_data_as_sent = dict(action_data)
                timestamp = dt.datetime.now(tz=dt_util.get_default_time_zone())
                service_response = await self.hass_api.call_service(
                    domain,
                    service,
                    service_data=action_data,
                    target=target_data,
                    debug=delivery.debug,
                    context=envelope.ha_context,
                    **wait,
                )
                envelope.calls.append(
                    CallRecord(
                        timestamp,
                        time.time() - start_time,
                        domain,
                        service,
                        debug=delivery.debug,
                        action_data=service_data_as_sent,
                        target_data=target_data,
                        service_response=service_response,
                    )
                )
            else:
                service_data_as_sent = dict(action_data)
                timestamp = dt.datetime.now(tz=dt_util.get_default_time_zone())
                service_response = await self.hass_api.call_service(
                    domain, service, service_data=action_data, debug=delivery.debug, context=envelope.ha_context, **wait
                )
                envelope.calls.append(
                    CallRecord(
                        timestamp,
                        time.time() - start_time,
                        domain,
                        service,
                        debug=delivery.debug,
                        action_data=service_data_as_sent,
                        service_response=service_response,
                    )
                )

            envelope.delivered = 1
            self.log_delivery_recovered()
            return True
        except Exception as e:
            not_found: bool = isinstance(e, ServiceNotFound)
            # a bare `assert` in an action raises with no message, so name the exception instead
            error: str = str(e) or type(e).__name__
            envelope.failed_calls.append(
                CallRecord(
                    timestamp,
                    time.time() - start_time,
                    domain,
                    service,
                    action_data,
                    target_data,
                    exception=error,
                )
            )
            if not_found and single_target:
                # like a rejected e-mail address, one target that couldn't be reached rather than
                # the transport failing
                _LOGGER.warning("SUPERNOTIFY Missed %s target, %s, id: %s", self.name, e, envelope.notification_id)
                return False
            self.record_error(error, method="call_action")
            self.log_delivery_failure(
                e,
                "SUPERNOTIFY Failed to notify %s via %s.%s, id: %s",
                self.name,
                domain,
                service,
                envelope.notification_id,
            )
            envelope.error_count += 1
            # a missing action explains itself, only an unexpected error needs its stack trace
            envelope.delivery_error = [str(e)] if not_found else format_exception(e)
            return False

    def record_error(self, message: str, method: str) -> None:
        self.last_error_at = dt_util.utcnow()
        self.last_error_message = message
        self.last_error_in = method
        self.error_count += 1

    def log_delivery_failure(self, err: BaseException, message: str, *args: Any) -> None:
        """Log a delivery failure, passing the exception caught in the caller's except block.

        Logged at ERROR (with traceback, unless it's only a missing action) the first time this transport becomes unavailable,
        then downgraded to DEBUG for consecutive failures until it recovers - avoids
        spamming the log every notification while an external service/device stays down.
        Call alongside record_error(), which keeps tracking the lifetime error count
        regardless of log level.
        """
        exc_info: BaseException | None = None if isinstance(err, ServiceNotFound) else err
        if self._unavailable:
            _LOGGER.debug(message, *args, exc_info=exc_info)
        else:
            _LOGGER.error(message, *args, exc_info=exc_info)
            self._unavailable = True

    def log_delivery_recovered(self) -> None:
        """Call on a successful delivery - logs once if this transport was previously
        flagged unavailable, then clears the flag."""
        if self._unavailable:
            _LOGGER.info("SUPERNOTIFY %s transport recovered after prior delivery failures", self.name)
            self._unavailable = False

    def simplify(self, text: str | None, strip_urls: bool = False) -> str | None:
        """Simplify text for delivery transports with speaking or plain text interfaces.

        Spoken transports can be handed SSML, which the voice assistant parses itself.
        Simplification removes angle brackets, so applying it to SSML turns the markup
        into words the assistant reads out loud. When a spoken transport is given SSML,
        the tags are left alone and only the text around them is simplified, so emoji,
        URLs and symbols are still cleaned up.
        """
        if not text:
            return None
        if self.supported_features & TransportFeature.SPOKEN and self._is_ssml(text):
            simplified = "".join(
                fragment if index % 2 else self._simplify_around_markup(fragment, strip_urls)
                for index, fragment in enumerate(RE_MARKUP_TAG.split(text))
            )
        else:
            simplified = self._simplify_text(text, strip_urls)
        _LOGGER.debug("SUPERNOTIFY Simplified text to: %s", simplified)
        return simplified

    @staticmethod
    def _is_ssml(text: str) -> bool:
        """Tell SSML markup apart from stray angle brackets in ordinary text."""
        for tag in RE_MARKUP_TAG.findall(text):
            name = RE_MARKUP_TAG_NAME.match(tag)
            if name is not None and name.group(1).lower() in SSML_TAG_NAMES:
                return True
        return False

    @staticmethod
    def _strip_urls(text: str) -> str:
        return " ".join(word for word in text.split() if not RE_URL_WORD.match(word))

    @classmethod
    def _simplify_text(cls, text: str, strip_urls: bool = False) -> str:
        """Remove symbols, and optionally URLs, that can trip up voice assistants."""
        if strip_urls:
            text = cls._strip_urls(text)
        text = unicodedata.normalize("NFC", text)
        text = text.translate(str.maketrans("_", " ", "()£$<>"))
        return "".join(
            c for c in text if c in SIGN_CHARS or unicodedata.category(c) not in ("So", "Sk", "Sm", "Mn", "Sc")
        )

    @classmethod
    def _simplify_around_markup(cls, fragment: str, strip_urls: bool) -> str:
        """Simplify a fragment of text sitting between two SSML tags, keeping the
        whitespace at either end so that words do not end up glued to the markup."""
        if not fragment.strip():
            return fragment
        lead = fragment[: len(fragment) - len(fragment.lstrip())]
        trail = fragment[len(fragment.rstrip()) :]
        return f"{lead}{cls._simplify_text(fragment.strip(), strip_urls)}{trail}"
