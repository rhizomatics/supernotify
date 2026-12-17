"""What asked for a notification or live activity, and what it's about, as given by the caller in `source`

Kept apart from Home Assistant's context, which ties together what ran. Nothing here is worked out
from a context or a trace, so there's only a source where the caller gives one.

What the caller says isn't trusted, as it's often templated from an event that started outside Home
Assistant, and ends up in web pages, templates and the replies to AI agents. So everything kept is a
short identifier in a known form, or a name with anything that could be markup, a template or a new
line taken out. A part that isn't valid is left out, rather than stop what's being sent.
"""

from __future__ import annotations

import datetime as dt
import logging
import re
import unicodedata
from typing import TYPE_CHECKING, Any

import homeassistant.util.dt as dt_util
from homeassistant.const import ATTR_ENTITY_ID, ATTR_NAME
from homeassistant.core import valid_domain, valid_entity_id
from homeassistant.helpers import config_validation as cv

from .compat import vol

if TYPE_CHECKING:
    from collections.abc import Callable

    from homeassistant.core import State

    from .hass_api import HomeAssistantAPI

_LOGGER = logging.getLogger(__name__)

type Source = dict[str, dict[str, str]]

ATTR_CALLER = "caller"
ATTR_ORIGIN = "origin"
ATTR_EXTERNAL_EVENT = "external_event"
ATTR_EVENT = "event"

ATTR_INTEGRATION = "integration"
ATTR_ENTITY_NAME = "entity_name"
ATTR_AREA_NAME = "area_name"
ATTR_SYSTEM = "system"
ATTR_TYPE = "type"
ATTR_ID = "id"
ATTR_EVENT_ID = "event_id"
ATTR_TIME_FIRED = "time_fired"

# Home Assistant's own limits for an integration's domain, an event type and an entity_id
MAX_IDENTIFIER = 64
MAX_ENTITY_ID = 255
MAX_EXTERNAL_ID = 128
MAX_NAME = 100

IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]*")
# punctuation common in names, without any that can start markup, an attribute, a link or a template
NAME_PUNCTUATION = frozenset(" '’-_.,&()#+:°!")


def _identifier(max_length: int, valid: Callable[[str], Any] = IDENTIFIER.fullmatch) -> Callable[[Any], str]:
    def validate(value: Any) -> str:  # ruff: ignore[any-type]
        # an id that's all digits can be a number by the time it gets here
        if isinstance(value, bool) or not isinstance(value, str | int | float):
            raise vol.Invalid("must be text")
        text: str = str(value).strip()
        if len(text) > max_length:
            raise vol.Invalid(f"is longer than {max_length} characters")
        if not valid(text):
            raise vol.Invalid("has characters or a form that aren't allowed")
        return text

    return validate


def clean_name(value: Any) -> str:  # ruff: ignore[any-type]
    """A name on one line, of letters, numbers, emoji and everyday punctuation in any language"""
    if not isinstance(value, str):
        return ""
    allowed: str = "".join(
        c if c in NAME_PUNCTUATION or unicodedata.category(c)[0] in "LMN" or unicodedata.category(c) == "So" else " "
        for c in value[: MAX_NAME * 2]
    )
    return " ".join(allowed.split())[:MAX_NAME].strip()


def _time_fired(value: Any) -> str:  # ruff: ignore[any-type]
    fired: dt.datetime = cv.datetime(value)
    if fired.tzinfo is None:
        fired = fired.replace(tzinfo=dt_util.get_default_time_zone())
    return fired.isoformat()


_ENDPOINT_SCHEMA = vol.Schema({
    vol.Optional(ATTR_INTEGRATION): vol.All(vol.Lower, _identifier(MAX_IDENTIFIER, valid_domain)),
    vol.Optional(ATTR_ENTITY_ID): vol.All(vol.Lower, _identifier(MAX_ENTITY_ID, valid_entity_id)),
    vol.Optional(ATTR_NAME): clean_name,
})

SOURCE_SCHEMAS: dict[str, vol.Schema] = {
    ATTR_CALLER: _ENDPOINT_SCHEMA,
    ATTR_ORIGIN: _ENDPOINT_SCHEMA,
    # a pointer to an event in another system, such as Frigate, and not what the event said
    ATTR_EXTERNAL_EVENT: vol.Schema({
        vol.Required(ATTR_SYSTEM): _identifier(MAX_IDENTIFIER),
        vol.Required(ATTR_ID): _identifier(MAX_EXTERNAL_ID),
        vol.Optional(ATTR_TYPE): _identifier(MAX_IDENTIFIER),
    }),
    # a Home Assistant event
    ATTR_EVENT: vol.Schema({
        vol.Required(ATTR_EVENT_ID): _identifier(MAX_IDENTIFIER),
        vol.Optional(ATTR_TIME_FIRED): _time_fired,
    }),
}

_ENDPOINT_KEYS = (ATTR_INTEGRATION, ATTR_ENTITY_ID, ATTR_NAME, ATTR_ENTITY_NAME, ATTR_AREA_NAME)
_ALL_KEYS: dict[str, tuple[str, ...]] = {
    ATTR_CALLER: _ENDPOINT_KEYS,
    ATTR_ORIGIN: _ENDPOINT_KEYS,
    ATTR_EXTERNAL_EVENT: (ATTR_SYSTEM, ATTR_TYPE, ATTR_ID),
    ATTR_EVENT: (ATTR_EVENT_ID, ATTR_TIME_FIRED),
}


def _without_empty(values: dict[Any, Any]) -> dict[Any, Any]:
    """Leaves out what a template with nothing to say renders to"""
    return {
        k: v
        for k, v in values.items()
        if v is not None
        and not (isinstance(v, str) and not v.strip())
        and not (isinstance(v, dict | list | tuple) and not v)
    }


def _as_blocks(value: Any) -> dict[Any, Any]:  # ruff: ignore[any-type]
    """The short forms, a string or a single mapping, as the blocks they stand for"""
    if isinstance(value, str):
        value = {ATTR_ENTITY_ID if "." in value else ATTR_INTEGRATION: value}
    blocks: dict[Any, Any] = _without_empty(value)
    if ATTR_CALLER in blocks or ATTR_ORIGIN in blocks:
        return blocks
    # the integration is what's calling, and the entity and name are what it's calling about
    for block, keys in ((ATTR_CALLER, (ATTR_INTEGRATION,)), (ATTR_ORIGIN, (ATTR_ENTITY_ID, ATTR_NAME))):
        if endpoint := {k: blocks.pop(k) for k in keys if k in blocks}:
            blocks[block] = endpoint
    return blocks


def _add_registered(endpoint: dict[str, str], hass_api: HomeAssistantAPI) -> None:
    """Adds what Home Assistant knows of the entity now, as it can be renamed, moved or removed later"""
    entity_id: str = endpoint[ATTR_ENTITY_ID]
    if ATTR_INTEGRATION not in endpoint:
        platform: str | None = hass_api.platform_for_entity(entity_id)
        if isinstance(platform, str) and len(platform) <= MAX_IDENTIFIER and valid_domain(platform):
            endpoint[ATTR_INTEGRATION] = platform
    state: State | None = hass_api.get_state(entity_id)
    if entity_name := clean_name(state.name if state else None):
        endpoint[ATTR_ENTITY_NAME] = entity_name
    if area_name := clean_name(hass_api.area_name_for_entity(entity_id)):
        endpoint[ATTR_AREA_NAME] = area_name


def parse_source(value: Any, hass_api: HomeAssistantAPI) -> Source:  # ruff: ignore[any-type]
    """The `source` of a call in its full form, with only the blocks that have something in them"""
    if not value:
        return {}
    if not isinstance(value, str | dict):
        _LOGGER.warning("SUPERNOTIFY Ignoring source, which must be text or a mapping")
        return {}
    blocks: dict[Any, Any] = _as_blocks(value)
    source: Source = {}
    for key in blocks.keys() - SOURCE_SCHEMAS.keys():
        # logged as a repr, cut short, so that what's logged stays on its own line
        _LOGGER.warning("SUPERNOTIFY Ignoring unknown %.80r in source", key)
    for key, schema in SOURCE_SCHEMAS.items():
        if key not in blocks:
            continue
        block: Any = blocks[key]
        try:
            if isinstance(block, dict) and not (block := _without_empty(block)):
                continue
            if valid := _without_empty(schema(block)):
                source[key] = valid
        except vol.Invalid as e:
            _LOGGER.warning("SUPERNOTIFY Ignoring invalid %s in source: %.200r", key, str(e))
    for key in (ATTR_CALLER, ATTR_ORIGIN):
        if ATTR_ENTITY_ID in source.get(key, {}):
            _add_registered(source[key], hass_api)
    return source


def condition_source(source: Source | None) -> dict[str, dict[str, str | None]]:
    """Every block and key, `None` where not given, so a condition can use any of them without checking first"""
    return {block: {key: (source or {}).get(block, {}).get(key) for key in keys} for block, keys in _ALL_KEYS.items()}
