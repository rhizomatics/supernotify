"""The Supernotify integration"""

import datetime as dt
import re
from enum import IntFlag, StrEnum, auto
from typing import Any

from homeassistant.const import (
    CONF_ACTION,
    CONF_ALIAS,
    CONF_CONDITION,
    CONF_CONDITIONS,
    CONF_DEBUG,
    CONF_DESCRIPTION,
    CONF_DEVICE_ID,
    CONF_DEVICES,
    CONF_EMAIL,
    CONF_ENABLED,
    CONF_EXCLUDE,
    CONF_HOST,
    CONF_ICON,
    CONF_ID,
    CONF_INCLUDE,
    CONF_NAME,
    CONF_PASSWORD,
    CONF_PORT,
    CONF_TARGET,
    CONF_TIMEOUT,
    CONF_URL,
    CONF_USERNAME,
    CONF_VERIFY_SSL,
)
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.condition import ConditionsChecker
from homeassistant.helpers.template import Template

from custom_components.supernotify import ARCHIVE_DIR, MEDIA_DIR, TEMPLATE_DIR

from .compat import vol
from .echomuse import CONF_ECHOMUSE, ROUTE
from .const import (
    ACTION_LEVEL_ACTION,
    ACTION_LEVEL_NOTIFICATION,
    ATTR_ACTION,
    ATTR_ACTION_GROUPS,
    ATTR_ACTION_URL,
    ATTR_ACTION_URL_TITLE,
    ATTR_ACTIONS,
    ATTR_CUSTOM_TARGET,
    ATTR_DATA,
    ATTR_DEBUG,
    ATTR_DELIVERY,
    ATTR_DELIVERY_CONTROL,
    ATTR_DELIVERY_SELECTION,
    ATTR_DRY_RUN,
    ATTR_DUPE_POLICY_MT,
    ATTR_DUPE_POLICY_MTSLP,
    ATTR_DUPE_POLICY_NONE,
    ATTR_EMAIL,
    ATTR_EXTRA_DATA,
    ATTR_FORCE_RESEND,
    ATTR_INCLUDE_IDLE_DEVICES,
    ATTR_JPEG_OPTS,
    ATTR_MEDIA,
    ATTR_MEDIA_CAMERA_DELAY,
    ATTR_MEDIA_CAMERA_ENTITY_ID,
    ATTR_MEDIA_CAMERA_PTZ_PRESET,
    ATTR_MEDIA_CLIP_URL,
    ATTR_MEDIA_CROP,
    ATTR_MEDIA_DESC,
    ATTR_MEDIA_HELP_URL,
    ATTR_MEDIA_SNAPSHOT_PATH,
    ATTR_MEDIA_SNAPSHOT_URL,
    ATTR_MESSAGE_HTML,
    ATTR_MOBILE_APP_ID,
    ATTR_PERSON_ID,
    ATTR_PHONE,
    ATTR_PNG_OPTS,
    ATTR_PRIORITY,
    ATTR_RECIPIENTS,
    ATTR_REPROCESS,
    ATTR_SCENARIOS_APPLY,
    ATTR_SCENARIOS_CONSTRAIN,
    ATTR_SCENARIOS_REQUIRE,
    ATTR_SOURCE,
    ATTR_SPOKEN_MESSAGE,
    ATTR_TIMESTAMP,
    ATTR_TITLE,
    ATTR_TRACKING,
    CONF_ACTION_GROUP_NAMES,
    CONF_ACTION_GROUPS,
    CONF_ACTION_TEMPLATE,
    CONF_ALT_CAMERA,
    CONF_ARCHIVE,
    CONF_ARCHIVE_DAYS,
    CONF_ARCHIVE_DIAGNOSTICS,
    CONF_ARCHIVE_EVENT_NAME,
    CONF_ARCHIVE_EVENT_SELECTION,
    CONF_ARCHIVE_MQTT_QOS,
    CONF_ARCHIVE_MQTT_RETAIN,
    CONF_ARCHIVE_MQTT_TOPIC,
    CONF_ARCHIVE_PATH,
    CONF_ARCHIVE_PURGE_INTERVAL,
    CONF_CALLER_TEMPLATES,
    CONF_CAMERA,
    CONF_CAMERAS,
    CONF_CLASS,
    CONF_CONFIRM_RECEIPT,
    CONF_CONNECTION,
    CONF_DATA,
    CONF_DEFAULT_INCLUSION,
    CONF_DELIVERY,
    CONF_DELIVERY_CONTROL,
    CONF_DELIVERY_DEFAULTS,
    CONF_DEPRECATED_ENTITIES,
    CONF_DEVICE_DISCOVERY,
    CONF_DEVICE_DOMAIN,
    CONF_DEVICE_MODEL_EXCLUDE,
    CONF_DEVICE_MODEL_INCLUDE,
    CONF_DEVICE_TRACKER,
    CONF_DUPE_CHECK,
    CONF_DUPE_POLICY,
    CONF_ENCRYPTION,
    CONF_EXPOSE_STATE,
    CONF_FALLBACK,
    CONF_HOUSEKEEPING,
    CONF_HOUSEKEEPING_TIME,
    CONF_IN_USE_ENTITY,
    CONF_INCLUSION,
    CONF_LEVEL,
    CONF_LOAD,
    CONF_MANUFACTURER,
    CONF_MEDIA,
    CONF_MEDIA_MAX_SIZE,
    CONF_MEDIA_PATH,
    CONF_MEDIA_STORAGE_DAYS,
    CONF_MEDIA_URL_PREFIX,
    CONF_MESSAGE,
    CONF_MOBILE_APP_ID,
    CONF_MOBILE_DEVICES,
    CONF_MOBILE_DISCOVERY,
    CONF_MODEL,
    CONF_NOTIFY_ENTITY,
    CONF_OCCUPANCY,
    CONF_OPTIONS,
    CONF_PERSON,
    CONF_PHONE_NUMBER,
    CONF_PRIORITY,
    CONF_PTZ_CAMERA,
    CONF_PTZ_DELAY,
    CONF_PTZ_METHOD,
    CONF_PTZ_PRESET_DEFAULT,
    CONF_RECIPIENTS,
    CONF_RECIPIENTS_DISCOVERY,
    CONF_REFRESH,
    CONF_REFRESH_INTERVAL,
    CONF_SCENARIO_CONTROL,
    CONF_SCENARIOS,
    CONF_SECONDARY_RECIPIENTS,
    CONF_SELECTION,
    CONF_SELECTION_RANK,
    CONF_SEND_WHEN_IDLE,
    CONF_SIZE,
    CONF_SNAP_WAIT,
    CONF_SNAPSHOT_URL_LOCAL,
    CONF_SNOOZE,
    CONF_SNOOZE_TIME,
    CONF_TARGET_REQUIRED,
    CONF_TARGET_USAGE,
    CONF_TEMPLATE,
    CONF_TEMPLATE_PATH,
    CONF_TITLE,
    CONF_TITLE_TEMPLATE,
    CONF_TRACKING,
    CONF_TRANSPORT,
    CONF_TRANSPORTS,
    CONF_TTL,
    CONF_URI,
    CONF_URI_TEMPLATE,
    CONF_USER_ID,
    CONF_VOICE_MATCH_SPEAKER,
    CONF_VOICE_OCCUPANCY,
    CONF_WAIT,
    CONF_WHEN,
    DEFAULT_INCLUSION_VALUES,
    DELIVERY_SELECTION_VALUES,
    DEVICES_INACTIVE,
    DRY_RUN_LIVE,
    DRY_RUN_VALUES,
    INCLUSION_VALUES,
    MEDIA_MAX_SIZE_DEFAULT,
    OCCUPANCY_VALUES,
    PRIORITY_VALUES,
    PTZ_DELAY_DEFAULT,
    PTZ_METHOD_ONVIF,
    PTZ_METHOD_VALUES,
    RESERVED_DATA_KEYS,
    RESERVED_SCENARIO_NAMES,
    SCENARIO_STATE_REFRESH_DEFAULT,
    SNAP_WAIT_DEFAULT,
    TARGET_REQUIRE_ALWAYS,
    TARGET_REQUIRE_NEVER,
    TARGET_REQUIRE_OPTIONAL,
    TARGET_USE_FIXED,
    TARGET_USE_MERGE_ALWAYS,
    TARGET_USE_MERGE_ON_DELIVERY_TARGETS,
    TARGET_USE_ON_NO_ACTION_TARGETS,
    TARGET_USE_ON_NO_DELIVERY_TARGETS,
    TRANSPORT_VALUES,
    WHEN_ANY_MISSING,
    WHEN_NONE_RECEIVED,
)


class OutcomeSelection(IntFlag):
    NONE = 0
    SUCCESS = 1
    NO_DELIVERY = 2
    PARTIAL_DELIVERY = 4
    FALLBACK_DELIVERY = 8
    ERROR = 16
    DUPE = 32
    ALL = 65536


def parse_event_policy(value: object) -> OutcomeSelection:
    if isinstance(value, OutcomeSelection):
        return value
    if isinstance(value, int):
        return OutcomeSelection(value)
    if isinstance(value, str):
        result = OutcomeSelection.NONE
        for part in value.split("|"):
            result |= OutcomeSelection[part.strip()]
        return result
    raise vol.Invalid(f"expected OutcomeSelection, got {value!r}")


class DeliveryOutcome(StrEnum):
    SUCCESS = auto()
    NO_DELIVERY = auto()
    PARTIAL_DELIVERY = auto()
    FALLBACK_DELIVERY = auto()
    ERROR = auto()
    DUPE = auto()


class EnvelopeOutcome(StrEnum):
    SUCCESS = auto()
    ERROR = auto()
    SKIPPED = auto()  # envelope not generated
    SUPPRESSED = auto()  # envelope generated but intentionally not delivered


class SelectionRank(StrEnum):
    FIRST = "FIRST"
    ANY = "ANY"
    LAST = "LAST"


type ConditionsFunc = ConditionsChecker


# however a country spaces it, but not an IP address, and not starting with `-`, as a Telegram group's id does
RE_PHONE = re.compile(r"(?!\d+(?:\.\d+){3}$)[+(\d][\d\s().-]*\d")


def phone(value: str | int) -> str:
    """Validate a phone number, which YAML gives as a number if it's not quoted"""
    value = str(value)
    # the most digits in an international number is 15, from ITU-T E.164
    if not RE_PHONE.fullmatch(value) or not 8 <= len(re.sub(r"\D", "", value)) <= 15:
        raise vol.Invalid("Invalid Phone Number")
    return value


def validate_scenario_names(scenarios: dict[str, Any]) -> dict[str, Any]:
    """Validate that scenario names are not reserved."""
    for name in scenarios:
        if name in RESERVED_SCENARIO_NAMES:
            raise vol.Invalid(f"'{name}' is a reserved scenario name")
    return scenarios


# entity, device, area, floor, label ids - without the `exclude` block TARGET_FIELDS has from
# Home Assistant 2026.11, which is only taken by the supernotify.notify action
_TARGET_ID_FIELDS = {k: v for k, v in cv.TARGET_FIELDS.items() if str(k) != CONF_EXCLUDE}
_TARGET_FIELDS = _TARGET_ID_FIELDS | {
    vol.Optional(ATTR_EMAIL): vol.All(cv.ensure_list, [vol.Email()]),
    vol.Optional(ATTR_PHONE): vol.All(cv.ensure_list, [phone]),
    vol.Optional(ATTR_MOBILE_APP_ID): vol.All(cv.ensure_list, [cv.service]),
    vol.Optional(ATTR_PERSON_ID): vol.All(cv.ensure_list, [cv.entity_id]),
    vol.Optional(cv.string): vol.All(cv.ensure_list, [str]),
}
TARGET_SCHEMA = vol.Any(  # order of schema matters, voluptuous forces into first it finds that works
    _TARGET_FIELDS,
    str,
    # any list, as unquoted phone numbers arrive as numbers - but not list[str], which voluptuous
    # calls, turning a mapping that failed above into a list of its keys
    list,
)
# a target with what to leave out of it, as the target selector's 'Exclude target' gives from
# Home Assistant 2026.11 - defined here rather than taken from it, for earlier versions
ACTION_TARGET_SCHEMA = vol.Any(
    _TARGET_FIELDS | {vol.Optional(CONF_EXCLUDE): vol.Schema(_TARGET_ID_FIELDS)},
    str,
    list,
)

DATA_SCHEMA = vol.Schema({vol.NotIn(RESERVED_DATA_KEYS): vol.Any(None, str, int, bool, float, dict, list)})

MOBILE_DEVICE_SCHEMA = vol.Schema({
    vol.Optional(CONF_MANUFACTURER): cv.string,
    vol.Optional(CONF_MODEL): cv.string,
    vol.Optional(CONF_CLASS): cv.string,
    vol.Optional(CONF_DEVICE_ID): cv.string,
    vol.Optional(CONF_MOBILE_APP_ID): cv.string,
    vol.Optional(CONF_DEVICE_TRACKER): cv.entity_id,
    vol.Optional(CONF_ENABLED, default=True): cv.boolean,
    vol.Optional(CONF_IN_USE_ENTITY): cv.entity_id,
    vol.Optional(CONF_SEND_WHEN_IDLE): cv.boolean,
    vol.Optional(CONF_SECONDARY_RECIPIENTS): vol.All(cv.ensure_list, [cv.string]),
    # the delivery that notifies it, for one that isn't a mobile app
    vol.Optional(CONF_DELIVERY): vol.Maybe(cv.string),
})
NOTIFICATION_DUPE_SCHEMA = vol.Schema({
    vol.Optional(CONF_TTL, default=120): cv.positive_int,
    vol.Optional(CONF_SIZE, default=100): cv.positive_int,
    vol.Optional(CONF_DUPE_POLICY, default=ATTR_DUPE_POLICY_MTSLP): vol.In([
        ATTR_DUPE_POLICY_MTSLP,
        ATTR_DUPE_POLICY_MT,
        ATTR_DUPE_POLICY_NONE,
    ]),
})


DELIVERY_CUSTOMIZE_SCHEMA = vol.All(
    vol.Schema(
        {
            vol.Optional(CONF_TARGET): TARGET_SCHEMA,
            vol.Optional(CONF_ENABLED): vol.Any(None, cv.boolean),
            vol.Optional(CONF_DATA): DATA_SCHEMA,
        },
    ),
)
LINK_SCHEMA = vol.Schema({
    vol.Required(CONF_URL): cv.url,
    vol.Required(CONF_DESCRIPTION): cv.string,
    vol.Optional(CONF_ID): cv.string,
    vol.Optional(CONF_ICON): cv.icon,
    vol.Optional(CONF_NAME): cv.string,
})

# global scenario control options and defaults, advanced config, YAML only
SCENARIO_CONTROL_SCHEMA = vol.Schema({
    # Evaluating scenario conditions to publish binary_sensor state costs whatever the
    # conditions cost, which for template-heavy scenarios is not free on small hardware.
    vol.Optional(CONF_REFRESH, default=False): cv.boolean,
    # Sweep every scenario this often, for conditions no entity change can announce (time
    # windows, sun, templates whose dependencies could not be extracted). 0 disables the
    # sweep and leaves state entirely event driven.
    vol.Optional(CONF_REFRESH_INTERVAL, default=SCENARIO_STATE_REFRESH_DEFAULT): cv.positive_int,
})

SNOOZE_SCHEMA = vol.Schema({vol.Optional(CONF_SNOOZE_TIME, default=60 * 60): cv.positive_int})

DELIVERY_CONFIG_SCHEMA = vol.Schema({  # shared by Transport Defaults and Delivery definitions
    # defaults set in model.DeliveryConfig
    vol.Optional(CONF_ACTION): cv.service,  # previously 'service:'
    vol.Optional(CONF_DEBUG): cv.boolean,
    vol.Optional(CONF_OPTIONS): dict,  # transport tuning
    vol.Optional(CONF_DATA): DATA_SCHEMA,
    vol.Optional(CONF_TARGET): TARGET_SCHEMA,
    vol.Optional(CONF_TARGET_REQUIRED): vol.Any(
        cv.boolean, vol.In([TARGET_REQUIRE_ALWAYS, TARGET_REQUIRE_NEVER, TARGET_REQUIRE_OPTIONAL])
    ),
    vol.Optional(CONF_TARGET_USAGE): vol.In([
        TARGET_USE_ON_NO_DELIVERY_TARGETS,
        TARGET_USE_ON_NO_ACTION_TARGETS,
        TARGET_USE_MERGE_ON_DELIVERY_TARGETS,
        TARGET_USE_MERGE_ALWAYS,
        TARGET_USE_FIXED,
    ]),
    vol.Optional(CONF_INCLUSION): vol.All(cv.ensure_list, [vol.In(INCLUSION_VALUES)]),
    vol.Optional(CONF_PRIORITY): vol.All(cv.ensure_list, [vol.Any(int, str, vol.In(list(PRIORITY_VALUES.keys())))]),
    vol.Optional(CONF_SELECTION_RANK): vol.In([
        SelectionRank.ANY,
        SelectionRank.FIRST,
        SelectionRank.LAST,
    ]),
    # also settable at Delivery level - a Transport's delivery_defaults let these be
    # configured once for its auto-generated delivery, without needing an explicit Delivery
    vol.Optional(CONF_ALIAS): cv.string,
    vol.Optional(CONF_TEMPLATE): cv.string,
    vol.Optional(CONF_MESSAGE): vol.Any(None, cv.string),
    vol.Optional(CONF_TITLE): vol.Any(None, cv.string),
    # no default here, which would hide a transport's own - DeliveryConfig falls back to OCCUPANCY_ALL
    vol.Optional(CONF_OCCUPANCY): vol.In(OCCUPANCY_VALUES),
    vol.Optional(CONF_CONDITIONS): cv.CONDITIONS_SCHEMA,
})


def _migrate_condition(config: dict[str, Any]) -> dict[str, Any]:
    """Migrate deprecated 'condition' key to 'conditions'."""
    if CONF_CONDITION in config:
        if CONF_CONDITIONS not in config:
            config = {**config, CONF_CONDITIONS: config[CONF_CONDITION]}
        config = {k: v for k, v in config.items() if k != CONF_CONDITION}
    return config


# whether a delivery arrived, see tracking.py - `devices` is a SelectionRule, with the same
# include/exclude keys as options.SELECT_INCLUDE/SELECT_EXCLUDE, which can't be imported here
CONFIRM_RECEIPT_SCHEMA = vol.Schema({
    vol.Optional(CONF_WAIT, default=20): vol.All(vol.Coerce(int), vol.Range(min=5, max=600)),
    vol.Optional(CONF_DEVICES, default={CONF_EXCLUDE: [DEVICES_INACTIVE]}): vol.Schema({
        vol.Optional(CONF_INCLUDE): vol.All(cv.ensure_list, [cv.string]),
        vol.Optional(CONF_EXCLUDE): vol.All(cv.ensure_list, [cv.string]),
    }),
    vol.Optional(CONF_WHEN, default=WHEN_NONE_RECEIVED): vol.In([WHEN_NONE_RECEIVED, WHEN_ANY_MISSING]),
})
# true, or left empty, for all the defaults, false to switch it off
TRACKING_SCHEMA = vol.Schema({vol.Optional(CONF_CONFIRM_RECEIPT): vol.Any(None, cv.boolean, CONFIRM_RECEIPT_SCHEMA)})


DELIVERY_SCHEMA = vol.All(
    # a mapping before anything else, as the two after this assume one: a name with nothing under it is None
    dict,
    _migrate_condition,
    cv.deprecated(key=CONF_SELECTION, replacement_key=CONF_INCLUSION),
    DELIVERY_CONFIG_SCHEMA.extend({
        vol.Required(CONF_TRANSPORT): vol.In(TRANSPORT_VALUES),
        vol.Optional(CONF_ENABLED): cv.boolean,
        # deliveries to try in order when this one fails, see Notification._fall_back()
        vol.Optional(CONF_FALLBACK): vol.All(cv.ensure_list, [cv.string]),
        # following the delivery up once sent, see tracking.py
        vol.Optional(CONF_TRACKING): TRACKING_SCHEMA,
        vol.Optional(CONF_NOTIFY_ENTITY): cv.slug,
    }),
)

CONNECTION_SCHEMA = vol.Schema({
    vol.Required(CONF_HOST): cv.string,
    vol.Optional(CONF_PORT, default=587): cv.port,
    vol.Optional(CONF_ENCRYPTION, default="starttls"): vol.In(["tls", "starttls", "none"]),
    vol.Optional(CONF_USERNAME): cv.string,
    vol.Optional(CONF_PASSWORD): cv.string,
    vol.Optional(CONF_TIMEOUT, default=5): cv.positive_int,
    vol.Optional(CONF_VERIFY_SSL, default=True): cv.boolean,
})

TRANSPORT_SCHEMA = vol.All(
    cv.deprecated(key=CONF_DEVICE_DOMAIN),  # deprecated v1.9.0
    cv.deprecated(key=CONF_DEVICE_DISCOVERY),  # deprecated v1.9.0
    cv.deprecated(key=CONF_DEVICE_MODEL_INCLUDE),  # deprecated v1.9.0
    cv.deprecated(key=CONF_DEVICE_MODEL_EXCLUDE),  # deprecated v1.9.0
    vol.Schema({
        vol.Optional(CONF_ALIAS): cv.string,
        vol.Optional(CONF_LOAD, default=True): cv.boolean,
        vol.Optional(CONF_ENABLED, default=True): cv.boolean,
        vol.Optional(CONF_DELIVERY_DEFAULTS): vol.All(
            cv.deprecated(key=CONF_SELECTION, replacement_key=CONF_INCLUSION), DELIVERY_CONFIG_SCHEMA
        ),
        # only meaningful for transports (eg smtp) that own their own network connection
        vol.Optional(CONF_CONNECTION): CONNECTION_SCHEMA,
        # deprecated, replaced by options usage
        vol.Optional(CONF_DEVICE_DOMAIN): vol.All(cv.ensure_list, [cv.string]),
        vol.Optional(CONF_DEVICE_MODEL_INCLUDE): vol.All(cv.ensure_list, [cv.string]),
        vol.Optional(CONF_DEVICE_MODEL_EXCLUDE): vol.All(cv.ensure_list, [cv.string]),
        vol.Optional(CONF_DEVICE_DISCOVERY): cv.boolean,
    }),
)
# Idea - differentiate enabled as recipient vs as occupant, for ALL_IN etc check
# May need condition, and also enabled if delivery disabled
# CONF_OCCUPANCY="occupancy"
# OPTION_OCCUPANCY_DEFAULT="default"
# OPTIONS_OCCUPANCY=[OPTION_OCCUPANCY_DEFAULT,OPTION_OCCUPANCY_EXCLUDE]
# OPTION_OCCUPANCY_EXCLUDE="exclude"


# how each delivery, by name, treats one recipient
RECIPIENT_DELIVERY_SCHEMA = vol.Schema({cv.string: DELIVERY_CUSTOMIZE_SCHEMA})
RECIPIENT_SCHEMA = vol.All(
    vol.Schema({
        vol.Optional(CONF_PERSON): cv.entity_id,
        vol.Optional(CONF_USER_ID): cv.string,
        vol.Optional(CONF_VOICE_MATCH_SPEAKER): cv.string,
        vol.Optional(CONF_ECHOMUSE): ROUTE,
        vol.Optional(CONF_ALIAS): cv.string,
        vol.Optional(CONF_EMAIL): cv.string,
        vol.Optional(CONF_ENABLED, default=True): cv.boolean,
        # vol.Optional(CONF_OCCUPANCY,default=OPTION_OCCUPANCY_DEFAULT):vol.In(OPTIONS_OCCUPANCY),
        vol.Optional(CONF_TARGET): TARGET_SCHEMA,
        vol.Optional(CONF_PHONE_NUMBER): cv.string,
        vol.Optional(CONF_MOBILE_DISCOVERY, default=True): cv.boolean,
        vol.Optional(CONF_MOBILE_DEVICES, default=list): vol.All(cv.ensure_list, [MOBILE_DEVICE_SCHEMA]),
        vol.Optional(CONF_DELIVERY, default=dict): RECIPIENT_DELIVERY_SCHEMA,
    }),
    # an alias alone is someone who isn't a Home Assistant user, reached by e-mail, phone or targets
    cv.has_at_least_one_key(CONF_PERSON, CONF_USER_ID, CONF_ALIAS),
)
CAMERA_SCHEMA = vol.Schema({
    vol.Required(CONF_CAMERA): cv.entity_id,
    vol.Optional(CONF_ALT_CAMERA): vol.All(cv.ensure_list, [cv.entity_id]),
    vol.Optional(CONF_ALIAS): cv.string,
    vol.Optional(CONF_URL): cv.url,
    vol.Optional(CONF_DEVICE_TRACKER): cv.entity_id,
    vol.Optional(CONF_PTZ_CAMERA): cv.entity_id,
    vol.Optional(CONF_PTZ_PRESET_DEFAULT, default=1): vol.Any(cv.positive_int, cv.string),
    vol.Optional(CONF_PTZ_DELAY, default=PTZ_DELAY_DEFAULT): int,
    vol.Optional(CONF_PTZ_METHOD, default=PTZ_METHOD_ONVIF): vol.In(PTZ_METHOD_VALUES),
    vol.Optional(CONF_SNAP_WAIT, default=SNAP_WAIT_DEFAULT): int,
})
REPROCESS_VALUES = ["always", "never", "preserve"]
MEDIA_ITEM_SCHEMA = vol.Schema({
    vol.Optional(ATTR_MEDIA_CAMERA_ENTITY_ID): cv.entity_id,
    vol.Optional(ATTR_MEDIA_CAMERA_DELAY): int,
    vol.Optional(ATTR_MEDIA_CAMERA_PTZ_PRESET): vol.Any(cv.positive_int, cv.string),
    # URL fragments allowed
    vol.Optional(ATTR_MEDIA_CLIP_URL): vol.Any(cv.url, cv.string),
    # a list is tried in turn, see media_grab.snap_notification_image()
    vol.Optional(ATTR_MEDIA_SNAPSHOT_URL): vol.Any(
        cv.url,
        cv.string,
        [
            vol.Any(
                {vol.Required(CONF_URL): cv.string, vol.Optional(ATTR_REPROCESS): vol.In(REPROCESS_VALUES)},
                cv.string,
            )
        ],
    ),
    vol.Optional(ATTR_MEDIA_HELP_URL): cv.string,
    vol.Optional(ATTR_MEDIA_SNAPSHOT_PATH): cv.path,
    vol.Optional(ATTR_JPEG_OPTS): dict,
    vol.Optional(ATTR_PNG_OPTS): dict,
    vol.Optional(ATTR_REPROCESS): vol.In(REPROCESS_VALUES),
    # `[x1, y1, x2, y2]` in the image's pixels, see media_grab.crop_image()
    vol.Optional(ATTR_MEDIA_CROP): vol.All([vol.Coerce(float)], vol.Length(min=4, max=4)),
    vol.Optional(ATTR_MEDIA_DESC): cv.string,
})
# a list is of different images, the first the notification's own, and the rest sent as well by the
# transports that can send more than one, see media_grab.grab_extra_images() - a single item is the
# same as a list of one
MEDIA_SCHEMA = vol.Any(MEDIA_ITEM_SCHEMA, [MEDIA_ITEM_SCHEMA])


SCENARIO_SCHEMA = vol.All(
    # a mapping before anything else, as the two after this assume one: a name with nothing under it is None
    dict,
    _migrate_condition,
    cv.deprecated(key="delivery_selection"),
    vol.Schema({
        vol.Optional(CONF_ALIAS): cv.string,
        vol.Optional(CONF_ENABLED, default=True): cv.boolean,
        vol.Optional(CONF_EXPOSE_STATE, default=True): cv.boolean,
        vol.Optional(CONF_NOTIFY_ENTITY): cv.slug,
        vol.Optional(CONF_CONDITIONS): cv.CONDITIONS_SCHEMA,
        vol.Optional(CONF_MEDIA): MEDIA_SCHEMA,
        vol.Optional(CONF_ACTION_GROUP_NAMES, default=[]): vol.All(cv.ensure_list, [cv.string]),
        vol.Optional("delivery_selection"): cv.string,
        # a single delivery or a list of them switches those on, a mapping can also tune or restrict
        vol.Optional(CONF_DELIVERY, default=dict): vol.Any(
            cv.string, [cv.string], {cv.string: vol.Any(None, DELIVERY_CUSTOMIZE_SCHEMA)}
        ),
    }),
)


def _mobile_action_uri(value: str) -> str:
    """Validate URI for mobile actions — accepts http/https and homeassistant:// deep links."""
    if value and not (value.startswith(("http://", "https://", "homeassistant://"))):
        raise vol.Invalid(f"Invalid URI {value!r}: must start with http://, https://, or homeassistant://")
    return value


def _mobile_action_level(action: dict[str, Any]) -> dict[str, Any]:
    """A notification level action is the URI opened by tapping the notification, not a button"""
    if action.get(CONF_LEVEL) == ACTION_LEVEL_NOTIFICATION:
        if not (action.get(CONF_URI) or action.get(CONF_URI_TEMPLATE)):
            raise vol.Invalid(
                f"A {CONF_LEVEL}: {ACTION_LEVEL_NOTIFICATION} action must have a {CONF_URI} or {CONF_URI_TEMPLATE}"
            )
        if CONF_ACTION in action or CONF_ACTION_TEMPLATE in action:
            raise vol.Invalid(
                f"A {CONF_LEVEL}: {ACTION_LEVEL_NOTIFICATION} action cannot have an {CONF_ACTION} or {CONF_ACTION_TEMPLATE}"
            )
    return action


def _single_notification_level(actions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if sum(1 for action in actions if action.get(CONF_LEVEL) == ACTION_LEVEL_NOTIFICATION) > 1:
        raise vol.Invalid(f"Only one action can be {CONF_LEVEL}: {ACTION_LEVEL_NOTIFICATION}")
    return actions


_MOBILE_ACTION_LEVELS = vol.In([ACTION_LEVEL_ACTION, ACTION_LEVEL_NOTIFICATION])

MOBILE_ACTION_CALL_SCHEMA = vol.All(
    cv.deprecated(key="action_category"),  # deprecated v2.5.0
    vol.Schema(
        {
            vol.Optional(ATTR_ACTION): cv.string,
            vol.Optional(ATTR_TITLE): cv.string,
            vol.Optional("action_category"): cv.string,
            vol.Optional(ATTR_ACTION_URL): cv.url,
            vol.Optional(ATTR_ACTION_URL_TITLE): cv.string,
            vol.Optional(CONF_LEVEL): _MOBILE_ACTION_LEVELS,
        },
        extra=vol.ALLOW_EXTRA,
    ),
    _mobile_action_level,
)

MOBILE_ACTION_SCHEMA = vol.All(
    vol.Schema(
        {
            vol.Exclusive(CONF_ACTION, CONF_ACTION_TEMPLATE): cv.string,
            vol.Exclusive(CONF_TITLE, CONF_TITLE_TEMPLATE): cv.string,
            vol.Exclusive(CONF_URI, CONF_URI_TEMPLATE): _mobile_action_uri,
            vol.Exclusive(CONF_URI_TEMPLATE, CONF_URI_TEMPLATE): cv.string,
            vol.Optional(CONF_ICON): cv.string,
            vol.Optional(CONF_LEVEL): _MOBILE_ACTION_LEVELS,
        },
        extra=vol.ALLOW_EXTRA,
    ),
    _mobile_action_level,
)


ARCHIVE_SCHEMA = vol.All(
    cv.deprecated(key=CONF_DEBUG),  # deprecated v1.10.0
    vol.Schema({
        vol.Optional(CONF_ARCHIVE_PATH, default=ARCHIVE_DIR): cv.path,
        vol.Optional(CONF_ENABLED, default=False): cv.boolean,
        vol.Optional(CONF_ARCHIVE_DAYS, default=3): cv.positive_int,
        vol.Optional(CONF_ARCHIVE_MQTT_TOPIC): cv.string,
        vol.Optional(CONF_ARCHIVE_MQTT_QOS, default=0): cv.positive_int,
        vol.Optional(CONF_ARCHIVE_MQTT_RETAIN, default=False): cv.boolean,
        vol.Optional(CONF_ARCHIVE_PURGE_INTERVAL): cv.positive_int,  # deprecated v2.16.2, ignored
        vol.Optional(CONF_ARCHIVE_EVENT_NAME, default="supernotification"): cv.string,
        vol.Optional(CONF_ARCHIVE_EVENT_SELECTION, default=OutcomeSelection.NONE): parse_event_policy,
        vol.Optional(CONF_ARCHIVE_DIAGNOSTICS, default=OutcomeSelection.ERROR): parse_event_policy,
        vol.Optional(CONF_DEBUG, default=False): cv.boolean,  # deprecated
    }),
)

HOUSEKEEPING_SCHEMA = vol.Schema({
    vol.Optional(CONF_HOUSEKEEPING_TIME, default="00:00:01"): cv.time,
    vol.Optional(CONF_MEDIA_STORAGE_DAYS, default=7): cv.positive_int,
    vol.Optional(CONF_DEPRECATED_ENTITIES, default=True): cv.boolean,
})

# The 8 keys not yet configurable via ConfigFlow - defined under the top-level `supernotify:`
# YAML key (see CONFIG_SCHEMA/async_setup in __init__.py), never under the legacy notify platform.
# extra=ALLOW_EXTRA matches the old PLATFORM_SCHEMA-derived schema's inherited leniency (HA's
# base notify PLATFORM_SCHEMA itself uses ALLOW_EXTRA) - stray/unrecognized keys pass through
# rather than failing validation.
SUPERNOTIFY_YAML_SCHEMA: vol.Schema = vol.Schema(
    {
        vol.Optional(CONF_DELIVERY, default=dict): {cv.string: DELIVERY_SCHEMA},
        vol.Optional(CONF_ACTION_GROUPS, default=dict): {
            cv.string: vol.All([MOBILE_ACTION_SCHEMA], _single_notification_level)
        },
        vol.Optional(CONF_RECIPIENTS, default=list): vol.All(cv.ensure_list, [RECIPIENT_SCHEMA]),
        vol.Optional(CONF_SCENARIOS, default=dict): vol.All(
            {cv.string: SCENARIO_SCHEMA},
            validate_scenario_names,
        ),
        vol.Optional(CONF_TRANSPORTS, default=dict): {cv.string: TRANSPORT_SCHEMA},
        vol.Optional(CONF_CAMERAS, default=list): vol.All(cv.ensure_list, [CAMERA_SCHEMA]),
        vol.Optional(CONF_SNOOZE, default=dict): SNOOZE_SCHEMA,
        vol.Optional(CONF_SCENARIO_CONTROL, default=dict): SCENARIO_CONTROL_SCHEMA,
    },
    extra=vol.ALLOW_EXTRA,
)

# The 8 ConfigEntry-owned keys only (entry.data/entry.options) - deliberately separate from
# SUPERNOTIFY_YAML_SCHEMA rather than folded into one combined schema: __init__.py's
# Defaults for every delivery, from the Delivery Control options page - each left out when not set,
# so deliveries keep their transport's own default
# REMOVE_EXTRA drops options no longer offered, such as the 2.10.0 beta's apple_drop_mp4
DELIVERY_CONTROL_SCHEMA = vol.Schema(
    {
        vol.Optional(CONF_DEFAULT_INCLUSION): vol.In(DEFAULT_INCLUSION_VALUES),
        vol.Optional(CONF_VOICE_OCCUPANCY): vol.In(OCCUPANCY_VALUES),
    },
    extra=vol.REMOVE_EXTRA,
)

# _entry_full_config validates entry.data/entry.options through this schema, then merges in the
# top-level YAML section's already-validated dict as-is. Re-validating that already-validated
# dict a second time (as a single combined schema would require) breaks - cv.template/
# cv.CONDITIONS_SCHEMA coerce string templates into Template objects, and reject a Template
# object the second time round ("template value should be a string").
CONFIG_ENTRY_SCHEMA = vol.Schema(
    {
        vol.Optional(CONF_DELIVERY_CONTROL, default=dict): DELIVERY_CONTROL_SCHEMA,
        vol.Optional(CONF_TEMPLATE_PATH, default=TEMPLATE_DIR): cv.path,
        vol.Optional(CONF_MEDIA_PATH, default=MEDIA_DIR): cv.path,
        vol.Optional(CONF_MEDIA_URL_PREFIX, default="/supernotify/media"): cv.string,
        # megabytes, the most that is fetched for a `snapshot_url`
        vol.Optional(CONF_MEDIA_MAX_SIZE, default=MEDIA_MAX_SIZE_DEFAULT): cv.positive_int,
        # off where not set, as it was before there was a choice - new installs are set up with it on
        vol.Optional(CONF_SNAPSHOT_URL_LOCAL, default=False): cv.boolean,
        # on where not set, as it was before there was a choice - new installs are set up with it off
        vol.Optional(CONF_CALLER_TEMPLATES, default=True): cv.boolean,
        vol.Optional(CONF_ARCHIVE, default={CONF_ENABLED: False}): ARCHIVE_SCHEMA,
        vol.Optional(CONF_HOUSEKEEPING, default={}): HOUSEKEEPING_SCHEMA,
        vol.Optional(CONF_DUPE_CHECK, default=dict): NOTIFICATION_DUPE_SCHEMA,
        vol.Optional(CONF_MOBILE_DISCOVERY, default=True): cv.boolean,
        vol.Optional(CONF_RECIPIENTS_DISCOVERY, default=True): cv.boolean,
        # from the entry's recipient and transport subentries, not its data or options
        vol.Optional(CONF_RECIPIENTS, default=list): vol.All(cv.ensure_list, [RECIPIENT_SCHEMA]),
        vol.Optional(CONF_TRANSPORTS, default=dict): {cv.string: TRANSPORT_SCHEMA},
    },
    extra=vol.ALLOW_EXTRA,
)

# Set in the integration's own config and options flows - in the top-level `supernotify:` YAML
# they're ignored, the legacy notify platform block being the only YAML they're ever taken from
ENTRY_OWNED_KEYS: tuple[str, ...] = (
    CONF_DELIVERY_CONTROL,
    CONF_TEMPLATE_PATH,
    CONF_MEDIA_PATH,
    CONF_MEDIA_URL_PREFIX,
    CONF_MEDIA_MAX_SIZE,
    CONF_SNAPSHOT_URL_LOCAL,
    CONF_CALLER_TEMPLATES,
    CONF_ARCHIVE,
    CONF_HOUSEKEEPING,
    CONF_DUPE_CHECK,
    CONF_MOBILE_DISCOVERY,
    CONF_RECIPIENTS_DISCOVERY,
)

# The union of CONFIG_ENTRY_SCHEMA and SUPERNOTIFY_YAML_SCHEMA - for validating a single,
# never-previously-validated raw config dict in one pass (e.g. hass_setup_lib.py's
# TestingContext). Do NOT use this in __init__.py's _entry_full_config - see CONFIG_ENTRY_SCHEMA.
FULL_CONFIG_SCHEMA = SUPERNOTIFY_YAML_SCHEMA.extend({
    vol.Optional(CONF_DELIVERY_CONTROL, default=dict): DELIVERY_CONTROL_SCHEMA,
    vol.Optional(CONF_TEMPLATE_PATH, default=TEMPLATE_DIR): cv.path,
    vol.Optional(CONF_MEDIA_PATH, default=MEDIA_DIR): cv.path,
    vol.Optional(CONF_MEDIA_URL_PREFIX, default="/supernotify/media"): cv.string,
    vol.Optional(CONF_MEDIA_MAX_SIZE, default=MEDIA_MAX_SIZE_DEFAULT): cv.positive_int,
    vol.Optional(CONF_SNAPSHOT_URL_LOCAL, default=False): cv.boolean,
    vol.Optional(CONF_CALLER_TEMPLATES, default=True): cv.boolean,
    vol.Optional(CONF_ARCHIVE, default={CONF_ENABLED: False}): ARCHIVE_SCHEMA,
    vol.Optional(CONF_HOUSEKEEPING, default={}): HOUSEKEEPING_SCHEMA,
    vol.Optional(CONF_DUPE_CHECK, default=dict): NOTIFICATION_DUPE_SCHEMA,
    vol.Optional(CONF_MOBILE_DISCOVERY, default=True): cv.boolean,
    vol.Optional(CONF_RECIPIENTS_DISCOVERY, default=True): cv.boolean,
})


# A delivery name, a list of names to restrict to, or a mapping of names to tuning
DELIVERY_FIELD_SCHEMA = vol.Any(cv.string, [cv.string], {cv.string: vol.Any(None, DELIVERY_CUSTOMIZE_SCHEMA)})

_ACTION_DATA_FIELDS_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_DELIVERY): DELIVERY_FIELD_SCHEMA,
        vol.Optional(ATTR_PRIORITY): vol.Any(int, str, vol.In(list(PRIORITY_VALUES.keys()))),
        vol.Optional(ATTR_SCENARIOS_REQUIRE): vol.All(cv.ensure_list, [cv.string]),
        vol.Optional(ATTR_SCENARIOS_APPLY): vol.All(cv.ensure_list, [cv.string]),
        vol.Optional(ATTR_SCENARIOS_CONSTRAIN): vol.All(cv.ensure_list, [cv.string]),
        vol.Optional(ATTR_DELIVERY_SELECTION): vol.In(DELIVERY_SELECTION_VALUES),
        vol.Optional(ATTR_RECIPIENTS): vol.All(cv.ensure_list, [cv.entity_id]),
        vol.Optional(ATTR_MEDIA): MEDIA_SCHEMA,
        vol.Optional(ATTR_MESSAGE_HTML): cv.string,
        vol.Optional(ATTR_SPOKEN_MESSAGE): cv.string,
        vol.Optional(ATTR_ACTION_GROUPS, default=[]): vol.All(cv.ensure_list, [cv.string]),
        vol.Optional(ATTR_ACTIONS, default=[]): vol.All(
            cv.ensure_list, [MOBILE_ACTION_CALL_SCHEMA], _single_notification_level
        ),
        vol.Optional(ATTR_DEBUG, default=False): cv.boolean,
        vol.Optional(ATTR_FORCE_RESEND, default=False): cv.boolean,
        vol.Optional(ATTR_INCLUDE_IDLE_DEVICES, default=False): cv.boolean,
        vol.Optional(ATTR_TRACKING): TRACKING_SCHEMA,
        # anything, as it's checked by parse_source(), where what's invalid doesn't stop the notification
        vol.Optional(ATTR_SOURCE): object,
        vol.Optional(ATTR_DRY_RUN, default=DRY_RUN_LIVE): vol.In(DRY_RUN_VALUES),
        vol.Optional(ATTR_DATA): vol.Any(None, DATA_SCHEMA),
        vol.Optional(ATTR_TIMESTAMP): cv.string,
    },
    extra=vol.ALLOW_EXTRA,  # allow other data, e.g. the android/ios mobile push
)

ACTION_DATA_FIELDS: frozenset[str] = frozenset(str(key) for key in _ACTION_DATA_FIELDS_SCHEMA.schema)

ACTION_DATA_SCHEMA = vol.All(
    cv.deprecated(key=ATTR_RECIPIENTS),  # deprecated v2.2.0
    _ACTION_DATA_FIELDS_SCHEMA,
)

STRICT_ACTION_DATA_SCHEMA = vol.All(
    cv.deprecated(key=ATTR_RECIPIENTS),  # deprecated v2.2.0
    _ACTION_DATA_FIELDS_SCHEMA.extend({}, extra=vol.REMOVE_EXTRA),
)

# Schema for the supernotify.notify action - the same fields as ACTION_DATA_SCHEMA (normally
# buried in notify.supernotify's generic `data:` blob), but promoted to top-level fields so
# services.yaml can attach a selector to each one for a typed, discoverable UI in Developer
# Tools/the action picker, rather than one opaque object field.
INBOX_DURATION = vol.All(cv.time_period, vol.Range(min=dt.timedelta(seconds=1), max=dt.timedelta(days=365)))

NOTIFY_ACTION_SCHEMA = vol.All(
    cv.deprecated(key=ATTR_RECIPIENTS),  # deprecated v2.2.0
    _ACTION_DATA_FIELDS_SCHEMA.extend({
        vol.Optional(CONF_MESSAGE): cv.string,
        vol.Optional(CONF_TITLE): cv.string,
        vol.Optional(CONF_TARGET): ACTION_TARGET_SCHEMA,
        vol.Optional("persistent"): cv.boolean,
        vol.Optional("inbox_only"): cv.boolean,
        vol.Optional("notification_id"): cv.string,
        vol.Optional("pending_for"): vol.Any(str, [str]),
        vol.Optional("remind_in"): cv.positive_time_period,
        vol.Optional("reminder_delivery"): cv.string,
        vol.Optional("default_snooze"): INBOX_DURATION,
        vol.Optional("expires_in"): cv.positive_time_period,
        vol.Optional("clear_on_read"): cv.boolean,
        vol.Optional("mobile_ack"): cv.boolean,
        # pass-through data exempt from the legacy nested-data migration - see actions.py
        vol.Optional(ATTR_EXTRA_DATA): vol.Any(None, DATA_SCHEMA),
        # the target selector behind CONF_TARGET can only produce entity/device/area/floor/label
        # ids, so custom_target is a free-text escape hatch for targets it can't - e-mail
        # addresses, phone numbers, Slack ids etc. notify.py's action_notify merges
        # it back into target before Notification ever sees it
        vol.Optional(ATTR_CUSTOM_TARGET): vol.All(cv.ensure_list, [cv.string]),
        # the delivery dropdown can only give names, so this takes any form `delivery` does, and
        # actions.py's action_notify merges the two into `delivery` before Notification sees them
        vol.Optional(ATTR_DELIVERY_CONTROL): vol.Any(None, DELIVERY_FIELD_SCHEMA),
        # promoted out of media: for their own selectors - notify.py's action_notify
        # merges them back into media before Notification ever sees them
        vol.Optional(ATTR_MEDIA_CAMERA_ENTITY_ID): cv.entity_id,
        vol.Optional(ATTR_MEDIA_CLIP_URL): vol.Any(cv.url, cv.string),
        vol.Optional(ATTR_MEDIA_SNAPSHOT_URL): vol.Any(cv.url, cv.string),
    }),
)


def as_raw_config(value: Any) -> Any:  # ruff: ignore[any-type]
    """Validated configuration back as the plain values it was validated from, so it can be
    stored, in a config subentry, and validated again when loaded - cv.template's Template
    objects as their source, and the times and time periods of conditions as strings"""
    if isinstance(value, Template):
        return value.template
    if isinstance(value, dict):
        return {k: as_raw_config(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [as_raw_config(v) for v in value]
    if isinstance(value, dt.time):
        return value.isoformat()
    if isinstance(value, dt.timedelta):
        return str(value)
    return value
