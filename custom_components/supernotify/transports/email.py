from __future__ import annotations

import datetime as dt
import email.utils
import html as html_lib
import logging
import mimetypes
import os.path
import re
import smtplib
import time
from contextlib import suppress
from email.mime.application import MIMEApplication
from email.mime.image import MIMEImage
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from traceback import format_exception
from typing import TYPE_CHECKING, Any, ClassVar, TypedDict

import aiofiles
import aiofiles.os
from anyio import Path
from homeassistant.components.notify.const import ATTR_DATA, ATTR_MESSAGE, ATTR_TARGET, ATTR_TITLE
from homeassistant.const import (
    ATTR_ENTITY_ID,
    CONF_HOST,
    CONF_PASSWORD,
    CONF_PORT,
    CONF_SENDER,
    CONF_TIMEOUT,
    CONF_USERNAME,
    CONF_VERIFY_SSL,
)
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.template import Template, TemplateError
from homeassistant.util import dt as dt_util
from homeassistant.util.ssl import create_client_context

import custom_components.supernotify
from custom_components.supernotify import const
from custom_components.supernotify.common import CallRecord, ensure_list
from custom_components.supernotify.compat import vol
from custom_components.supernotify.const import (
    ATTR_ACTION_URL,
    ATTR_ACTION_URL_TITLE,
    ATTR_EMAIL,
    ATTR_MEDIA,
    ATTR_MEDIA_CAMERA_ENTITY_ID,
    ATTR_MEDIA_CROP,
    ATTR_MEDIA_DESC,
    ATTR_MEDIA_SNAPSHOT_URL,
    CONF_CONNECTION,
    CONF_DELIVERY_DEFAULTS,
    CONF_ENCRYPTION,
    CONF_OPTIONS,
    CONF_TEMPLATE,
    TRANSPORT_EMAIL,
)
from custom_components.supernotify.model import (
    DebugTrace,
    MessageOnlyPolicy,
    SuppressionReason,
    TransportConfig,
    TransportFeature,
)
from custom_components.supernotify.options import (
    DATA_KEYS_SELECT_OPTION,
    MEDIA_OPTIONS,
    OPTION_DATA_KEYS_SELECT,
    OPTION_JPEG,
    OPTION_MESSAGE_USAGE,
    OPTION_PNG,
    OPTION_SIMPLIFY_TEXT,
    OPTION_STRIP_URLS,
    DeliveryOption,
)
from custom_components.supernotify.target import TargetEntityCategory
from custom_components.supernotify.transport import Transport

if TYPE_CHECKING:
    from ssl import SSLContext

    from homeassistant.helpers.typing import ConfigType

    from custom_components.supernotify.context import Context
    from custom_components.supernotify.envelope import Envelope
    from custom_components.supernotify.hass_api import HomeAssistantAPI
    from custom_components.supernotify.media_grab import ExtraImage

# RE_VALID_EMAIL = (
#    r"^[a-zA-Z0-9.+/=?^_-]+@[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?(?:\.[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?)+$"
# ) re-consider if needed or remove
OPTION_PREHEADER_BLANK = "preheader_blank"
OPTION_PREHEADER_LENGTH = "preheader_length"
OPTION_STRICT_TEMPLATE = "strict_template"
OPTION_SENDER = "sender"
OPTION_SENDER_NAME = "sender_name"
OPTION_DEFAULT_TITLE = "default_title"
OPTION_MODE = "mode"
EMAIL_OPTION_MODE_DIRECT = "direct"
EMAIL_OPTION_MODE_HA_SMTP = "ha_smtp"

DEFAULT_SMTP_PORT = 587
DEFAULT_SMTP_ENCRYPTION = "starttls"
DEFAULT_SMTP_TIMEOUT = 5
NULL_RETURN_PATH = "<>"

# Keys used in the HA core smtp integration's config entry data, for reuse when no
# connection is configured here. "server" is smtp-specific; the rest match generic
# homeassistant.const keys already imported above.
HA_SMTP_DOMAIN = "smtp"
# the custom Email Notifier integration (microteq/email_notifier and its forks), a UI-configured
# SMTP alternative whose config entry uses the same keys as Home Assistant's smtp integration
EMAIL_NOTIFIER_DOMAIN = "email_notifier"
SMTP_SEND_MESSAGE = "send_message"
# Duplicates of the constants in `homeassistant.components.smtp.const`, to be kept aligned with it,
# since importing from there loads the smtp integration and so needs its `aiosmtplib` requirement,
# which is only installed where the smtp integration is in use
CONF_SERVER = "server"
CONF_SENDER_NAME = "sender_name"
ATTR_ATTACHMENTS = "attachments"
ATTR_MEDIA_SOURCE = "media_source"
ATTR_FILENAME = "filename"
ATTR_CONTENT_ID = "content_id"
ATTR_PRIORITY = "priority"

# smtp.send_message's priority, which it sends only as X-Priority
SMTP_PRIORITY_MAP: dict[str, str] = {
    const.PRIORITY_CRITICAL: "highest",
    const.PRIORITY_HIGH: "high",
    const.PRIORITY_MEDIUM: "normal",
    const.PRIORITY_LOW: "low",
    const.PRIORITY_MINIMUM: "lowest",
}

IMPORTANCE_HEADER_MAP: dict[str, str] = {
    const.PRIORITY_CRITICAL: "high",
    const.PRIORITY_HIGH: "high",
    const.PRIORITY_MEDIUM: "normal",
    const.PRIORITY_LOW: "low",
    const.PRIORITY_MINIMUM: "low",
}
PRIORITY_HEADER_MAP: dict[str, str] = {
    const.PRIORITY_CRITICAL: "urgent",
    const.PRIORITY_HIGH: "urgent",
    const.PRIORITY_MEDIUM: "normal",
    const.PRIORITY_LOW: "non-urgent",
    const.PRIORITY_MINIMUM: "non-urgent",
}
X_MSMAIL_PRIORITY_HEADER_MAP: dict[str, str] = {
    const.PRIORITY_CRITICAL: "High",
    const.PRIORITY_HIGH: "High",
    const.PRIORITY_MEDIUM: "Normal",
    const.PRIORITY_LOW: "Low",
    const.PRIORITY_MINIMUM: "Low",
}
X_PRIORITY_HEADER_MAP: dict[str, str] = {
    const.PRIORITY_CRITICAL: "1",
    const.PRIORITY_HIGH: "2",
    const.PRIORITY_MEDIUM: "3",
    const.PRIORITY_LOW: "4",
    const.PRIORITY_MINIMUM: "5",
}

_LOGGER = logging.getLogger(__name__)

# what a `footer` can refer to as `{e.<field>}`
FOOTER_FIELDS: frozenset[str] = frozenset({"delivery_name", "notification_id", "id", "priority", "title", "message"})
FOOTER_FIELD = re.compile(r"\{e\.(\w+)\}")


class AlertServer(TypedDict):
    name: str
    internal_url: str
    external_url: str
    language: str


class AlertImage(TypedDict):
    url: str
    desc: str


class Alert(TypedDict):
    message: str | None
    title: str | None
    preheader: str | None
    priority: str
    envelope: Envelope
    action_url: str | None
    action_url_title: str | None
    subheading: str
    server: AlertServer
    preformatted_html: str | None
    img: AlertImage | None
    # the images of the `media` items after the first, attached after the notification's own image
    extra_images: list[AlertImage]


def smtp_recipients(hass_api: HomeAssistantAPI) -> dict[str, str]:
    """E-mail address of each recipient set up in Home Assistant's SMTP integration, to its notify entity"""
    recipients: dict[str, str] = {}
    for entry, entities in hass_api.config_entry_entities(HA_SMTP_DOMAIN, "notify"):
        for subentry in entry.subentries.values():
            # the smtp integration gives each recipient's notify entity the unique id `<entry id>_<address>`
            if subentry.unique_id and (entity_id := entities.get(f"{entry.entry_id}_{subentry.unique_id}")):
                recipients[subentry.unique_id] = entity_id
    return recipients


class EmailTransport(Transport):
    name = TRANSPORT_EMAIL
    uses_connection = True
    declared_options: ClassVar[list[DeliveryOption]] = [
        *MEDIA_OPTIONS,
        DeliveryOption(
            OPTION_STRICT_TEMPLATE,
            "Fail template if Jinja2 issues found when true, render anyway if false",
            value_type=cv.boolean,
        ),
        DeliveryOption(OPTION_PREHEADER_BLANK, "HTML code used to pack the pre-header with blanks for HTML email"),
        DeliveryOption(
            OPTION_PREHEADER_LENGTH,
            "Minimum size to pack the pre-header with blanks for HTML email",
            value_type=int,
        ),
        DeliveryOption(
            OPTION_MODE,
            "Set to direct to send over a direct SMTP connection instead of an action call",
            value_type=vol.In({
                EMAIL_OPTION_MODE_DIRECT: "Use the native SMTP transport",
                EMAIL_OPTION_MODE_HA_SMTP: "Use the Home Assistant SMTP integration",
            }),
        ),
        DeliveryOption(OPTION_SENDER, "Sender address used in direct SMTP mode"),
        DeliveryOption(OPTION_SENDER_NAME, "Sender display name used in direct SMTP mode"),
        DeliveryOption(OPTION_DEFAULT_TITLE, "Default email subject if none supplied"),
        DATA_KEYS_SELECT_OPTION,
    ]

    def __init__(self, context: Context, transport_config: ConfigType | None = None) -> None:
        super().__init__(context, transport_config)
        self.default_template_path: Path = Path(
            os.path.join(custom_components.supernotify.__path__[0], "default_templates")
        )
        self.custom_template_path: Path | None = context.custom_template_path
        self.custom_email_template_path: Path | None = None
        self.template_cache: dict[str, str] = {}

        # Connection details for sending via a direct SMTP connection - only used for
        # deliveries with the OPTION_MODE option set to direct, rather than the default of
        # calling an HA notify action, but always read here since a delivery can request
        # direct sending independently of how this transport itself was configured.
        connection: ConfigType = (transport_config or {}).get(CONF_CONNECTION, {})
        self.host: str | None = connection.get(CONF_HOST)
        self.port: int = connection.get(CONF_PORT, DEFAULT_SMTP_PORT)
        self.encryption: str = connection.get(CONF_ENCRYPTION, DEFAULT_SMTP_ENCRYPTION)
        self.username: str | None = connection.get(CONF_USERNAME)
        self.password: str | None = connection.get(CONF_PASSWORD)
        self.timeout: int = connection.get(CONF_TIMEOUT, DEFAULT_SMTP_TIMEOUT)
        self.verify_ssl: bool = connection.get(CONF_VERIFY_SSL, True)
        options: dict[str, Any] = (transport_config or {}).get(CONF_DELIVERY_DEFAULTS, {}).get(CONF_OPTIONS, {})
        self.sender: str | None = options.get(OPTION_SENDER)
        self.sender_name: str | None = options.get(OPTION_SENDER_NAME)
        self.default_title: str | None = options.get(OPTION_DEFAULT_TITLE)
        self.ha_action: str | None = self.hass_api.find_service("notify", "homeassistant.components.smtp.notify")
        if not self.host:
            self._reuse_ha_smtp_connection()
        if self.host and self.port:
            self.local_smtp = True
        else:
            self.local_smtp = False

    def _reuse_ha_smtp_connection(self) -> None:
        """No direct SMTP connection configured here; fall back to a configured HA smtp
        integration entry, if any, or else a custom Email Notifier one."""
        for domain in (HA_SMTP_DOMAIN, EMAIL_NOTIFIER_DOMAIN):
            entry_data = self.hass_api.find_config_entry_data(domain)
            if entry_data:
                break
        else:
            _LOGGER.debug("SUPERNOTIFY No smtp or email_notifier configuration to reuse")
            return
        _LOGGER.info("SUPERNOTIFY Email transport reusing connection from %s integration for direct SMTP sends", domain)
        self.host = entry_data.get(CONF_SERVER)
        self.port = entry_data.get(CONF_PORT, self.port)
        self.encryption = entry_data.get(CONF_ENCRYPTION, self.encryption)
        self.username = entry_data.get(CONF_USERNAME, self.username)
        self.password = entry_data.get(CONF_PASSWORD, self.password)
        self.verify_ssl = entry_data.get(CONF_VERIFY_SSL, self.verify_ssl)
        if not self.sender:
            self.sender = entry_data.get(CONF_SENDER)
        if not self.sender_name:
            self.sender_name = entry_data.get(CONF_SENDER_NAME)

    async def initialize(self) -> None:
        if self.local_smtp and not self.sender:
            # as for Home Assistant's own SMTP integration, there's no sending without a sender
            _LOGGER.warning(
                "SUPERNOTIFY Email connection to %s has no sender, only deliveries with their own will send", self.host
            )
        try:
            if self.custom_template_path is not None:
                if await self.custom_template_path.exists():
                    if await (self.custom_template_path / "email").exists():
                        _LOGGER.debug(
                            "SUPERNOTIFY Using email specific custom templates at %s", self.custom_template_path
                        )
                        self.custom_email_template_path = Path(self.custom_template_path / "email")
                    else:
                        _LOGGER.debug("SUPERNOTIFY Email specific custom templates not configured")
                else:
                    _LOGGER.info(
                        "SUPERNOTIFY Custom email template directory not present at %s", self.custom_template_path
                    )
                    self.custom_template_path = None
            else:
                _LOGGER.info("SUPERNOTIFY Custom email templates not configured")
        except Exception as e:
            _LOGGER.error("SUPERNOTIFY Failed to verify custom template path %s: %s", self.custom_template_path, e)

    def validate_action(self, action: str | None) -> bool:
        """Valid either with an HA notify action, or a usable direct SMTP connection for
        deliveries that set OPTION_MODE to 'direct'."""
        return (
            action is not None
            or self.ha_action is not None
            or self.local_smtp
            or self.hass_api.has_service(HA_SMTP_DOMAIN, SMTP_SEND_MESSAGE)
        )

    def is_viable(self, hass_api: HomeAssistantAPI) -> bool:
        # like validate_action() above, an explicit delivery can supply its own action
        # (or connection details) regardless of whether the native smtp integration or a
        # transport-level host/sender is discoverable - is_viable() can't see delivery-level
        # config, so it can't rule that out; DeliveryRegistry prunes this transport entirely
        # once it's confirmed no delivery (explicit or auto) actually uses it
        return True

    def build_standard_deliveries(self, hass_api: HomeAssistantAPI) -> dict[str, ConfigType]:
        if (
            self.delivery_defaults.options.get(OPTION_MODE, EMAIL_OPTION_MODE_DIRECT) == EMAIL_OPTION_MODE_DIRECT
            and self.local_smtp
            and self.sender
        ) or self.ha_action:
            return {self.name: {}}
        if hass_api.has_service(HA_SMTP_DOMAIN, SMTP_SEND_MESSAGE) and smtp_recipients(hass_api):
            return {self.name: {}}
        return {}

    @property
    def supported_features(self) -> TransportFeature:
        return (
            TransportFeature.MESSAGE
            | TransportFeature.TITLE
            | TransportFeature.ACTIONS
            | TransportFeature.IMAGES
            | TransportFeature.TEMPLATE_FILE
            | TransportFeature.SNAPSHOT_IMAGE
            | TransportFeature.EXTRA_IMAGES
        )

    def extra_attributes(self) -> dict[str, Any]:
        return {
            "cached_templates": list(self.template_cache.keys()),
            "custom_templates": str(self.custom_template_path) if self.custom_template_path else None,
            "custom_email_templates": str(self.custom_email_template_path) if self.custom_email_template_path else None,
        }

    @property
    def default_config(self) -> TransportConfig:
        config = super().default_config
        config.delivery_defaults.options = {
            OPTION_SIMPLIFY_TEXT: False,
            OPTION_STRIP_URLS: False,
            OPTION_MESSAGE_USAGE: MessageOnlyPolicy.STANDARD,
            # use sensible defaults for image attachments
            OPTION_JPEG: {"progressive": "true", "optimize": "true"},
            OPTION_PNG: {"optimize": "true"},
            OPTION_STRICT_TEMPLATE: False,
            OPTION_PREHEADER_BLANK: "&#847;&zwnj;&nbsp;",
            OPTION_PREHEADER_LENGTH: 100,
            OPTION_MODE: EMAIL_OPTION_MODE_DIRECT,  # default to avoiding the e-mail integration, since it will get locked down to notify entities
            OPTION_DATA_KEYS_SELECT: None,
        }
        return config

    @property
    def unique_target_categories(self) -> list[str | TargetEntityCategory]:
        return [ATTR_EMAIL]

    async def deliver(self, envelope: Envelope, debug_trace: DebugTrace | None = None) -> bool:
        # resolved_targets(), not the typed `.email` getter: envelope.target is already
        # scoped to this delivery by Delivery.select_targets(), so this also picks up a
        # `email:`/`{email: ...}`-qualified address that isn't shaped like a validated one
        addresses: list[str] = envelope.target.resolved_targets() if envelope.target else []
        _LOGGER.debug("SUPERNOTIFY notify_email: %s %s", envelope.delivery_name, addresses)

        # what's left of `data` once Supernotify's own keys are taken out is the target integration's own,
        # such as smtp's `html` and `images`, or Google Mail's `cc`
        data: dict[str, Any] = dict(envelope.data or {})
        nested: dict[str, Any] | None = data.pop(ATTR_DATA, None)
        if nested:
            # notify.supernotify needed a `data` inside `data` for the integration's own keys
            _LOGGER.warning(
                "SUPERNOTIFY email %s: give %s directly in `data` or `extra_data`, rather than in a nested `data`",
                envelope.delivery_name,
                ", ".join(nested),
            )
            data = nested | data
        template_name: str | None = data.pop(CONF_TEMPLATE, envelope.delivery.template)
        strict_template: bool = envelope.delivery.options.get(OPTION_STRICT_TEMPLATE, False)
        # `media` is a notification field, also once looked for in `data`
        legacy_media: dict[str, Any] = data.pop(ATTR_MEDIA, None) or {}
        legacy_snapshot_url: str | None = data.pop(ATTR_MEDIA_SNAPSHOT_URL, None)
        snapshot_url: str | None = (
            (envelope.media or {}).get(ATTR_MEDIA_SNAPSHOT_URL)
            or legacy_media.get(ATTR_MEDIA_SNAPSHOT_URL)
            or legacy_snapshot_url
        )
        template_data: dict[str, Any] = {k: data.pop(k) for k in (ATTR_ACTION_URL, ATTR_ACTION_URL_TITLE) if k in data}
        # TODO: centralize in config
        footer_template = data.pop("footer", None)
        footer: str | None = self.render_footer(str(footer_template), envelope) if footer_template else None

        action_data: dict[str, Any] = envelope.core_action_data()

        if len(addresses) > 0:
            action_data[ATTR_TARGET] = addresses
            # default to SMTP platform default recipients if no explicit addresses

        image_path: Path | None = await envelope.grab_image()
        if image_path:
            data["images"] = [*ensure_list(data.get("images")), str(image_path)]
        extra_images: list[ExtraImage] = await envelope.grab_extra_images()
        if extra_images:
            data["images"] = [*ensure_list(data.get("images")), *(str(extra.path) for extra in extra_images)]

        if not template_name and footer and action_data.get(ATTR_MESSAGE):
            action_data[ATTR_MESSAGE] = f"{action_data[ATTR_MESSAGE]}\n\n{footer}"

        # message_html is Supernotify's own for smtp's `html`, which wins when given itself
        if "html" not in data:
            if not template_name:
                if envelope.message_html:
                    html: str = envelope.message_html
                    if not html.rstrip().endswith("</html>"):
                        if image_path:
                            image_name = image_path.name
                            desc: str | None = (envelope.media or {}).get(ATTR_MEDIA_DESC)
                            if snapshot_url:
                                html += f'<div><p><a href="{html_lib.escape(snapshot_url)}">'
                                html += f'<img src="cid:{image_name}"{self._alt(desc)}/></a>'
                                html += f"{self._caption(desc)}</p></div>"
                            else:
                                html += f'<div><p><img src="cid:{image_name}"{self._alt(desc)}>{self._caption(desc)}</p></div>'
                        for extra in extra_images:
                            html += f'<div><p><img src="cid:{extra.path.name}"{self._alt(extra.desc)}>'
                            html += f"{self._caption(extra.desc)}</p></div>"
                    data["html"] = html
            else:
                rendered: str | None = await self.render_template(
                    template_name,
                    envelope,
                    action_data,
                    debug_trace,
                    image_path=image_path,
                    snapshot_url=snapshot_url,
                    extra_images=extra_images,
                    extra_data=template_data,
                    strict_template=strict_template,
                )
                if rendered:
                    data["html"] = rendered
        data = envelope.customize_data(data)
        if data:
            action_data[ATTR_DATA] = data
        return await self._send(envelope, action_data)

    @staticmethod
    def _alt(desc: str | None) -> str:
        """An `alt` attribute for an image's `desc`, if it has one"""
        return f' alt="{html_lib.escape(desc)}"' if desc else ""

    @staticmethod
    def _caption(desc: str | None) -> str:
        """A caption below an image for its `desc`, if it has one"""
        return f"<br/>{html_lib.escape(desc)}" if desc else ""

    async def _send(self, envelope: Envelope, action_data: dict[str, Any]) -> bool:
        """Send the built action_data, either via an HA notify action, or by owning the SMTP
        connection directly - for deliveries with the OPTION_MODE option set, so
        email can be sent to arbitrary addresses without every recipient needing to be
        pre-registered as a notify entity, and isn't limited to whatever a given HA notify
        action exposes."""
        if envelope.delivery.action:
            # explicit action, use that
            return await self.call_action(envelope, action_data=await self._without_missing_images(action_data))
        if (
            envelope.delivery.options.get(OPTION_MODE, EMAIL_OPTION_MODE_DIRECT) == EMAIL_OPTION_MODE_DIRECT
            and self.local_smtp
        ):
            return await self._send_direct_smtp(envelope, action_data)
        return await self._send_ha_smtp(envelope, await self._without_missing_images(action_data))

    async def _without_missing_images(self, action_data: dict[str, Any]) -> dict[str, Any]:
        """Leave out image files that can't be found, as a direct send does, so at least the text gets
        through - Home Assistant's SMTP integration fails the whole email for one from 2026.11"""
        data: dict[str, Any] = action_data.get(ATTR_DATA) or {}
        if not data.get("images"):
            return action_data
        images: list[str] = []
        for image in ensure_list(data["images"]):
            if await aiofiles.os.path.exists(image):
                images.append(image)
            else:
                _LOGGER.warning("SUPERNOTIFY SMTP attachment %s not found, skipping", image)
        data = {k: v for k, v in data.items() if k != "images"}
        if images:
            data["images"] = images
        return {**action_data, ATTR_DATA: data}

    async def _send_ha_smtp(self, envelope: Envelope, action_data: dict[str, Any]) -> bool:
        """Through Home Assistant's SMTP integration - smtp.send_message to the addresses set up there as
        recipients, and its legacy notify action, where there is one, for any others"""
        addresses: list[str] = action_data.get(ATTR_TARGET) or []
        recipients: dict[str, str] = (
            smtp_recipients(self.hass_api) if self.hass_api.has_service(HA_SMTP_DOMAIN, SMTP_SEND_MESSAGE) else {}
        )
        entity_ids: list[str] = [recipients[address] for address in addresses if address in recipients]
        if not entity_ids:
            return await self.call_action(envelope, action_data=action_data, qualified_action=self.ha_action)

        sent: bool = await self.call_action(
            envelope,
            qualified_action=f"{HA_SMTP_DOMAIN}.{SMTP_SEND_MESSAGE}",
            action_data=await self._send_message_data(envelope, action_data),
            target_data={ATTR_ENTITY_ID: entity_ids},
        )
        others: list[str] = [address for address in addresses if address not in recipients]
        if others:
            if self.ha_action:
                sent = (
                    await self.call_action(
                        envelope, action_data={**action_data, ATTR_TARGET: others}, qualified_action=self.ha_action
                    )
                    or sent
                )
            else:
                _LOGGER.warning(
                    "SUPERNOTIFY Not emailing %s for %s, not set up as recipients in the SMTP integration",
                    ", ".join(others),
                    envelope.delivery_name,
                )
        return sent

    async def _send_message_data(self, envelope: Envelope, action_data: dict[str, Any]) -> dict[str, Any]:
        """The fields of smtp.send_message, which takes images as media sources rather than files"""
        call_data: dict[str, Any] = {k: v for k, v in action_data.items() if k in (ATTR_MESSAGE, ATTR_TITLE)}
        call_data.update(action_data.get(ATTR_DATA) or {})
        attachments: list[dict[str, Any]] = ensure_list(call_data.get(ATTR_ATTACHMENTS))
        for image in ensure_list(call_data.pop("images", None)):
            if attachment := self._media_source_attachment(envelope, image):
                attachments.append(attachment)
        if attachments:
            call_data[ATTR_ATTACHMENTS] = attachments
        if envelope.priority in SMTP_PRIORITY_MAP:
            call_data[ATTR_PRIORITY] = SMTP_PRIORITY_MAP[envelope.priority]
        # anything smtp.send_message doesn't take, such as another integration's keys, is left out
        return self.hass_api.coerce_schema(HA_SMTP_DOMAIN, SMTP_SEND_MESSAGE, call_data)

    def _media_source_attachment(self, envelope: Envelope, image: str) -> dict[str, Any] | None:
        """An image file as an attachment from one of Home Assistant's media folders, or else as a
        fresh snapshot of the notification's camera, named as the html refers to it with `cid:`"""
        name: str = os.path.basename(image)
        image_path: str = os.path.abspath(image)
        media_content_id: str | None = None
        for media_dir, root in self.hass_api.media_dirs.items():
            root_path: str = os.path.abspath(root)
            if os.path.commonpath([image_path, root_path]) == root_path:
                media_content_id = f"media-source://media_source/{media_dir}/{os.path.relpath(image_path, root_path)}"
                break
        camera_entity_id: str | None = (envelope.media or {}).get(ATTR_MEDIA_CAMERA_ENTITY_ID)
        if media_content_id is None and camera_entity_id:
            media_content_id = f"media-source://camera/{camera_entity_id}"
        if media_content_id is None:
            _LOGGER.warning(
                "SUPERNOTIFY Leaving %s out of the email, as it's not in one of Home Assistant's media_dirs", image
            )
            return None
        return {
            ATTR_MEDIA_SOURCE: {
                "media_content_id": media_content_id,
                "media_content_type": mimetypes.guess_type(name)[0] or "image/jpeg",
            },
            ATTR_FILENAME: name,
            ATTR_CONTENT_ID: name,
        }

    async def _send_direct_smtp(self, envelope: Envelope, action_data: dict[str, Any]) -> bool:
        addresses: list[str] = action_data.get(ATTR_TARGET) or []
        start_time = time.time()
        timestamp = dt.datetime.now(tz=dt_util.get_default_time_zone())
        sender: str | None = envelope.delivery.options.get(OPTION_SENDER) or self.sender
        if not self.host or not sender:
            _LOGGER.warning(
                "SUPERNOTIFY Skipping direct smtp delivery %s, no sender configured", envelope.delivery.name
            )
            envelope.skipped = 1
            envelope.skip_reason = SuppressionReason.NO_ACTION
            return False
        if not addresses:
            _LOGGER.debug("SUPERNOTIFY Skipping direct smtp delivery %s, no target addresses", envelope.delivery.name)
            envelope.skipped = 1
            envelope.skip_reason = SuppressionReason.NO_TARGET
            return False

        try:
            msg = await self._build_message(
                action_data, addresses, envelope.priority, envelope.id, envelope.delivery.options
            )
            await self.hass_api.create_job(self._send_smtp, msg, addresses, sender)
            envelope.calls.append(
                CallRecord(
                    timestamp,
                    time.time() - start_time,
                    domain="smtp",
                    action="send_message",
                    debug=envelope.delivery.debug,
                    action_data=dict(action_data),
                    target_data={ATTR_TARGET: addresses},
                )
            )
            envelope.delivered = 1
            self.log_delivery_recovered()
            return True
        except Exception as e:
            self.record_error(str(e), method="_send_direct_smtp")
            envelope.failed_calls.append(
                CallRecord(
                    timestamp,
                    time.time() - start_time,
                    domain="smtp",
                    action="send_message",
                    action_data=dict(action_data),
                    target_data={ATTR_TARGET: addresses},
                    exception=str(e),
                )
            )
            self.log_delivery_failure(e, "SUPERNOTIFY Failed to send smtp email for %s", envelope.delivery.name)
            envelope.error_count += 1
            envelope.delivery_error = format_exception(e)
            return False

    async def _build_message(
        self,
        action_data: dict[str, Any],
        addresses: list[str],
        priority: str | None,
        id: str | None,
        options: dict[str, Any] | None = None,
    ) -> MIMEMultipart | MIMEText:
        """`options` are the delivery's own, falling back to the transport's, then those of HA's smtp integration"""
        options = options or {}
        sender: str | None = options.get(OPTION_SENDER) or self.sender
        # as Home Assistant's own SMTP has no default sender name, the home's name is used, as more use than none
        sender_name: str | None = options.get(OPTION_SENDER_NAME) or self.sender_name or self.hass_api.hass_name
        title: str | None = action_data.get(ATTR_TITLE)
        message: str = action_data.get(ATTR_MESSAGE) or ""
        data: dict[str, Any] = action_data.get(ATTR_DATA) or {}
        html: str | None = data.get("html")
        images: list[str] = data.get("images") or []

        msg: MIMEMultipart | MIMEText
        if html or images:
            msg = MIMEMultipart("related")
            alternative = MIMEMultipart("alternative")
            alternative.attach(MIMEText(message, _charset="utf-8"))
            if html:
                alternative.attach(MIMEText(html, "html", _charset="utf-8"))
            msg.attach(alternative)
            for image_path in images:
                attachment = await self._attach_file(image_path)
                if attachment:
                    msg.attach(attachment)
        else:
            msg = MIMEText(message)

        msg["Subject"] = (
            title
            or options.get(OPTION_DEFAULT_TITLE)
            or self.default_title
            or await self.common_string("email_heading")
        )
        msg["To"] = ", ".join(addresses)
        if sender_name or sender:
            msg["From"] = email.utils.formataddr((sender_name or "", sender or ""))
        else:
            msg["From"] = NULL_RETURN_PATH
        msg["X-Mailer"] = "Home Assistant Supernotify"
        msg["Date"] = email.utils.format_datetime(dt_util.now())
        msg["Message-Id"] = email.utils.make_msgid(idstring=id)
        if priority:
            msg["Importance"] = IMPORTANCE_HEADER_MAP.get(priority, "Normal")
            msg["Priority"] = PRIORITY_HEADER_MAP.get(priority, "normal")
            msg["X-Priority"] = X_PRIORITY_HEADER_MAP.get(priority, "3")
            msg["X-MSMail-Priority"] = X_MSMAIL_PRIORITY_HEADER_MAP.get(priority, "Normal")
        return msg

    def _attachable(self, image_path: str) -> bool:
        """Whether a file may be sent out as an attachment - only from Supernotify's own media folder, or
        where Home Assistant allows files to be read from, as its own SMTP integration requires.

        Blocking, since it resolves links, so run as a job."""
        real_path: str = os.path.realpath(image_path)
        media_path: Path | None = self.context.media_storage.media_path
        if media_path is not None:
            root_path: str = os.path.realpath(str(media_path))
            if os.path.commonpath([real_path, root_path]) == root_path:
                return True
        return self.hass_api.is_allowed_path(real_path)

    async def _attach_file(self, image_path: str) -> MIMEImage | MIMEApplication | None:
        if not await self.hass_api.create_job(self._attachable, image_path):
            _LOGGER.warning(
                "SUPERNOTIFY SMTP attachment %s is outside the media path and allowlist_external_dirs, skipping",
                image_path,
            )
            return None
        try:
            async with aiofiles.open(image_path, "rb") as attachment_file:
                file_bytes = await attachment_file.read()
        except OSError:
            _LOGGER.warning("SUPERNOTIFY SMTP attachment %s not found, skipping", image_path)
            return None

        content_id: str = os.path.basename(image_path)
        attachment: MIMEImage | MIMEApplication
        try:
            attachment = MIMEImage(file_bytes)
        except TypeError:
            attachment = MIMEApplication(file_bytes, Name=content_id)
            attachment["Content-Disposition"] = f'attachment; filename="{content_id}"'
        attachment.add_header("Content-ID", f"<{content_id}>")
        return attachment

    def _send_smtp(self, msg: MIMEMultipart | MIMEText, addresses: list[str], sender: str | None = None) -> None:
        if not self.local_smtp or not self.host or not self.port:  # redundant but quietens mypy
            _LOGGER.warning("SUPERNOTIFY Direct SMTP connection not configured")
            return

        ssl_context: SSLContext | None = create_client_context() if self.verify_ssl else None
        client: smtplib.SMTP | smtplib.SMTP_SSL
        if self.encryption == "tls":
            client = smtplib.SMTP_SSL(self.host, self.port, timeout=self.timeout, context=ssl_context)
        else:
            client = smtplib.SMTP(self.host, self.port, timeout=self.timeout)
        try:
            client.ehlo_or_helo_if_needed()
            if self.encryption == "starttls":
                client.starttls(context=ssl_context)
                client.ehlo()
            if self.username and self.password:
                client.login(self.username, self.password)
            client.sendmail(sender or self.sender or NULL_RETURN_PATH, addresses, msg.as_string())
        finally:
            with suppress(smtplib.SMTPException):
                client.quit()

    async def load_template(self, template_name: str) -> str | None:
        if template_name in self.template_cache:
            return self.template_cache[template_name]

        for root_path in (
            self.custom_email_template_path,
            self.custom_template_path,
            self.default_template_path / "email",
            self.default_template_path,
        ):
            if root_path is not None:
                template_path: Path = root_path / template_name
                if await template_path.exists():
                    template: str
                    async with aiofiles.open(template_path) as file:
                        template = await file.read()
                        self.template_cache[template_name] = template
                        return template
        return None

    async def render_template(
        self,
        template_name: str,
        envelope: Envelope,
        action_data: dict[str, Any],
        debug_trace: DebugTrace | None = None,
        image_path: Path | None = None,
        snapshot_url: str | None = None,
        extra_data: dict[str, Any] | None = None,
        strict_template: bool = False,
        extra_images: list[ExtraImage] | None = None,
    ) -> str | None:
        extra_data = extra_data or {}
        alert: Alert

        try:
            title: str | None = action_data.get(ATTR_TITLE)
            message: str | None = action_data.get(ATTR_MESSAGE)
            preheader: str = f"{title or ''}{' ' if title else ''}{message}"
            heading: str = await self.common_string("email_heading")
            preheader = preheader or heading
            alert = Alert(
                message=message,
                title=title,
                # escaped here, since the padding added to it is HTML
                preheader=self.pack_preheader(html_lib.escape(preheader), envelope.delivery.options),
                priority=envelope.priority,
                action_url=extra_data.get(ATTR_ACTION_URL),
                action_url_title=extra_data.get(ATTR_ACTION_URL_TITLE),
                envelope=envelope,
                subheading=heading,
                server=AlertServer(
                    name=self.hass_api.hass_name,
                    internal_url=self.hass_api.internal_url,
                    external_url=self.hass_api.external_url,
                    language=self.hass_api.language,
                ),
                preformatted_html=envelope.message_html,
                img=None,
                extra_images=[
                    AlertImage(url=f"cid:{extra.path.name}", desc=extra.desc or "") for extra in extra_images or []
                ],
            )

            desc: str | None = (envelope.media or {}).get(ATTR_MEDIA_DESC)
            # a cropped image is the attachment, the snapshot_url being all of it
            if snapshot_url and not (image_path and (envelope.media or {}).get(ATTR_MEDIA_CROP)):
                alert["img"] = AlertImage(
                    url=snapshot_url, desc=desc or await self.common_string("email_snapshot_desc")
                )
            elif image_path:
                alert["img"] = AlertImage(url=f"cid:{image_path.name}", desc=desc or image_path.name)

            template_content: str | None = await self.load_template(template_name)

            if template_content is None:
                _LOGGER.error("SUPERNOTIFY No template found for %s", template_name)
                return None

            template_obj: Template = self.context.hass_api.template(template_content)
            template_obj.ensure_valid()

            if debug_trace:
                debug_trace.record_delivery_artefact(envelope.delivery.name, "alert", alert)

            html: str = template_obj.async_render(
                variables={"alert": alert}, parse_result=False, strict=strict_template
            )
            if not html:
                _LOGGER.error("SUPERNOTIFY Empty result from template %s", template_name)
            else:
                return html
        except TemplateError as te:
            _LOGGER.exception("SUPERNOTIFY Failed to render template html mail")
            if debug_trace:
                debug_trace.record_delivery_exception(envelope.delivery.name, "html_template", te)
        except Exception as e:
            _LOGGER.exception("SUPERNOTIFY Failed to generate html mail")
            if debug_trace:
                debug_trace.record_delivery_exception(envelope.delivery.name, "html_template", e)
        return None

    def render_footer(self, footer_template: str, envelope: Envelope) -> str:
        """The footer with each `{e.<field>}` replaced, for the fields in FOOTER_FIELDS only - anything
        else is left as written, rather than formatted against the envelope itself, which let a
        footer read whatever the envelope could reach"""
        return FOOTER_FIELD.sub(
            lambda m: str(getattr(envelope, m[1]) or "") if m[1] in FOOTER_FIELDS else m[0], footer_template
        )

    def pack_preheader(self, preheader: str, options: dict[str, Any]) -> str:
        preheader = preheader or ""
        phchars: str = options.get(OPTION_PREHEADER_BLANK, "")
        phlength: int = options.get(OPTION_PREHEADER_LENGTH, 0)
        if phlength and phchars:
            return f"{preheader}{phchars * (phlength - len(preheader))}"
        return preheader
