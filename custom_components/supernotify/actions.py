"""Supernotify service, extending BaseNotificationService"""

from __future__ import annotations

import datetime as dt
import logging
import sys
from dataclasses import asdict
from functools import partial
from typing import TYPE_CHECKING, Any, Final

from homeassistant.const import (
    CONF_TARGET,
)
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import ServiceValidationError, Unauthorized
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.service import async_register_admin_service, async_set_service_schema
from homeassistant.helpers.template import Template
from homeassistant.loader import async_get_integration
from homeassistant.util import dt as dt_util
from homeassistant.util.ulid import ulid_now
from homeassistant.util.yaml import load_yaml_dict

from . import DOMAIN
from .archive import redact_secrets, summarize_by_day, summarize_notification
from .common import canonical_priority, ensure_list
from .compat import vol
from .const import (
    ATTR_CUSTOM_TARGET,
    ATTR_DATA,
    ATTR_DELIVERY,
    ATTR_DELIVERY_CONTROL,
    ATTR_DELIVERY_SELECTION,
    ATTR_EXTRA_DATA,
    ATTR_MEDIA,
    ATTR_MEDIA_CAMERA_ENTITY_ID,
    ATTR_MEDIA_CLIP_URL,
    ATTR_MEDIA_SNAPSHOT_URL,
    ATTR_NOTIFICATION_ID,
    ATTR_SCENARIOS_APPLY,
    ATTR_SCENARIOS_CONSTRAIN,
    ATTR_SCENARIOS_REQUIRE,
    ATTR_SOURCE,
    CONF_ACTION_GROUPS,
    CONF_ACTIONS,
    CONF_ARCHIVE,
    CONF_CAMERAS,
    CONF_DELIVERY,
    CONF_DUPE_CHECK,
    CONF_HOUSEKEEPING,
    CONF_MEDIA_PATH,
    CONF_MESSAGE,
    CONF_MOBILE_DISCOVERY,
    CONF_RECIPIENTS,
    CONF_RECIPIENTS_DISCOVERY,
    CONF_SCENARIO_CONTROL,
    CONF_SCENARIOS,
    CONF_SNOOZE,
    CONF_TEMPLATE_PATH,
    CONF_TITLE,
    CONF_TRANSPORTS,
    DELIVERY_SELECTION_EXPLICIT,
    DRY_RUN_LIVE,
    EVENT_ACKNOWLEDGED,
    OVERRIDE_KINDS,
    PRIORITY_MEDIUM,
    PRIORITY_VALUES,
)
from .engine import SupernotifyEngine
from .live import (
    ATTR_FINISH_AT,
    ATTR_GRACE_PERIOD,
    ATTR_ICON,
    ATTR_INCLUDE_IDLE_DEVICES,
    ATTR_MESSAGE,
    ATTR_PROGRESS,
    ATTR_STALE_TIMEOUT,
    ATTR_TARGET,
    ATTR_TITLE,
    ATTR_TRACKER_DEVICE_ID,
    ATTR_TRACKER_ID,
    ATTR_URL,
)
from .model import CommandType, QualifiedTargetType, RecipientType
from .pending import PENDING_ACTIONS, pending_options
from .schema import ACTION_DATA_FIELDS, INBOX_DURATION, NOTIFY_ACTION_SCHEMA
from .snoozer import SNOOZE_SCOPES, snooze_name_error
from .target import Target

if TYPE_CHECKING:
    from homeassistant.util.json import JsonObjectType

    from . import SupernotifyConfigEntry

_LOGGER = logging.getLogger(__name__)

# what the schema fills in for fields a supernotify.notify call left out
_NOTIFY_ACTION_DEFAULTS: dict[str, Any] = NOTIFY_ACTION_SCHEMA({})


def lift_legacy_nested_data(data: dict[str, Any]) -> dict[str, Any]:
    """Migrate a notify.supernotify-shaped payload sent to supernotify.notify.

    notify.supernotify carries Supernotify's own fields inside the call's `data:`, where
    supernotify.notify takes them at top level and keeps `data:` for the target service. Renaming
    the action on an old automation therefore leaves e.g. `message_html` and `priority` stranded
    in pass-through data. If the nested `data:` holds any Supernotify action field (including a
    further nested `data:`), treat it as the legacy block: lift Supernotify's fields to top level,
    keep the rest as pass-through.

    `extra_data`, the preferred home for pass-through data that legitimately reuses Supernotify
    field names (e.g. a mobile_app push's own `priority`), is never inspected or changed here.
    """
    data = dict(data)
    nested = data.get(ATTR_DATA)
    if isinstance(nested, dict) and not ACTION_DATA_FIELDS.isdisjoint(nested):
        _LOGGER.warning(
            "SUPERNOTIFY supernotify.notify has Supernotify fields (%s) inside `data:`, which looks like an automation "
            "changed from notify.supernotify. Treating as top-level fields, but move them out of `data:` to silence this, "
            "or use `extra_data:` if they are meant for the target service",
            ", ".join(sorted(ACTION_DATA_FIELDS.intersection(nested))),
        )
        lifted = {k: v for k, v in nested.items() if k in ACTION_DATA_FIELDS and k != ATTR_DATA}
        passthrough = {k: v for k, v in nested.items() if k not in ACTION_DATA_FIELDS}
        passthrough.update(nested.get(ATTR_DATA) or {})
        # explicit top-level values win, but the schema fills defaults (action_groups: [], dry_run: live etc)
        # for absent ones, so an empty or default top-level value must not shadow a lifted one
        data = lifted | {
            k: v
            for k, v in data.items()
            if k != ATTR_DATA and (k not in lifted or (v and v != _NOTIFY_ACTION_DEFAULTS.get(k)))
        }
        if passthrough:
            data[ATTR_DATA] = passthrough
    return data


def merge_delivery_fields(data: dict[str, Any]) -> dict[str, Any]:
    """Fold supernotify.notify's delivery dropdown and free-form Delivery Control into one `delivery`,
    written as it could have been in YAML.

    Names alone stay a list, restricting to those deliveries. Once Delivery Control has a mapping, the
    two become one mapping, and a delivery in both takes the form it has in Delivery Control. A mapping
    on its own only tunes deliveries without restricting them, so when names were also picked from the
    dropdown - which the UI pre-fills with the implicit deliveries, to add to or take from - the
    selection is made explicit, unless the call set it, keeping the dropdown's meaning of "only these".
    """
    data = dict(data)
    control: Any = data.pop(ATTR_DELIVERY_CONTROL, None)
    picked: Any = data.get(ATTR_DELIVERY)
    if not control:
        return data
    if not picked:
        data[ATTR_DELIVERY] = control
        return data
    if isinstance(control, dict) or isinstance(picked, dict):
        merged: dict[str, Any] = dict(picked) if isinstance(picked, dict) else dict.fromkeys(ensure_list(picked))
        merged.update(control if isinstance(control, dict) else dict.fromkeys(ensure_list(control)))
        data[ATTR_DELIVERY] = merged
        if not isinstance(picked, dict):
            data.setdefault(ATTR_DELIVERY_SELECTION, DELIVERY_SELECTION_EXPLICIT)
    else:
        data[ATTR_DELIVERY] = list(dict.fromkeys([*ensure_list(picked), *ensure_list(control)]))
    return data


VERBOSITY_SUMMARY: Final[str] = "summary"
VERBOSITY_STANDARD: Final[str] = "standard"
VERBOSITY_FULL: Final[str] = "full"
# counts per local day instead of the notifications themselves, and so without a default limit
VERBOSITY_DAILY: Final[str] = "daily"

# time periods ending now, as offered by the Home Assistant Activity view
ARCHIVE_PERIODS: Final[dict[str, dt.timedelta]] = {
    "last_hour": dt.timedelta(hours=1),
    "last_12_hours": dt.timedelta(hours=12),
    "last_day": dt.timedelta(days=1),
    "last_week": dt.timedelta(weeks=1),
    "last_month": dt.timedelta(days=30),
}

# only the fields with a fixed choice of values are checked, the rest are as loose as they were
ENQUIRE_ARCHIVE_SCHEMA: Final[vol.Schema] = vol.Schema(
    {
        vol.Optional("period"): vol.In(ARCHIVE_PERIODS),
        vol.Optional("verbosity"): vol.In((VERBOSITY_SUMMARY, VERBOSITY_STANDARD, VERBOSITY_FULL, VERBOSITY_DAILY)),
        vol.Optional("priority"): vol.All(cv.ensure_list, [vol.Coerce(str)]),
        vol.Optional("after"): cv.datetime,
        vol.Optional("before"): cv.datetime,
    },
    extra=vol.ALLOW_EXTRA,
)


def _loaded_engine(hass: HomeAssistant) -> SupernotifyEngine:
    """The engine of the loaded config entry - there is only ever one - for an action to act on,
    or a ServiceValidationError when it isn't loaded, such as while it starts or after a failed setup."""
    entries: list[SupernotifyConfigEntry] = hass.config_entries.async_loaded_entries(DOMAIN)
    if not entries:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="not_loaded")
    return entries[0].runtime_data


SNOOZE_MAX_MINUTES: Final[int] = 7 * 24 * 60
SNOOZE_REASON: Final[str] = "Action"
# what to snooze, silence or unsnooze, the same for all three actions
SNOOZE_TARGET_FIELDS: Final[dict[vol.Marker, Any]] = {
    vol.Optional("scope", default="everything"): vol.In(SNOOZE_SCOPES),
    vol.Optional("name"): cv.string,
    vol.Optional("person"): cv.entity_domain("person"),
}
# supernotify.snooze, supernotify.silence and supernotify.unsnooze: the command of a mobile action,
# one Home Assistant action each
SNOOZE_ACTIONS: Final[dict[str, tuple[CommandType, vol.Schema]]] = {
    "snooze": (
        CommandType.SNOOZE,
        vol.Schema({
            **SNOOZE_TARGET_FIELDS,
            vol.Optional("minutes"): vol.All(vol.Coerce(int), vol.Range(min=1, max=SNOOZE_MAX_MINUTES)),
            vol.Optional("reason"): cv.string,
        }),
    ),
    "silence": (CommandType.SILENCE, vol.Schema({**SNOOZE_TARGET_FIELDS, vol.Optional("reason"): cv.string})),
    "unsnooze": (CommandType.NORMAL, vol.Schema(SNOOZE_TARGET_FIELDS)),
}

# supernotify.live_start, live_update, live_end and live_status, see live.py
# which live activity: a device, an id, or both, each call naming it as its start did
LIVE_TRACKER_FIELDS: Final[dict[vol.Marker, Any]] = {
    vol.Optional(ATTR_TRACKER_DEVICE_ID): vol.All(cv.string, vol.Length(min=1)),
    vol.Optional(ATTR_TRACKER_ID): vol.All(cv.string, vol.Length(min=1)),
}
LIVE_TRACKER_REQUIRED: Final = cv.has_at_least_one_key(ATTR_TRACKER_DEVICE_ID, ATTR_TRACKER_ID)
LIVE_CONTENT_FIELDS: Final[dict[vol.Marker, Any]] = {
    vol.Optional(ATTR_TITLE): cv.string,
    vol.Optional(ATTR_MESSAGE): cv.string,
    vol.Optional(ATTR_PROGRESS): vol.All(vol.Coerce(int), vol.Range(min=0, max=100)),
    # the action form's picker gives a time with no zone, which is Home Assistant's own
    vol.Optional(ATTR_FINISH_AT): vol.All(cv.datetime, dt_util.as_utc),
    vol.Optional(ATTR_ICON): cv.icon,
    vol.Optional(ATTR_URL): cv.string,
}
LIVE_START_SCHEMA: Final = vol.All(
    vol.Schema({
        **LIVE_TRACKER_FIELDS,
        **LIVE_CONTENT_FIELDS,
        vol.Required(ATTR_MESSAGE): cv.string,
        # targets only on the start, every later call going to the devices it reached
        vol.Optional(ATTR_TARGET): vol.Any(
            vol.All(cv.ensure_list, [cv.string]), {cv.string: vol.Any(cv.string, [cv.string])}
        ),
        vol.Optional(ATTR_STALE_TIMEOUT): vol.All(cv.time_period, cv.positive_timedelta),
        vol.Optional(ATTR_INCLUDE_IDLE_DEVICES): cv.boolean,
        # anything, as checked by parse_source(), where what's invalid doesn't stop the start
        vol.Optional(ATTR_SOURCE): object,
    }),
    LIVE_TRACKER_REQUIRED,
)
LIVE_UPDATE_SCHEMA: Final = vol.All(vol.Schema({**LIVE_TRACKER_FIELDS, **LIVE_CONTENT_FIELDS}), LIVE_TRACKER_REQUIRED)
LIVE_END_SCHEMA: Final = vol.All(
    vol.Schema({
        **LIVE_TRACKER_FIELDS,
        vol.Optional(ATTR_TITLE): cv.string,
        vol.Optional(ATTR_MESSAGE): cv.string,
        vol.Optional(ATTR_GRACE_PERIOD): cv.time_period,
    }),
    LIVE_TRACKER_REQUIRED,
)
LIVE_STATUS_SCHEMA: Final = vol.Schema(LIVE_TRACKER_FIELDS)

ATTR_KIND: Final[str] = "kind"
RESET_OVERRIDES_SCHEMA: Final = vol.Schema({vol.Optional(ATTR_KIND): vol.In(OVERRIDE_KINDS)})
# as for an action registered with no schema, where the default for an admin action is to take no data
ANY_DATA_SCHEMA: Final = vol.Schema({}, extra=vol.ALLOW_EXTRA)


def _json_safe(v: Any) -> Any:  # ruff: ignore[any-type]
    """Config as validated holds Template objects (e.g. a delivery's template conditions), which a
    service response can't serialize: give their source text instead, and lists for tuples/sets."""
    if isinstance(v, Template):
        return v.template
    if isinstance(v, dict):
        return {k: _json_safe(x) for k, x in v.items()}
    if isinstance(v, list | tuple | set):
        return [_json_safe(x) for x in v]
    return v


@callback
def async_setup_actions(hass: HomeAssistant) -> None:
    """Register the supernotify.* actions, once, from async_setup, so they exist whether or not the
    config entry is loaded, and automations using them always validate. Each action looks up the
    loaded entry's engine when called, see _loaded_engine().

    enquire_configuration reports the raw config (SupernotifyEngine.full_config) rather than the
    engine's state, because several of the fields it reports (delivery/transport/archive/dupe_check
    config, the full set of configured scenarios/recipients) are either private on the registries
    after initialize() or lossily reduced to derived values there.
    """
    if hass.services.has_service(DOMAIN, "enquire_configuration"):
        return

    # The actions that give back configuration or what notifications said, or that delete or reset,
    # are for administrators only, as Home Assistant has no other way to limit who calls an action -
    # an automation or script, having no user, can still call them

    @callback
    def action_acknowledge(call: ServiceCall) -> None:
        """Apply a signed-in delivery acknowledgment and retain the transport event."""
        payload = dict(call.data)
        duration = payload.get("snooze_for")
        _loaded_engine(hass).inbox.acknowledge_delivery(
            payload["notification_id"],
            call.context,
            payload.get("person"),
            snooze=payload.get("snooze", False),
            duration=duration,
        )
        if duration is not None:
            payload.update(snooze=True, snooze_for=duration.total_seconds())
        hass.bus.async_fire(EVENT_ACKNOWLEDGED, payload, context=call.context)

    async def action_notify(call: ServiceCall) -> JsonObjectType | None:
        """supernotify.notify - an alternative to notify.supernotify with each option that would
        otherwise be buried in the generic `data:` field promoted to its own schema-checked,
        selector-driven field (see NOTIFY_ACTION_SCHEMA/services.yaml). Also propagates the
        calling action's Context through to deliveries, same as the SuperNotificationService override
        of _async_notify_message_service does for notify.supernotify/notify.<target>.

        `dry_run` is a standard action-data field like priority/force_resend (see ATTR_DRY_RUN) -
        Notification.call_transport() is what actually skips sending, so there's no special case
        for it here. Requesting a response (supports_response=OPTIONAL) returns the notification's
        contents either way.
        """
        engine = _loaded_engine(hass)
        data = merge_delivery_fields(lift_legacy_nested_data(dict(call.data)))
        # extra_data is what Notification knows as `data`, and wins over any same-named key in a legacy `data`
        if extra_data := data.pop(ATTR_EXTRA_DATA, None):
            data[ATTR_DATA] = {**(data.get(ATTR_DATA) or {}), **extra_data}
        message = data.pop(CONF_MESSAGE, "")
        title = data.pop(CONF_TITLE, None)
        target = data.pop(CONF_TARGET, None)
        # custom_target holds identifiers the target selector can't produce (e-mail addresses,
        # phone numbers, Slack ids etc) - merge into target here so nothing downstream needs to
        # know this field exists
        custom_target = ensure_list(data.pop(ATTR_CUSTOM_TARGET, None))
        if custom_target:
            if isinstance(target, dict):
                merged_target = dict(target)
                for category, values in Target(custom_target).targets.items():
                    merged_target[category] = [*ensure_list(merged_target.get(category)), *values]
                target = merged_target
            else:
                target = [*ensure_list(target), *custom_target]
        # camera_entity_id/clip_url/snapshot_url are promoted top-level fields for this action's
        # UI - fold them into media, overriding any same-named key already nested in media: itself
        promoted_media = {
            key: data.pop(key)
            for key in (ATTR_MEDIA_CAMERA_ENTITY_ID, ATTR_MEDIA_CLIP_URL, ATTR_MEDIA_SNAPSHOT_URL)
            if key in data
        }
        if promoted_media:
            # into the first item, the notification's own image, where `media` is a list
            given_media: Any = data.get(ATTR_MEDIA)
            media_items: list[dict[str, Any]] = [dict(m or {}) for m in ensure_list(given_media)] or [{}]
            media_items[0].update(promoted_media)
            data[ATTR_MEDIA] = media_items if isinstance(given_media, list) else media_items[0]
        inbox_only = data.pop("inbox_only", False)
        if inbox_only:
            data["persistent"] = True
            data.setdefault("notification_id", ulid_now())
            if target or data.get("recipients") or data.get("delivery"):
                raise ServiceValidationError("Use pending_for to address an inbox-only message")
        if data.get("persistent") and call.context.user_id:
            user = await hass.auth.async_get_user(call.context.user_id)
            if not user or not user.is_admin:
                raise Unauthorized(context=call.context)
        options = pending_options(data, message, target, engine.inbox)
        if (
            options
            and options["reminder_delivery"]
            and options["reminder_delivery"] not in engine.context.delivery_registry.enabled_deliveries
        ):
            raise ServiceValidationError("Choose an enabled reminder delivery")
        if inbox_only and options:
            revision = ulid_now()
            priority = canonical_priority(data.get("priority", PRIORITY_MEDIUM))
            if priority not in PRIORITY_VALUES:
                raise ServiceValidationError("Choose an inbox priority")
            if data["dry_run"] == DRY_RUN_LIVE:
                engine.keep_pending(options, revision, message, title, priority)
            return {"id": revision, "pending_id": options["notification_id"], "dry_run": data["dry_run"]}
        if options and options["person"] and not target:
            target = options["person"]
        notification = await engine.async_send_message(
            message, title=title, target=target, data=data, context=call.context, pending=options
        )
        return notification.contents() if notification else None

    async def pending_action(call: ServiceCall) -> dict[str, Any]:
        inbox = _loaded_engine(hass).inbox
        operation = PENDING_ACTIONS[call.service]
        if operation == "history":
            items = [i for i in reversed(inbox.history) if inbox.can_access(i.person, call.context)]
            return {"count": len(items), "notifications": [asdict(item) for item in items]}
        if operation == "list":
            items = inbox.visible(
                call.context, call.data.get("priority"), include_snoozed=call.data.get("include_snoozed", False)
            )
            return {"count": len(items), "notifications": [asdict(item) for item in items]}
        if operation == "clear":
            items = inbox.clearable(call.context)
            operation = "dismissed"
        else:
            items = [
                i
                for i in inbox.visible(call.context, include_snoozed=operation != "read")
                if i.notification_id == call.data["notification_id"]
                and ("revision" not in call.data or i.revision == call.data["revision"])
                and (operation != "resumed" or i.status == "snoozed")
            ]
        if operation == "snooze" or call.data.get("snooze") or "snooze_for" in call.data:
            inbox.snooze(items, call.data.get("snooze_for"))
        else:
            inbox.change(items, operation)
        return {"count": len(items)}

    snooze_fields = {vol.Optional("snooze"): cv.boolean, vol.Optional("snooze_for"): INBOX_DURATION}
    for name, operation in PENDING_ACTIONS.items():
        fields: dict[Any, Any] = {}
        if operation == "list":
            fields[vol.Optional("priority")] = vol.In(PRIORITY_VALUES)
            fields[vol.Optional("include_snoozed")] = cv.boolean
        elif operation not in ("clear", "history"):
            fields[vol.Required("notification_id")] = cv.string
            fields[vol.Optional("revision")] = cv.string
            if operation == "acknowledged":
                fields.update(snooze_fields)
            if operation == "snooze":
                fields[vol.Optional("snooze_for")] = INBOX_DURATION
        hass.services.async_register(
            DOMAIN,
            name,
            pending_action,
            schema=vol.Schema(fields),
            supports_response=SupportsResponse.ONLY if operation in ("list", "history") else SupportsResponse.OPTIONAL,
        )

    def supplemental_action_enquire_configuration(_call: ServiceCall) -> dict[str, Any]:
        config = _loaded_engine(hass).full_config
        return redact_secrets(
            _json_safe({
                CONF_DELIVERY: config.get(CONF_DELIVERY, {}),
                CONF_TEMPLATE_PATH: config.get(CONF_TEMPLATE_PATH, None),
                CONF_MEDIA_PATH: config.get(CONF_MEDIA_PATH, None),
                CONF_ARCHIVE: config.get(CONF_ARCHIVE, {}),
                CONF_MOBILE_DISCOVERY: config.get(CONF_MOBILE_DISCOVERY, ()),
                CONF_RECIPIENTS_DISCOVERY: config.get(CONF_RECIPIENTS_DISCOVERY, ()),
                CONF_RECIPIENTS: config.get(CONF_RECIPIENTS, ()),
                CONF_ACTIONS: config.get(CONF_ACTIONS, {}),
                CONF_HOUSEKEEPING: config.get(CONF_HOUSEKEEPING, {}),
                CONF_ACTION_GROUPS: config.get(CONF_ACTION_GROUPS, {}),
                CONF_SCENARIOS: list(config.get(CONF_SCENARIOS, {}).keys()),
                CONF_SCENARIO_CONTROL: config.get(CONF_SCENARIO_CONTROL, {}),
                CONF_TRANSPORTS: config.get(CONF_TRANSPORTS, {}),
                CONF_CAMERAS: config.get(CONF_CAMERAS, {}),
                CONF_DUPE_CHECK: config.get(CONF_DUPE_CHECK, {}),
                CONF_SNOOZE: config.get(CONF_SNOOZE, {}),
            })
        )

    @callback
    def supplemental_action_refresh_entities(_call: ServiceCall) -> None:
        engine = _loaded_engine(hass)
        # a callback, so run in the event loop - it writes entity state
        engine.refresh_entities()

    async def supplemental_action_reset_overrides(call: ServiceCall) -> dict[str, Any]:
        engine = _loaded_engine(hass)
        # a coroutine, so run in the event loop - it writes entity state - and not a callback, as an
        # admin action gives no response from one
        kind: str | None = call.data.get(ATTR_KIND)
        return {"reset": engine.reset_overrides((kind,) if kind else OVERRIDE_KINDS, call.context)}

    def supplemental_action_enquire_implicit_deliveries(_call: ServiceCall) -> dict[str, Any]:
        engine = _loaded_engine(hass)
        return engine.enquire_implicit_deliveries()

    def supplemental_action_enquire_deliveries_by_scenario(_call: ServiceCall) -> dict[str, Any]:
        engine = _loaded_engine(hass)
        return engine.enquire_deliveries_by_scenario()

    def supplemental_action_enquire_last_notification(call: ServiceCall) -> dict[str, Any]:
        engine = _loaded_engine(hass)
        diagnostics = call.data.get("diagnostics", False)
        if engine.last_notification is None or not engine.inbox.can_access(
            engine.last_notification.pending_for, call.context
        ):
            return {}
        return redact_secrets(engine.last_notification.contents(diagnostics=diagnostics))

    async def supplemental_action_enquire_active_scenarios(call: ServiceCall) -> dict[str, Any]:
        engine = _loaded_engine(hass)
        trace = call.data.get("trace", False)
        result: dict[str, Any] = {"scenarios": await engine.enquire_active_scenarios()}
        if trace:
            result["trace"] = await engine.trace_active_scenarios()
        return result

    def supplemental_action_enquire_scenarios(_call: ServiceCall) -> dict[str, Any]:
        engine = _loaded_engine(hass)
        return {"scenarios": engine.enquire_scenarios()}

    async def supplemental_action_enquire_occupancy(_call: ServiceCall) -> dict[str, Any]:
        engine = _loaded_engine(hass)
        return {"scenarios": await engine.enquire_occupancy()}

    def supplemental_action_enquire_snoozes(_call: ServiceCall) -> dict[str, Any]:
        engine = _loaded_engine(hass)
        return {"snoozes": engine.enquire_snoozes()}

    def supplemental_action_clear_snoozes(_call: ServiceCall) -> dict[str, Any]:
        engine = _loaded_engine(hass)
        return {"cleared": engine.clear_snoozes()}

    @callback
    def snooze_command(cmd: CommandType, call: ServiceCall) -> dict[str, Any]:
        """supernotify.snooze, supernotify.silence and supernotify.unsnooze - the same snooze, silence or
        unsnooze as a mobile action, voice sentence or the AI tool, for scripts, automations and dashboards,
        and open to any user, where firing the mobile action event over the API needs an admin. Run in the
        event loop like the others that change state."""
        engine = _loaded_engine(hass)
        scope = SNOOZE_SCOPES[call.data["scope"]]
        name: str | None = call.data.get("name")
        if isinstance(scope, QualifiedTargetType):
            if problem := snooze_name_error(engine, scope, name, cmd):
                raise ServiceValidationError(
                    translation_domain=DOMAIN, translation_key=problem[0], translation_placeholders=problem[1]
                )
        else:
            name = None
        person: str | None = call.data.get("person")
        if person and person not in engine.context.people_registry.people:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="snooze_not_recipient",
                translation_placeholders={"person": person},
            )
        minutes: int | None = call.data.get("minutes")
        snoozer = engine.context.snoozer
        snoozer.register_snooze(
            cmd,
            scope,
            name,
            RecipientType.USER if person else RecipientType.EVERYONE,
            person,
            dt.timedelta(minutes=minutes) if minutes else snoozer.snooze_period,
            reason=call.data.get("reason") or SNOOZE_REASON,
        )
        return {"snoozes": engine.enquire_snoozes()}

    def supplemental_action_enquire_recipients(_call: ServiceCall) -> dict[str, Any]:
        engine = _loaded_engine(hass)
        return {"recipients": engine.enquire_recipients()}

    async def supplemental_action_enquire_archive(call: ServiceCall) -> dict[str, Any]:
        engine = _loaded_engine(hass)
        archive = engine.context.archive
        if not archive.enabled or not archive.archive_directory:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="no_archive_configured",
            )
        notification_id: str | None = call.data.get("id")
        verbosity: str = call.data.get("verbosity") or (VERBOSITY_FULL if notification_id else VERBOSITY_STANDARD)

        def at_verbosity(contents: dict[str, Any]) -> dict[str, Any]:
            if verbosity == VERBOSITY_SUMMARY:
                # delivery_provenance is about half of a summary: it stays at standard and full
                return summarize_notification(engine, contents, include_provenance=False)
            if verbosity == VERBOSITY_STANDARD:
                return {k: v for k, v in contents.items() if k != "debug_trace"}
            return contents

        if notification_id:
            entry = await archive.archive_directory.read_entry(notification_id)
            if entry is None or not engine.inbox.can_access(entry.get("pending_for"), call.context):
                raise ServiceValidationError(
                    translation_domain=DOMAIN,
                    translation_key="archive_entry_not_found",
                    translation_placeholders={"notification_id": notification_id},
                )
            return summarize_by_day([entry]) if verbosity == VERBOSITY_DAILY else at_verbosity(entry)
        daily: bool = verbosity == VERBOSITY_DAILY
        limit: int = int(call.data["limit"]) if "limit" in call.data else (sys.maxsize if daily else 20)
        outcome: str | None = call.data.get("outcome")
        period: str | None = call.data.get("period")
        priority: list[str] | None = call.data.get("priority") or None
        # a date/time given without a time zone is local time
        after: dt.datetime | None = dt_util.as_local(call.data["after"]) if "after" in call.data else None
        before: dt.datetime | None = dt_util.as_local(call.data["before"]) if "before" in call.data else None
        if after is None and period:
            after = dt_util.now() - ARCHIVE_PERIODS[period]
        if daily and "limit" not in call.data:
            # each file read once, then its daily record from memory: a month of archive in a moment
            records = await archive.archive_directory.list_daily_records(
                after=after, before=before, outcome=outcome, priority=priority
            )
            return summarize_by_day(records)
        entries = await archive.archive_directory.list_entries(
            limit=limit, after=after, before=before, outcome=outcome, priority=priority
        )
        entries = [e for e in entries if engine.inbox.can_access(e.get("pending_for"), call.context)]
        if daily:
            return summarize_by_day(entries)
        return {"notifications": [at_verbosity(entry) for entry in entries], "count": len(entries)}

    async def supplemental_action_purge_archive(call: ServiceCall) -> dict[str, Any]:
        engine = _loaded_engine(hass)
        days = call.data.get("days")
        if not engine.context.archive.enabled:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="no_archive_configured",
            )
        purged = await engine.context.archive.cleanup(days=days)
        arch_size = await engine.context.archive.size()
        return {
            "purged": purged,
            "remaining": arch_size,
            "days": engine.context.archive.archive_days if days is None else days,
        }

    async def action_live_start(call: ServiceCall) -> dict[str, Any]:
        return await _loaded_engine(hass).live.start(dict(call.data), call.context)

    async def action_live_update(call: ServiceCall) -> dict[str, Any]:
        return await _loaded_engine(hass).live.update(dict(call.data), call.context)

    async def action_live_end(call: ServiceCall) -> dict[str, Any]:
        return await _loaded_engine(hass).live.end(dict(call.data), call.context)

    async def supplemental_action_live_status(call: ServiceCall) -> dict[str, Any]:
        # a coroutine, as an admin action gives no response from a callback
        return {"live": _loaded_engine(hass).live.status(dict(call.data))}

    async def supplemental_action_purge_media(call: ServiceCall) -> dict[str, Any]:
        engine = _loaded_engine(hass)
        days = call.data.get("days")
        if not engine.context.media_storage.media_path:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="no_media_storage_configured",
            )
        purged = await engine.context.media_storage.cleanup(days=days, force=True)
        size = await engine.context.media_storage.size()
        return {
            "purged": purged,
            "remaining": size,
            "interval": engine.context.media_storage.purge_minute_interval,
            "days": engine.context.media_storage.days if days is None else days,
        }

    hass.services.async_register(
        DOMAIN,
        "acknowledge",
        action_acknowledge,
        schema=vol.Schema({
            vol.Required(ATTR_NOTIFICATION_ID): vol.All(str, vol.Match(r"^[0-7][0-9A-HJKMNP-TV-Z]{25}\Z")),
            vol.Optional("person"): cv.entity_domain("person"),
            vol.Optional("source"): vol.All(str, str.strip, vol.Length(min=1, max=128)),
            **snooze_fields,
        }),
    )
    hass.services.async_register(
        DOMAIN,
        "notify",
        action_notify,
        schema=NOTIFY_ACTION_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    async_register_admin_service(
        hass,
        DOMAIN,
        "enquire_configuration",
        supplemental_action_enquire_configuration,
        schema=ANY_DATA_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        "enquire_implicit_deliveries",
        supplemental_action_enquire_implicit_deliveries,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        "enquire_deliveries_by_scenario",
        supplemental_action_enquire_deliveries_by_scenario,
        supports_response=SupportsResponse.ONLY,
    )
    async_register_admin_service(
        hass,
        DOMAIN,
        "enquire_archive",
        supplemental_action_enquire_archive,
        schema=ENQUIRE_ARCHIVE_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    async_register_admin_service(
        hass,
        DOMAIN,
        "enquire_last_notification",
        supplemental_action_enquire_last_notification,
        schema=ANY_DATA_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        "enquire_active_scenarios",
        supplemental_action_enquire_active_scenarios,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        "enquire_scenarios",
        supplemental_action_enquire_scenarios,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        "enquire_occupancy",
        supplemental_action_enquire_occupancy,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        "enquire_recipients",
        supplemental_action_enquire_recipients,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        "enquire_snoozes",
        supplemental_action_enquire_snoozes,
        supports_response=SupportsResponse.ONLY,
    )
    async_register_admin_service(
        hass,
        DOMAIN,
        "clear_snoozes",
        supplemental_action_clear_snoozes,
        schema=ANY_DATA_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    for action_name, (cmd, schema) in SNOOZE_ACTIONS.items():
        hass.services.async_register(
            DOMAIN,
            action_name,
            callback(partial(snooze_command, cmd)),
            schema=schema,
            supports_response=SupportsResponse.OPTIONAL,
        )
    async_register_admin_service(
        hass,
        DOMAIN,
        "purge_archive",
        supplemental_action_purge_archive,
        schema=ANY_DATA_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    async_register_admin_service(
        hass,
        DOMAIN,
        "purge_media",
        supplemental_action_purge_media,
        schema=ANY_DATA_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    for action_name, handler, live_schema in (
        ("live_start", action_live_start, LIVE_START_SCHEMA),
        ("live_update", action_live_update, LIVE_UPDATE_SCHEMA),
        ("live_end", action_live_end, LIVE_END_SCHEMA),
    ):
        hass.services.async_register(
            DOMAIN, action_name, handler, schema=live_schema, supports_response=SupportsResponse.OPTIONAL
        )
    # gives back what live activities show, so for administrators only
    async_register_admin_service(
        hass,
        DOMAIN,
        "live_status",
        supplemental_action_live_status,
        schema=LIVE_STATUS_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        "refresh_entities",
        supplemental_action_refresh_entities,
        supports_response=SupportsResponse.NONE,
    )
    async_register_admin_service(
        hass,
        DOMAIN,
        "reset_overrides",
        supplemental_action_reset_overrides,
        schema=RESET_OVERRIDES_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )


async def async_describe_configured_names(hass: HomeAssistant, engine: SupernotifyEngine) -> None:
    """Show the deliveries and scenarios configured now in supernotify.notify's description.

    services.yaml can only hold a fixed description, so it's copied and set again with the delivery
    and scenario fields as dropdowns, still taking a typed name. The delivery field is pre-filled
    with the implicit deliveries - what's used when it's left out - to add to or take from - and
    offers only deliveries with `default` or `explicit` inclusion, not scenario-only ones. Tuning
    deliveries, which needs a mapping, has its own free-form Delivery Control field - see
    merge_delivery_fields().
    Names and descriptions still come from the translations, which are looked up by field.
    Called on every config entry setup, so a reload picks up changed names.
    """
    integration = await async_get_integration(hass, DOMAIN)
    services: dict[str, Any] = await hass.async_add_executor_job(
        load_yaml_dict, str(integration.file_path / "services.yaml")
    )
    notify: dict[str, Any] = services["notify"]
    fields: dict[str, Any] = notify["fields"]
    if deliveries := list(engine.context.delivery_registry.choosable_deliveries):
        fields[ATTR_DELIVERY]["selector"] = {"select": {"options": deliveries, "multiple": True, "custom_value": True}}
        fields[ATTR_DELIVERY]["default"] = [d.name for d in engine.context.delivery_registry.implicit_deliveries]
    if scenarios := list(engine.context.scenario_registry.scenarios):
        for field in (ATTR_SCENARIOS_REQUIRE, ATTR_SCENARIOS_APPLY, ATTR_SCENARIOS_CONSTRAIN):
            fields["scenarios"]["fields"][field]["selector"] = {
                "select": {"options": scenarios, "multiple": True, "custom_value": True}
            }
    async_set_service_schema(hass, DOMAIN, "notify", notify)
