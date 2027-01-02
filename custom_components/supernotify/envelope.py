from __future__ import annotations

import copy
import hashlib
import json
import logging
import string
import time
import typing
from typing import Any, cast

from homeassistant.helpers.template import is_template_string
from homeassistant.util.ulid import ulid_now
from jinja2 import TemplateError

from custom_components.supernotify.people import Recipient
from custom_components.supernotify.target import Target

from .common import DupeCheckable, canonical_priority
from .const import (
    ACTION_LEVEL_NOTIFICATION,
    ATTR_ACTION,
    ATTR_ACTION_URL,
    ATTR_FORCE_RESEND,
    ATTR_MEDIA,
    ATTR_MEDIA_CAMERA_ENTITY_ID,
    ATTR_MEDIA_CLIP_URL,
    ATTR_MEDIA_CROP,
    ATTR_MEDIA_SNAPSHOT_PATH,
    ATTR_MEDIA_SNAPSHOT_URL,
    ATTR_MESSAGE,
    ATTR_MESSAGE_HTML,
    ATTR_PRIORITY,
    ATTR_SPOKEN_MESSAGE,
    ATTR_TIMESTAMP,
    ATTR_TITLE,
    CONF_LEVEL,
    CONF_TITLE,
    CONF_URI,
    PRIORITY_MEDIUM,
)
from .media_grab import grab_extra_images, grab_image
from .model import (
    ConditionVariables,
    DataFilter,
    DeliveryCustomization,
    MessageOnlyPolicy,
    SuppressionReason,
    TargetRequired,
    TransportFeature,
)
from .options import (
    OPTION_DATA_KEYS_SELECT,
    OPTION_MESSAGE_USAGE,
    OPTION_SIMPLIFY_TEXT,
    OPTION_STRIP_URLS,
)

if typing.TYPE_CHECKING:
    from anyio import Path
    from homeassistant.core import Context as HAContext

    from custom_components.supernotify.common import CallRecord

    from .context import Context
    from .delivery import Delivery
    from .media_grab import ExtraImage
    from .notification import Notification
    from .scenario import Scenario

_LOGGER = logging.getLogger(__name__)

HASH_PREP_TRANSLATION_TABLE = table = str.maketrans("", "", string.punctuation + string.digits)


def _button_name(action: dict[str, Any]) -> tuple[str, str | None] | None:
    """What makes an action unique: its name, with the link for the Companion App's `URI`, which any button can use"""
    name: str | None = action.get(ATTR_ACTION)
    if not name:
        return None
    return name, str(action.get(CONF_URI) or action.get(ATTR_ACTION_URL)) if name == "URI" else None


class Envelope(DupeCheckable):
    """Wrap a notification with a specific set of targets and service data possibly customized for those targets"""

    _SCENARIO_TEMPLATE_DIRECTIVE_KEYS = frozenset({"message_template", "title_template"})

    def __init__(
        self,
        delivery: Delivery,
        notification: Notification | None = None,
        target: Target | None = None,  # targets only for this delivery
        data: dict[str, Any] | None = None,
        context: Context | None = None,  # notification data customized for this delivery
        ha_context: HAContext | None = None,  # calling HA service context, propagated to HA service calls
    ) -> None:
        self.target: Target = target or Target()
        self.context: Context | None = context
        self.ha_context: HAContext | None = ha_context
        self.delivery_name: str = delivery.name
        self.delivery: Delivery = delivery
        self._notification = notification
        self.notification_id = None
        self.media = None
        self.action_groups = None
        self.priority = PRIORITY_MEDIUM
        self._message: str | None = None
        self._title: str | None = None
        self.message_html: str | None = None
        self.spoken_message: str | None = None
        self._spoken_from_caller: bool = True
        self.force_resend: bool = False
        # the key of the notification's tracker, to replace the last one sent with it, where the transport can
        self.tracker: str | None = None
        self.data: dict[str, Any] = {}  # delivery/target/scenario/action data
        self.actions: list[dict[str, Any]] = []
        if notification:
            delivery_config_data: dict[str, Any] = notification.delivery_data(delivery)
            self._enabled_scenarios: dict[str, Scenario] = notification.enabled_scenarios
            # in reverse of usual logic, delivery config wins over notification data for message and title
            self._message = delivery_config_data.pop(ATTR_MESSAGE, notification.message)
            self._title = delivery_config_data.pop(ATTR_TITLE, notification._title)
            self.id = f"{notification.id}_{self.delivery_name}"
        else:
            # should be testing scenarios only
            delivery_config_data = {}
            self._enabled_scenarios = {}
            self.id = ulid_now()
        # the keys of `data` given in the notify call, rather than set in the configuration
        self._caller_data_keys: set[str] = set(delivery_config_data)
        if notification:
            self._caller_data_keys.update(getattr(notification, "extra_data", None) or {})
        if data:
            self.data = copy.deepcopy(data)
            if delivery_config_data:
                # notification-level delivery override wins over scenario/delivery data
                self.data |= delivery_config_data
        else:
            self.data = delivery_config_data or {}

        # how to confirm the delivery arrived, for a transport that can - see tracking.py
        self.confirm_receipt: dict[str, Any] | None = None
        if notification:
            self.notification_id = notification.id
            self.tracker = notification.tracker
            self.confirm_receipt = notification.confirm_receipt_for(delivery)
            self.media = self._supported_media(notification.media)
            self.action_groups = notification.action_groups
            self.actions = notification.actions
            self.priority = canonical_priority(self.data.pop(ATTR_PRIORITY, notification.priority))
            self.message_html = self.data.pop(ATTR_MESSAGE_HTML, notification.message_html)
            # a spoken message set on the delivery or by a scenario is configuration
            self._spoken_from_caller = (
                ATTR_SPOKEN_MESSAGE not in self.data or ATTR_SPOKEN_MESSAGE in self._caller_data_keys
            )
            self.spoken_message = self.data.pop(ATTR_SPOKEN_MESSAGE, notification.spoken_message)
            self.force_resend = self.data.pop(ATTR_FORCE_RESEND, notification.force_resend)

        self.timestamp_format: str | None = self.data.pop(ATTR_TIMESTAMP, None)

        # from this point on `self.data` has no internal Supernotify fields

        if notification and hasattr(notification, "condition_variables"):  # yeuchh
            self.condition_variables: ConditionVariables = notification.condition_variables
        else:
            self.condition_variables = ConditionVariables()

        # Scenario/delivery overrides can express `data` values (e.g. volume,
        # volume_level, method for alexa_announce) as Jinja2 templates. These
        # must be resolved once, here, before any transport sees `self.data` -
        # previously they were only rendered for the archive copy built in
        # contents(), so the transport call itself received the raw template
        # string (#64). Keep the pre-render copy so contents() can still show
        # the raw template alongside the resolved value for debugging.
        self._raw_data: dict[str, Any] = dict(self.data)
        if self.context:
            self.data = self._render_data_templates(self.data)

        dropped: TransportFeature = delivery.dropped_features
        self.message = self._compute_message() if not dropped & TransportFeature.MESSAGE else None
        if dropped & TransportFeature.MESSAGE:
            self.message_html = None
        self.title = self._compute_title() if not dropped & TransportFeature.TITLE else None

        self.delivered: int = 0
        self.error_count: int = 0
        self.skipped: int = 0
        self.skip_reason: SuppressionReason | None = None
        self.calls: list[CallRecord] = []
        self.failed_calls: list[CallRecord] = []
        self.delivery_error: list[str] | None = None

    def customize_data(self, data: dict[str, Any], prune_empty: bool = True) -> dict[str, Any]:
        """Return data filtered by delivery data_keys_select option, pruning empty maps by default."""
        if not data:
            return data
        rules = self.delivery.options.get(OPTION_DATA_KEYS_SELECT)
        return DataFilter(rules).apply(data, prune_empty=prune_empty)

    def _supported_media(self, media: dict[str, Any] | None) -> dict[str, Any] | None:
        """The notification's `media`, less any the delivery's `features` option switches off"""
        dropped: TransportFeature = self.delivery.dropped_features
        unsupported: set[str] = set()
        if dropped & TransportFeature.VIDEO:
            unsupported.add(ATTR_MEDIA_CLIP_URL)
        if dropped & (TransportFeature.IMAGES | TransportFeature.SNAPSHOT_IMAGE):
            unsupported.update((ATTR_MEDIA_CAMERA_ENTITY_ID, ATTR_MEDIA_SNAPSHOT_PATH, ATTR_MEDIA_CROP))
        if dropped & TransportFeature.IMAGES:
            unsupported.add(ATTR_MEDIA_SNAPSHOT_URL)
        if not media or not unsupported:
            return media
        return {k: v for k, v in media.items() if k not in unsupported}

    async def grab_image(self) -> Path | None:
        """Grab an image from a camera, snapshot URL, MQTT Image etc"""
        image_path: Path | None = None
        if self.delivery.dropped_features & (TransportFeature.IMAGES | TransportFeature.SNAPSHOT_IMAGE):
            return None
        if self._notification:
            image_path = await grab_image(
                self._notification, self.delivery, self._notification.context, ha_context=self.ha_context
            )
        return image_path

    async def grab_extra_images(self) -> list[ExtraImage]:
        """The images of the `media` items after the first, for a transport that sends more than one
        image - none for any other, which sends only the notification's own image"""
        if self._notification and self.delivery.supported_features & TransportFeature.EXTRA_IMAGES:
            return await grab_extra_images(
                self._notification, self.delivery, self._notification.context, ha_context=self.ha_context
            )
        return []

    def render_action(self, action: dict[str, Any], caller: bool = False) -> dict[str, Any]:
        """Mobile action with its `action_template`, `title_template` and `uri_template` rendered, and `level` dropped

        `caller` is for an action given in the notify call rather than an action group, whose templates
        are only rendered where `caller_templates` is on, and otherwise left out"""
        rendered: dict[str, Any] = {k: v for k, v in action.items() if k != CONF_LEVEL}
        for field in (ATTR_ACTION, CONF_TITLE, CONF_URI):
            template_format = rendered.pop(f"{field}_template", None)
            if template_format is None or self.context is None:
                continue
            if caller and not self.context.caller_templates:
                _LOGGER.warning(
                    "SUPERNOTIFY %s_template in a notify call action for %s not rendered, as Render Templates in Notify Calls is off",
                    field,
                    self.delivery_name,
                )
                continue
            try:
                context_vars = (
                    cast("dict[str,Any]", self.condition_variables.as_dict()) if self.condition_variables else {}
                )
                rendered[field] = self.context.hass_api.template(template_format).async_render(variables=context_vars)
            except TemplateError as e:
                self.error_count += 1
                _LOGGER.warning("SUPERNOTIFY Rendering %s_template for %s failed: %s", field, self.delivery_name, e)
        return rendered

    def buttons(
        self, given: list[Any] | None = None, extra: list[dict[str, Any]] | None = None
    ) -> list[dict[str, Any]]:
        """Mobile actions for the transport to send as buttons, none where the delivery doesn't support `ACTIONS`

        The notification's own actions, then any `extra` the transport adds, then those of each action group
        chosen. The same action can be in more than one group, but an action on the notification gives way to
        one of the same name in `given`, the actions already in the delivery's `data`."""
        if not self.delivery.supported_features & TransportFeature.ACTIONS:
            return []
        given_names: set[Any] = {_button_name(a) for a in given or [] if isinstance(a, dict)} - {None}
        ad_hoc: list[dict[str, Any]] = [
            self.render_action(a, caller=True) for a in self.actions if a.get(CONF_LEVEL) != ACTION_LEVEL_NOTIFICATION
        ]
        # an action can be empty if it had only templates, and they weren't rendered
        buttons: list[dict[str, Any]] = [b for b in ad_hoc if b and _button_name(b) not in given_names]
        buttons.extend(extra or [])
        for group, actions in (self.context.mobile_actions if self.context else {}).items():
            if self.action_groups is None or group in self.action_groups:
                buttons.extend(self.render_action(a) for a in actions if a.get(CONF_LEVEL) != ACTION_LEVEL_NOTIFICATION)
        return buttons

    def notification_uri(self, absolute: bool = False) -> str | None:
        """URI to open when the notification itself is tapped, from a `level: notification` mobile action

        Where there's more than one, an action on the notification wins, then the action groups
        in the order chosen, which is those on the notification followed by each scenario in turn.
        `absolute` is for where a path relative to Home Assistant, like `/lovelace/cameras`, won't do.
        """
        groups: dict[str, list[dict[str, Any]]] = self.context.mobile_actions if self.context else {}
        group_names: list[str] = list(groups) if self.action_groups is None else self.action_groups
        candidates: list[tuple[dict[str, Any], bool]] = [
            *((action, True) for action in self.actions),
            *((action, False) for name in group_names for action in groups.get(name, [])),
        ]
        for action, caller in candidates:
            if action.get(CONF_LEVEL) == ACTION_LEVEL_NOTIFICATION:
                uri: str | None = self.render_action(action, caller=caller).get(CONF_URI)
                if uri and absolute and self.context and str(uri).startswith("/"):
                    return self.context.hass_api.abs_url(str(uri))
                if uri:
                    return str(uri)
        return None

    def core_action_data(self, force_message: bool = True) -> dict[str, Any]:
        """Build the core set of `service_data` dict to pass to underlying notify service"""
        # TODO: remove all logic, so only called to pre-populate `data`
        data: dict[str, Any] = {}
        # message is mandatory for notify platform
        if self.message is None:
            if force_message:
                data[ATTR_MESSAGE] = ""
        else:
            data[ATTR_MESSAGE] = self.message

        if self.timestamp_format and ATTR_MESSAGE in data:
            data[ATTR_MESSAGE] = f"{data[ATTR_MESSAGE]} [{time.strftime(self.timestamp_format, time.localtime())}]"
        if self.title is not None:
            data[ATTR_TITLE] = self.title
        return data

    def contents(self, minimal: bool = True, **_kwargs: Any) -> dict[str, typing.Any]:
        exclude_attrs: list[str] = [
            "_notification",
            "context",
            "ha_context",
            "condition_variables",
            "force_resend",
            "tracker",
            "confirm_receipt",
        ]
        if minimal:
            exclude_attrs.append("delivery")
            features: TransportFeature = self.delivery.supported_features
            if not features & TransportFeature.ACTIONS:
                exclude_attrs.extend(["actions", "action_groups"])
            if not features & (TransportFeature.IMAGES | TransportFeature.VIDEO | TransportFeature.LIVE_VIDEO):
                exclude_attrs.append(ATTR_MEDIA)
            if not features & TransportFeature.MESSAGE:
                exclude_attrs.extend(["message_html", "message"])
            if features & TransportFeature.SPOKEN:
                exclude_attrs.append("message_html")
            else:
                exclude_attrs.append("spoken_message")
            if not features & TransportFeature.TITLE:
                exclude_attrs.append("title")
            if self.delivery.target_required == TargetRequired.NEVER:
                exclude_attrs.append("target")

        json_ready = {k: v for k, v in self.__dict__.items() if k not in exclude_attrs and not k.startswith("_")}
        json_ready["data"] = self._resolve_data_templates(self._raw_data)
        json_ready["calls"] = [call.contents() for call in self.calls]
        return json_ready

    def __eq__(self, other: Any | None) -> bool:  # ruff: ignore[any-type]
        """Specialized equality check for subset of attributes"""
        if other is None or not isinstance(other, Envelope):
            return False
        return bool(
            self.target == other.target
            and self.delivery_name == other.delivery_name
            and self.data == other.data
            and self.notification_id == other.notification_id
        )

    def __repr__(self) -> str:
        """Return a concise string representation of the Envelope.

        The returned string includes the envelope's message, title, and delivery name
        in the form: Envelope(message={message},title={title},delivery={delivery_name}).

        Primarily intended for debugging and logging; note that attribute values are
        inserted directly and may not be quoted or escaped.
        """
        return f"Envelope(message={self.message},title={self.title},delivery={self.delivery_name})"

    def record_recipient_notifications(self, recorded_person_ids: set[str]) -> None:
        """Update every involved recipient's notify.recipient_<name> entity (if it has one),
        so its state (or, on HA < 2026.3, its last_notified attribute - see
        RecipientNotifyEntity.record_notification()) reflects delivery regardless of which
        target form the caller used - a plain person_id, an email/phone/mobile override,
        notify.recipient_<name> itself, or anything else Recipient.initialize() folds into the
        same Target. Delivery target selection keeps person_ids, and generate_targets() narrows
        them to the recipients each envelope actually reaches (see _attach_person_ids()), so
        that's the one reliable link back from an arbitrary envelope to the Recipient objects
        it reached - see RecipientNotifyEntity.record_notification() for
        why this call is needed at all rather than leaving it to HA's own NotifyEntity state
        tracking.

        `recorded_person_ids` are the recipients already recorded by the notification's other
        envelopes, which this adds to, so a recipient reached by several deliveries is only
        recorded once - each is a state write, and would otherwise show up in the logbook as
        several identical entries at the same moment."""
        if self.target is None or self.context is None:
            return
        for person_id in self.target.person_ids:
            if person_id in recorded_person_ids:
                continue
            recipient: Recipient | None = self.context.people_registry.people.get(person_id)
            if recipient is not None:
                recorded_person_ids.add(person_id)
                recipient.on_notification(self.ha_context)

    def _compute_title(self, ignore_usage: bool = False) -> str | None:
        # message and title reverse the usual defaulting, delivery config overrides runtime call

        title: str | None = None
        message_usage = self.delivery.option_str(OPTION_MESSAGE_USAGE)
        if not ignore_usage and message_usage.upper() in (MessageOnlyPolicy.USE_TITLE, MessageOnlyPolicy.COMBINE_TITLE):
            # Message sourced from title text, title field dropped
            title = None
        else:
            title = self.delivery.title if self.delivery.title is not None else self._title
            title = self._render_scenario_templates(title, "title_template", "notification_title")
            if (
                self.delivery.option_bool(OPTION_SIMPLIFY_TEXT) is True
                or self.delivery.option_bool(OPTION_STRIP_URLS) is True
            ):
                title = self.delivery.transport.simplify(title, strip_urls=self.delivery.option_bool(OPTION_STRIP_URLS))

        if title is None:
            return None
        return str(title)

    def _spoken_message(self, msg: str | None) -> str | None:
        """Alternative message only for spoken voice transports"""
        return self.spoken_message if self.spoken_message is not None else msg

    def _message_carries_title(self) -> bool:
        """The message is all that's seen or heard - no title field, or spoken where any title is only on a screen"""
        features = self.delivery.supported_features
        return not features & TransportFeature.TITLE or bool(features & TransportFeature.SPOKEN)

    def _compute_message(self) -> str | None:
        # message and title reverse the usual defaulting, delivery config overrides runtime call

        # self._message could be top level `message` or `message` set in delivery override
        msg: str | None = self.delivery.message if self.delivery.message is not None else self._message
        # the delivery's own message is configuration, anything else came with the notify call
        from_caller: bool = self.delivery.message is None
        if self.delivery.supported_features & TransportFeature.SPOKEN:
            if self.spoken_message is not None:
                from_caller = self._spoken_from_caller
            msg = self._spoken_message(msg)

        if msg and self.context and (self.context.caller_templates or not from_caller) and is_template_string(msg):
            try:
                context_vars = (
                    cast("dict[str,Any]", self.condition_variables.as_dict()) if self.condition_variables else {}
                )
                template = self.context.hass_api.template(msg)
                msg = template.async_render(variables=context_vars)
            except Exception as e:
                _LOGGER.warning(
                    "SUPERNOTIFY Rendering delivery message template for %s failed: %s", self.delivery_name, e
                )

        message_usage: str = str(self.delivery.option_str(OPTION_MESSAGE_USAGE))
        if message_usage.upper() == MessageOnlyPolicy.USE_TITLE:
            title = self._compute_title(ignore_usage=True)
            if title:
                msg = title
        elif message_usage.upper() == MessageOnlyPolicy.COMBINE_TITLE:
            title = self._compute_title(ignore_usage=True)
            if title:
                msg = f"{title} {msg}" if msg else title
        elif not msg and message_usage.upper() != MessageOnlyPolicy.MESSAGE_ONLY and self._message_carries_title():
            msg = self._compute_title(ignore_usage=True)

        msg = self._render_scenario_templates(msg, "message_template", "notification_message")
        if (
            self.delivery.option_bool(OPTION_SIMPLIFY_TEXT) is True
            or self.delivery.option_bool(OPTION_STRIP_URLS) is True
        ):
            msg = self.delivery.transport.simplify(msg, strip_urls=self.delivery.option_bool(OPTION_STRIP_URLS))

        if msg is None:  # keep mypy happy
            return None
        return str(msg)

    def _render_scenario_templates(self, original: str | None, template_field: str, matching_ctx: str) -> str | None:
        """Apply templating to a field, like message or title"""
        rendered = original if original is not None else ""
        delivery_configs: list[DeliveryCustomization] = list(
            filter(
                None, (scenario.delivery_config(self.delivery.name) for scenario in self._enabled_scenarios.values())
            )
        )
        template_formats: list[str] = [
            dc.data_value(template_field)
            for dc in delivery_configs
            if dc is not None and dc.data_value(template_field) is not None
        ]
        if template_formats and self.context:
            if self.condition_variables:
                context_vars: dict[str, Any] = cast("dict[str,Any]", self.condition_variables.as_dict())
            else:
                context_vars = {}
            for template_format in template_formats:
                context_vars[matching_ctx] = rendered
                try:
                    template = self.context.hass_api.template(template_format)
                    rendered = template.async_render(variables=context_vars)
                except TemplateError as e:
                    self.error_count += 1
                    _LOGGER.warning(
                        "SUPERNOTIFY Rendering template %s for %s failed: %s", template_field, self.delivery.name, e
                    )
            return rendered
        return original

    # DupeCheckable implementation

    def tracked(self) -> tuple[str, int, str] | None:
        return (self.delivery.name, self.target.hash_resolved(), self.tracker) if self.tracker else None

    def hash(self) -> int:
        """Alpha hash to reduce noise from messages with timestamps or incrementing counts"""

        def alphaize(v: str | None) -> str | None:
            return v.translate(HASH_PREP_TRANSLATION_TABLE) if v else v

        message: str | None
        if self.delivery.supported_features & TransportFeature.SPOKEN:
            message = self._spoken_message(self._message)
        else:
            message = self._message
        media = self.media or {}
        camera_entity_id = media.get(ATTR_MEDIA_CAMERA_ENTITY_ID)
        # snapshot_url is excluded: Frigate mints a unique thumbnail per detection even for
        # the same ongoing scene, so including it defeats dupe detection for snapshot-only alerts
        media_url = media.get(ATTR_MEDIA_CLIP_URL)
        return hash((
            alphaize(message),
            alphaize(self.delivery.name),
            self.target.hash_resolved(),
            alphaize(self._title),
            camera_entity_id,
            media_url,
        ))

    def content_key(self) -> str:
        """What this envelope would actually make the transport do - the transport, its action, the
        resolved targets, and the exact text, data and media - but not which delivery it came from.
        Two envelopes with the same key are the same delivery to the person receiving it, so a
        fallback doesn't repeat what another delivery already sent.

        A short blake2b digest rather than the built-in ``hash()``, so the key stays the same across
        restarts and could be used in an id"""
        media = self.media or {}
        content: str = json.dumps(
            [
                self.delivery.transport.name,
                self.delivery.action,
                self.target.hash_resolved(),
                self._message,
                self._title,
                self.message_html,
                self.spoken_message,
                self.data,
                {k: media.get(k) for k in sorted(media)},
            ],
            sort_keys=True,
            default=str,
        )
        return hashlib.blake2b(content.encode(), digest_size=8).hexdigest()

    def _is_data_template(self, key: str, value: Any) -> bool:  # ruff: ignore[any-type]
        """Whether this `data` value is a template to render - one given in the notify call only where
        `caller_templates` is on, since its text may have come from outside Home Assistant, and an
        automation has already rendered any template of its own"""
        if not isinstance(value, str) or "{{" not in value:
            return False
        return self.context is None or self.context.caller_templates or key not in self._caller_data_keys

    def _render_data_templates(self, data: dict[str, Any]) -> dict[str, Any]:
        """Render Jinja2 templates in delivery `data` before the transport call.

        Scenario or delivery-level overrides can set `data` values as Jinja2
        template strings (see `_resolve_data_templates` for the archive/
        diagnostics equivalent). Unlike that method, this returns a plain
        resolved dict with no `<key>_template` breadcrumbs, so it is safe to
        pass straight through to a transport's underlying HA service call.
        """
        if not data or not self.context:
            return data
        context_vars = cast("dict[str, Any]", self.condition_variables.as_dict()) if self.condition_variables else {}
        rendered: dict[str, Any] = {}
        for key, value in data.items():
            if key in self._SCENARIO_TEMPLATE_DIRECTIVE_KEYS:
                # message_template/title_template are directives consumed by
                # _render_scenario_templates() with its own chained render
                # context, not literal data values - rendering them here
                # would use the wrong (stale) context and produce unused junk.
                rendered[key] = value
            elif self._is_data_template(key, value):
                try:
                    rendered[key] = self.context.hass_api.template(value).async_render(variables=context_vars)
                except Exception as e:
                    _LOGGER.warning(
                        "SUPERNOTIFY Rendering delivery data template for %s.%s failed: %s", self.delivery_name, key, e
                    )
                    rendered[key] = value
            else:
                rendered[key] = value
        return rendered

    def _resolve_data_templates(self, data: dict[str, Any]) -> dict[str, Any]:
        """Resolve Jinja2 templates in data dict for archive readability.

        Returns a copy of data with template strings replaced by their
        resolved values. Raw template string is preserved alongside as
        <key>_template for debugging. Non-template values are unchanged.
        """
        if not data or not self.context:
            return data
        resolved: dict[str, Any] = {}
        context_vars = cast("dict[str, Any]", self.condition_variables.as_dict()) if self.condition_variables else {}
        for key, value in data.items():
            if self._is_data_template(key, value):
                try:
                    rendered = self.context.hass_api.template(value).async_render(variables=context_vars)
                    resolved[key] = rendered
                    resolved[f"{key}_template"] = value
                except Exception as e:
                    _LOGGER.debug("SUPERNOTIFY Could not resolve template for %s in %s: %s", key, self.delivery_name, e)
                    resolved[key] = value
            else:
                resolved[key] = value
        return resolved
