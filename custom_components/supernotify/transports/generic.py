from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, ClassVar

from homeassistant.components.notify import DOMAIN as NOTIFY_DOMAIN

# ATTR_VARIABLES from script.const has import issues
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType
from yarl import URL

from custom_components.supernotify.common import ensure_list
from custom_components.supernotify.const import (
    ATTR_ACTION,
    ATTR_ACTION_URL,
    ATTR_ACTIONS,
    ATTR_DATA,
    ATTR_IMAGE,
    ATTR_MEDIA,
    ATTR_MEDIA_CAMERA_ENTITY_ID,
    ATTR_MEDIA_SNAPSHOT_URL,
    ATTR_MESSAGE,
    ATTR_PRIORITY,
    ATTR_TARGET,
    ATTR_TITLE,
    CONF_URI,
    PRIORITY_CRITICAL,
    PRIORITY_HIGH,
    PRIORITY_LOW,
    PRIORITY_MEDIUM,
    PRIORITY_MINIMUM,
    PRIORITY_VALUES,
    TRANSPORT_GENERIC,
)
from custom_components.supernotify.media_grab import select_avail_camera
from custom_components.supernotify.model import (
    DataFilter,
    DebugTrace,
    MessageOnlyPolicy,
    SuppressionReason,
    Target,
    TargetRequired,
    TransportConfig,
    TransportFeature,
)
from custom_components.supernotify.options import (
    DATA_KEYS_SELECT_OPTION,
    OPTION_DATA_KEYS_SELECT,
    OPTION_MESSAGE_USAGE,
    OPTION_SIMPLIFY_TEXT,
    OPTION_STRIP_URLS,
    OPTION_TARGET_CATEGORIES,
    DeliveryOption,
)
from custom_components.supernotify.transport import (
    Transport,
)

if TYPE_CHECKING:
    from custom_components.supernotify.context import Context
    from custom_components.supernotify.delivery import Delivery
    from custom_components.supernotify.envelope import Envelope
    from custom_components.supernotify.hass_api import HomeAssistantAPI

_LOGGER = logging.getLogger(__name__)

OPTION_RAW = "raw"
ATTR_MEDIA_PLAYER_ENTITY_ID = "media_player_entity_id"  # as in tts transport
# actions, or whole domains, handled here that now have their own transport, mapped to that transport
# (tts by domain, since the legacy `tts.<platform>_say` actions can have any name)
DEPRECATED_ACTIONS: dict[str, str] = {"mqtt.publish": "mqtt", "ntfy.publish": "ntfy", "tts": "tts"}
OPTION_GENERIC_DOMAIN_STYLE = "handle_as_domain"
OPTION_ACTION_EVENT = "action_event"
# HASS.Agent, https://www.hass-agent.io, whose notify actions are named after each PC, so only known by `handle_as_domain`
HASS_AGENT = "hass_agent"
HASS_AGENT_ACTION_EVENT = "hass_agent_notifications"
HASS_AGENT_ACTION_FIELDS = (ATTR_ACTION, ATTR_TITLE, CONF_URI)
HASS_AGENT_MAX_BUTTONS = 5  # with any more, Windows won't show the notification at all
# Herald, https://github.com/iwinties/herald, which shows cards over whatever is playing on a TV
HERALD = "herald"
ATTR_HERALD_VIDEO = "video"
ATTR_HERALD_ID = "id"
# what each kind of action can be sent, where it isn't the transport's usual message and title
DOMAIN_FEATURES: dict[str, TransportFeature] = {
    HASS_AGENT: TransportFeature.MESSAGE | TransportFeature.TITLE | TransportFeature.ACTIONS,
    "input_text": TransportFeature.MESSAGE,
    "light": TransportFeature(0),
    "mqtt": TransportFeature.MESSAGE,
    "notify_events": TransportFeature.MESSAGE | TransportFeature.TITLE | TransportFeature.IMAGES,
    "ntfy": TransportFeature.MESSAGE | TransportFeature.TITLE | TransportFeature.IMAGES,
    "rest_command": TransportFeature(0),
    "siren": TransportFeature.SOUND,
    "switch": TransportFeature(0),
    "tts": TransportFeature.MESSAGE | TransportFeature.SPOKEN,
}


class GenericTransport(Transport):
    """Call any service, including non-notify ones, like switch.turn_on or a rest_command"""

    name = TRANSPORT_GENERIC
    action_configured = True
    any_target = True
    declared_options: ClassVar[list[DeliveryOption]] = [
        DeliveryOption(
            OPTION_RAW, "Don't apply domain specific data handling and pruning rules", value_type=cv.boolean
        ),
        DeliveryOption(OPTION_GENERIC_DOMAIN_STYLE, "Treat the action call in the same way as a known domain"),
        DeliveryOption(
            OPTION_ACTION_EVENT,
            "Event type fired when an action button is pressed, to listen for snoozes",
            examples=["hass_agent_notifications"],
        ),
        DATA_KEYS_SELECT_OPTION,
    ]

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)

    @property
    def supported_features(self) -> TransportFeature:
        return TransportFeature.MESSAGE | TransportFeature.TITLE

    def replaces_tracked(self, delivery: Delivery) -> bool:
        """Only Herald's cards, which `deliver()` gives an id from the tracker, other than in raw mode"""
        if delivery.options.get(OPTION_RAW):
            return False
        domain: str = (delivery.action or "").partition(".")[0]
        return (delivery.options.get(OPTION_GENERIC_DOMAIN_STYLE) or domain) == HERALD

    def clears_tracked(self, delivery: Delivery) -> bool:
        return self.replaces_tracked(delivery) and (delivery.action or "").endswith(".clear_card")

    def features_for(self, action: str | None, options: dict[str, Any]) -> TransportFeature:
        if options.get(OPTION_RAW):
            # everything is passed on, whatever the domain
            return self.supported_features
        domain: str = options.get(OPTION_GENERIC_DOMAIN_STYLE) or (action or "").partition(".")[0]
        return DOMAIN_FEATURES.get(domain, self.supported_features)

    def action_event(self, options: dict[str, Any]) -> str | None:
        default: str | None = (
            HASS_AGENT_ACTION_EVENT if options.get(OPTION_GENERIC_DOMAIN_STYLE) == HASS_AGENT else None
        )
        return options.get(OPTION_ACTION_EVENT) or default

    @property
    def default_config(self) -> TransportConfig:
        config = super().default_config
        # bring-your-own-categories: a delivery's own OPTION_TARGET_CATEGORIES is what it
        # actually targets, invisible at the transport level, so this can't be inferred -
        # one of the few transports where this needs to stay an explicit override
        config.delivery_defaults.target_required = TargetRequired.OPTIONAL
        config.delivery_defaults.options = {
            OPTION_SIMPLIFY_TEXT: False,
            OPTION_STRIP_URLS: False,
            OPTION_RAW: False,
            OPTION_MESSAGE_USAGE: MessageOnlyPolicy.STANDARD,
            OPTION_DATA_KEYS_SELECT: None,
            OPTION_GENERIC_DOMAIN_STYLE: None,
            OPTION_ACTION_EVENT: None,
        }
        return config

    def validate_action(self, action: str | None) -> bool:
        domain, _, service = (action or "").partition(".")
        if domain and service:
            replacement: str | None = DEPRECATED_ACTIONS.get(action or "") or DEPRECATED_ACTIONS.get(domain)
            if replacement:
                _LOGGER.warning(
                    "SUPERNOTIFY Deprecated use of %s with the generic transport - use the %s transport",
                    action,
                    replacement,
                )
                self.hass_api.raise_issue(
                    f"generic_{domain}_{service}_deprecated",
                    issue_key="generic_action_deprecated",
                    issue_map={"action": action or "", "transport": replacement},
                    learn_more_url=f"https://supernotify.rhizomatics.org.uk/transports/{replacement}/",
                )
            return True
        _LOGGER.warning("SUPERNOTIFY Generic transport must have a qualified action name, e.g. notify.foo")
        return False

    def is_viable(self, hass_api: HomeAssistantAPI) -> bool:
        # entirely delivery-driven (bring-your-own-action) - there's no transport-level
        # prerequisite to check. A transport-level default action still gates whether
        # build_standard_deliveries() below produces something usable; if not,
        # DeliveryRegistry prunes this transport entirely once it's confirmed no delivery
        # (explicit or auto) uses it
        return True

    def build_standard_deliveries(self, hass_api: HomeAssistantAPI) -> dict[str, ConfigType]:
        # with no default action configured, there's nothing to auto-generate a delivery
        # from - validate_action()/Delivery.initialize() reject it before it's ever used
        action = self.delivery_defaults.action
        if action is None or "." not in action:
            return {}
        return {self.name: {}}

    async def deliver(self, envelope: Envelope, debug_trace: DebugTrace | None = None) -> bool:
        # inputs - copied, since some domains rework it, and the envelope's own is archived
        data: dict[str, Any] = dict(envelope.data or {})
        core_action_data: dict[str, Any] = envelope.core_action_data(force_message=False)
        raw_mode: bool = envelope.delivery.options.get(OPTION_RAW, False)
        qualified_action: str | None = envelope.delivery.action
        split_action = (
            qualified_action.split(".", 1) if qualified_action and "." in qualified_action else [None, qualified_action]
        )
        domain: str | None = split_action[0]
        service: str | None = split_action[1]

        equiv_domain: str | None = domain
        if envelope.delivery.options.get(OPTION_GENERIC_DOMAIN_STYLE):
            equiv_domain = envelope.delivery.options.get(OPTION_GENERIC_DOMAIN_STYLE)
            _LOGGER.debug("SUPERNOTIFY Handling %s generic message as if it was %s", domain, equiv_domain)
        # entities of the action's own domain, plus those of the domain it's handled as
        entity_ids: list[str] = envelope.target.domain_entity_ids(domain)
        if equiv_domain != domain:
            entity_ids += envelope.target.domain_entity_ids(equiv_domain)

        # outputs
        action_data: dict[str, Any] = {}
        target_data: dict[str, Any] | None = None
        build_targets: bool = False
        prune_data: bool = True
        mini_envelopes: list[MiniEnvelope] = []  # only used for script and ntfy

        if raw_mode:
            action_data = core_action_data
            action_data.update(data)
            build_targets = True
        elif equiv_domain in ("notify", HASS_AGENT):
            action_data = core_action_data
            if qualified_action == "notify.send_message":
                # amongst the wild west of notifty handling, at least care for the modern core one
                action_data = core_action_data
                target_data = {ATTR_ENTITY_ID: envelope.target.domain_entity_ids(domain)}
                prune_data = False
            else:
                action_data = core_action_data
                action_data[ATTR_DATA] = data
                image_url: str | None = await self._image_url(envelope)
                if image_url:
                    data.setdefault(ATTR_IMAGE, image_url)
                given_actions: list[Any] = ensure_list(data.get(ATTR_ACTIONS))
                buttons: list[dict[str, Any]] = envelope.buttons(given=given_actions)
                if equiv_domain == HASS_AGENT:
                    buttons = hass_agent_buttons(buttons, HASS_AGENT_MAX_BUTTONS - len(given_actions))
                if buttons:
                    data[ATTR_ACTIONS] = [*given_actions, *buttons]
                build_targets = True
        elif equiv_domain == "input_text":
            target_data = {ATTR_ENTITY_ID: entity_ids}
            if "value" in data:
                action_data = {"value": data["value"]}
            else:
                action_data = {"value": core_action_data[ATTR_MESSAGE]}
        elif equiv_domain == "switch":
            target_data = {ATTR_ENTITY_ID: entity_ids}
        elif equiv_domain == "mqtt":
            action_data = data
            if "payload" not in action_data:
                action_data["payload"] = envelope.message
        elif equiv_domain == "tts":
            action_data = core_action_data
            action_data.update(data)
            media_players: list[str] = envelope.target.domain_entity_ids("media_player")
            if service == "speak":
                # tts entity as target, media players as data
                target_data = {ATTR_ENTITY_ID: entity_ids}
                if media_players and ATTR_MEDIA_PLAYER_ENTITY_ID not in action_data:
                    action_data[ATTR_MEDIA_PLAYER_ENTITY_ID] = (
                        media_players[0] if len(media_players) == 1 else media_players
                    )
            else:
                # legacy `<platform>_say` actions, targeting the media players directly
                target_data = {ATTR_ENTITY_ID: media_players}
        elif equiv_domain == "notify_events":
            mini_envelopes.extend(
                notify_events(
                    envelope.message, envelope.title, core_action_data, data, envelope.delivery, envelope.priority
                )
            )
        elif qualified_action == "ntfy.publish":
            mini_envelopes.extend(
                ntfy(core_action_data, data, envelope.target, envelope.delivery, envelope.priority, self.hass_api)
            )
        elif equiv_domain in ("siren", "light"):
            target_data = {ATTR_ENTITY_ID: entity_ids}
            action_data = data
        elif equiv_domain == "rest_command":
            action_data = data
        elif equiv_domain == "script":
            mini_envelopes.extend(
                script(qualified_action, core_action_data, data, envelope.target, envelope.delivery, self.hass_api)
            )
        else:
            action_data = core_action_data
            action_data.update(data)
            if equiv_domain == HERALD:
                if ATTR_HERALD_VIDEO not in data:
                    action_data.update(herald_video(envelope, self.context))
                # clearing cards takes only one way to choose them
                chosen: bool = service == "clear_card" and ("category" in data or "all" in data)
                if envelope.tracker and ATTR_HERALD_ID not in data and not chosen:
                    action_data[ATTR_HERALD_ID] = envelope.tracker
            build_targets = True

        if mini_envelopes:
            mini_envelopes = [m for m in mini_envelopes if not _missing_entities(m.target_data)]
            if not mini_envelopes:
                return self._skip_no_target(envelope, qualified_action)
            results: list[bool] = [
                await self.call_action(
                    envelope,
                    qualified_action,
                    action_data=mini_envelope.action_data,
                    target_data=mini_envelope.target_data,
                )
                for mini_envelope in mini_envelopes
            ]
            return all(results)

        if _missing_entities(target_data):
            return self._skip_no_target(envelope, qualified_action)

        # a recipient's device only chooses this delivery, and means nothing to its action
        own_devices: set[str] = self.context.people_registry.devices_notified_by(envelope.delivery.name)
        if build_targets:
            all_targets: list[str] = []
            if OPTION_TARGET_CATEGORIES in envelope.delivery.options:
                for category in ensure_list(envelope.delivery.options.get(OPTION_TARGET_CATEGORIES, [])):
                    all_targets.extend(envelope.target.for_category(category))
            else:
                all_targets = [t for t in envelope.target.resolved_targets() if t not in own_devices]
            if len(all_targets) == 1:
                action_data[ATTR_TARGET] = all_targets[0]
            elif len(all_targets) >= 1:
                action_data[ATTR_TARGET] = all_targets

        if prune_data and action_data:
            action_data = envelope.customize_data(action_data)
        if not raw_mode and domain and service:
            # use the service schema to remove unsupported fields or force type
            action_data = self.context.hass_api.coerce_schema(domain, service, action_data)

        return await self.call_action(
            envelope,
            qualified_action,
            action_data=action_data,
            target_data=target_data,
            implied_target=not own_devices.isdisjoint(envelope.target.device_ids),
        )

    async def _image_url(self, envelope: Envelope) -> str | None:
        """The notification's image, for a delivery with images, or camera snapshots, switched on"""
        features: TransportFeature = envelope.delivery.supported_features
        if not features & (TransportFeature.IMAGES | TransportFeature.SNAPSHOT_IMAGE):
            return None
        return await self.image_url(envelope, grab=bool(features & TransportFeature.SNAPSHOT_IMAGE))

    def _skip_no_target(self, envelope: Envelope, qualified_action: str | None) -> bool:
        _LOGGER.debug(
            "SUPERNOTIFY Skipping %s call to %s, no matching entity targets", envelope.delivery.name, qualified_action
        )
        envelope.skipped = 1
        envelope.skip_reason = SuppressionReason.NO_TARGET
        return False


def _missing_entities(target_data: dict[str, Any] | None) -> bool:
    """An entity-targeted call, with no entities - which Home Assistant would quietly do nothing with"""
    return target_data is not None and ATTR_ENTITY_ID in target_data and not target_data[ATTR_ENTITY_ID]


@dataclass
class MiniEnvelope:
    action_data: dict[str, Any] = field(default_factory=dict)
    target_data: dict[str, Any] | None = None


def hass_agent_buttons(buttons: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    """Only the fields HASS.Agent has for an action, and no more buttons than Windows takes"""
    if len(buttons) > limit:
        _LOGGER.warning(
            "SUPERNOTIFY HASS.Agent notification has more than %s actions, leaving out the rest", HASS_AGENT_MAX_BUTTONS
        )
    return [{k: v for k, v in b.items() if k in HASS_AGENT_ACTION_FIELDS} for b in buttons[: max(limit, 0)]]


def herald_video(envelope: Envelope, context: Context) -> dict[str, Any]:
    """The notification's camera as live video, for a delivery with the `live_video` feature switched on"""
    camera: str | None = (envelope.media or {}).get(ATTR_MEDIA_CAMERA_ENTITY_ID)
    if not envelope.delivery.supported_features & TransportFeature.LIVE_VIDEO:
        return {}
    if camera:
        camera = select_avail_camera(context.hass_api, context.cameras, camera)
    if not camera or not camera.startswith("camera.") or context.hass_api.get_state(camera) is None:
        # an image entity has no video, and a camera with no state can't be opened, so send only the message
        return {}
    return {ATTR_HERALD_VIDEO: {"camera": camera}}


def script(
    qualified_action: str | None,
    core_action_data: dict[str, Any],
    data: dict[str, Any],
    target: Target,
    delivery: Delivery,
    hass_api: HomeAssistantAPI,
) -> list[MiniEnvelope]:
    """Customize `data` for script integration"""
    results: list[MiniEnvelope] = []
    if qualified_action in ("script.turn_on", "script.turn_off"):
        action_data = {}
        action_data["variables"] = core_action_data
        if "variables" in data:
            action_data["variables"].update(data.pop("variables"))
        action_data["variables"].update(data)
        action_data = hass_api.coerce_schema("script", qualified_action.replace("script.", ""), action_data)
        results.append(
            MiniEnvelope(action_data=action_data, target_data={ATTR_ENTITY_ID: target.domain_entity_ids("script")})
        )
    else:
        action_data = core_action_data
        action_data.update(data)
        results.append(MiniEnvelope(action_data=action_data))

    return results


def ntfy(
    core_action_data: dict[str, Any],
    data: dict[str, Any],
    target: Target,
    delivery: Delivery,
    priority: str | None,
    hass_api: HomeAssistantAPI,
) -> list[MiniEnvelope]:
    """Customize `data` for ntfy integration

    Deprecated, use the ntfy transport
    """
    results: list[MiniEnvelope] = []
    action_data: dict[str, Any] = dict(core_action_data)
    action_data.update(data)
    action_data = hass_api.coerce_schema("ntfy", "publish", action_data)
    # the schema coerces URLs to objects, which the action itself only accepts as strings
    action_data = {k: str(v) if isinstance(v, URL) else v for k, v in action_data.items()}

    if priority and priority in PRIORITY_VALUES:
        action_data[ATTR_PRIORITY] = PRIORITY_VALUES.get(priority, 3)

    media = action_data.pop(ATTR_MEDIA, {})
    if media and media.get(ATTR_MEDIA_SNAPSHOT_URL) and "attach" not in action_data:
        action_data["attach"] = media.get(ATTR_MEDIA_SNAPSHOT_URL)
    actions = action_data.pop(ATTR_ACTIONS, [])
    if len(actions) > 0:
        first_action = actions[0]
        if first_action.get(ATTR_ACTION_URL) and "click" not in action_data:
            action_data["click"] = first_action.get(ATTR_ACTION_URL)

    rules = delivery.options.get(OPTION_DATA_KEYS_SELECT)
    action_data = DataFilter(rules).apply(action_data)

    if target.email and "email" not in action_data:
        for email in target.email:
            call_data: dict[str, Any] = dict(action_data)
            if len(results) == 1 and len(target.email) == 1:
                results[0].action_data["email"] = email
            else:
                call_data["email"] = email
                results.append(MiniEnvelope(action_data=call_data))
    if target.phone and "call" not in action_data:
        for phone in target.phone:
            call_data = dict(action_data)
            if len(results) == 1 and len(target.phone) == 1:
                results[0].action_data["call"] = phone
            else:
                call_data["call"] = phone
                results.append(MiniEnvelope(action_data=call_data))
    if not results:
        results.append(MiniEnvelope(action_data=dict(action_data)))
    # every publish goes through the ntfy topic entities, including those adding an email or call
    notify_entities = target.domain_entity_ids(NOTIFY_DOMAIN)
    for result in results:
        result.target_data = {ATTR_ENTITY_ID: notify_entities}

    return results


def notify_events(
    message: str | None,
    title: str | None,
    core_action_data: dict[str, Any],
    data: dict[str, Any],
    delivery: Delivery,
    priority: str | None,
) -> list[MiniEnvelope]:
    """Customize `data` for notify_events integration

    This is a vendor notification aggregation service (https://notify.events)
    with an old little used integration in Home Assistant
    """
    results: list[MiniEnvelope] = []
    input_data: dict[str, Any] = dict(core_action_data)
    input_data.update(data)

    action_data: dict[str, Any] = {}
    action_data[ATTR_MESSAGE] = message
    priority_mapping: dict[str, str] = {
        PRIORITY_MINIMUM: "lowest",
        PRIORITY_LOW: "low",
        PRIORITY_MEDIUM: "normal",
        PRIORITY_HIGH: "high",
        PRIORITY_CRITICAL: "highest",
    }
    if title:
        action_data.setdefault(ATTR_DATA, {})
        action_data[ATTR_DATA][ATTR_TITLE] = title

    if ATTR_DATA in input_data:
        # notify_events is schema-less for action
        action_data[ATTR_DATA] = input_data[ATTR_DATA]

    if priority and priority in PRIORITY_VALUES:
        action_data.setdefault(ATTR_DATA, {})
        action_data[ATTR_DATA][ATTR_PRIORITY] = priority_mapping.get(priority)
    elif priority and priority in priority_mapping.values():
        action_data.setdefault(ATTR_DATA, {})
        action_data[ATTR_DATA][ATTR_PRIORITY] = priority

    if "token" in input_data:
        action_data.setdefault(ATTR_DATA, {})
        action_data[ATTR_DATA]["token"] = input_data["token"]
    if "level" in input_data:
        action_data.setdefault(ATTR_DATA, {})
        action_data[ATTR_DATA]["level"] = input_data["level"]

    if input_data.get(ATTR_MEDIA, {}).get(ATTR_MEDIA_SNAPSHOT_URL) and "images" not in input_data:
        action_data.setdefault(ATTR_DATA, {})
        action_data[ATTR_DATA].setdefault("images", [])
        action_data[ATTR_DATA]["images"].append({"url": input_data.get(ATTR_MEDIA, {}).get(ATTR_MEDIA_SNAPSHOT_URL)})

    rules = delivery.options.get(OPTION_DATA_KEYS_SELECT)
    action_data = DataFilter(rules).apply(action_data)
    results.append(MiniEnvelope(action_data=dict(action_data)))

    return results
