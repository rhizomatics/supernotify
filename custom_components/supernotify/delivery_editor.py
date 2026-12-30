"""Websocket API for editing the `delivery:` YAML section from a frontend (issue #337)

The YAML stays the single source of truth and can still be edited by hand. Three admin-only
commands, deliveries only:

- `supernotify/delivery/get` - the deliveries as written in the file, where they live, a
  revision hash of that file and a description of the fields for a form
- `supernotify/delivery/validate` - the same validation as at startup, plus a check that each
  delivery's transport is loaded; writes nothing
- `supernotify/delivery/save` - validates, refuses if the file changed on disk since `get`,
  backs up the current file if it loads, rewrites only the deliveries that changed, then reloads;
  if the reload fails the previous file is put back and reloaded, so a bad save changes nothing

Only the text of a changed delivery is rewritten, from its key line to its last line of content,
so comments and commented-out blocks between deliveries, and every other line of the file, are
left byte for byte. Comments inside a changed delivery are lost, which `get` flags per delivery
so the editor can warn first.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

import yaml
from homeassistant import config as conf_util
from homeassistant.components import websocket_api
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.reload import async_integration_yaml_config
from homeassistant.util import dt as dt_util
from homeassistant.util.file import write_utf8_file_atomic

from . import DOMAIN, KEY_YAML_CONFIG
from .compat import vol
from .const import CONF_DELIVERY, CONF_TRANSPORT
from .delivery import DeliveryProvenance
from .schema import DELIVERY_SCHEMA

if TYPE_CHECKING:
    from homeassistant.components.websocket_api import ActiveConnection

    from .notify import SupernotifyEngine

_LOGGER = logging.getLogger(__name__)

WS_GET = "supernotify/delivery/get"
WS_VALIDATE = "supernotify/delivery/validate"
WS_SAVE = "supernotify/delivery/save"

BACKUP_DIR = "supernotify/backups"
BACKUP_KEEP = 5
KEY_SAVE_LOCK = "delivery_editor_lock"

# YAML tags kept as markers rather than resolved, so a secret is never sent to the frontend and
# is written back as the same tag. In JSON each is a one-key object, eg {"!secret": "smtp_password"}
KEPT_TAGS = ("!secret", "!env_var", "!include")
# PyYAML quotes every scalar with an explicit tag; unquote the simple ones, as people write them
_QUOTED_TAG = re.compile(r"(!secret|!env_var|!include) '([\w./-]+)'$")

ERR_NOT_EDITABLE = "not_editable"
ERR_CHANGED_ON_DISK = "changed_on_disk"
ERR_INVALID = "invalid"
ERR_RELOAD_FAILED = "reload_failed"


class DeliveryEditorError(HomeAssistantError):
    """A save refused or undone, with a websocket error code"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class TaggedScalar:
    """A `!secret name` style value, kept as written"""

    tag: str
    value: str


class _RawLoader(yaml.SafeLoader):
    """Reads deliveries as written: templates stay strings, kept tags stay markers"""


class _RawDumper(yaml.SafeDumper):
    """Writes a changed delivery back, with the same settings as Home Assistant's own dump()"""

    def increase_indent(self, flow: bool = False, indentless: bool = False) -> None:
        # list items indented under their key, as most hand-written YAML has them
        super().increase_indent(flow, False)


def _construct_tagged(loader: yaml.SafeLoader, node: yaml.Node) -> TaggedScalar:
    if not isinstance(node, yaml.ScalarNode):
        raise yaml.constructor.ConstructorError(None, None, f"{node.tag} takes a single value", node.start_mark)
    return TaggedScalar(node.tag, str(loader.construct_scalar(node)))


def _represent_tagged(dumper: yaml.SafeDumper, data: TaggedScalar) -> yaml.Node:
    return dumper.represent_scalar(data.tag, data.value)


def _represent_str(dumper: yaml.SafeDumper, data: str) -> yaml.Node:
    # multi-line templates read better as block literals
    if "\n" in data:
        return dumper.represent_scalar("tag:yaml.org,2002:str", data, style="|")
    return dumper.represent_scalar("tag:yaml.org,2002:str", data)


for _tag in KEPT_TAGS:
    _RawLoader.add_constructor(_tag, _construct_tagged)
_RawDumper.add_representer(TaggedScalar, _represent_tagged)
_RawDumper.add_representer(str, _represent_str)


def to_json(value: object) -> object:
    """Deliveries as read from the file, made safe to send over the websocket"""
    if isinstance(value, TaggedScalar):
        return {value.tag: value.value}
    if isinstance(value, dict):
        return {str(k): to_json(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_json(v) for v in value]
    if isinstance(value, Enum):
        return value.value
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    # dates and times YAML resolved implicitly
    return str(value)


def from_json(value: object) -> object:
    """Deliveries from the frontend, with kept tags turned back into markers"""
    if isinstance(value, dict):
        if len(value) == 1:
            (key, inner), *_ = value.items()
            if key in KEPT_TAGS and isinstance(inner, str):
                return TaggedScalar(key, inner)
        return {k: from_json(v) for k, v in value.items()}
    if isinstance(value, list):
        return [from_json(v) for v in value]
    return value


def deliveries_from_json(deliveries: dict[str, Any]) -> dict[str, Any]:
    """from_json() for the whole delivery mapping"""
    return cast("dict[str, Any]", from_json(deliveries))


def _for_validation(value: object) -> object:
    """A kept tag can't be resolved without the secrets, so validate its name in its place"""
    if isinstance(value, TaggedScalar):
        return value.value
    if isinstance(value, dict):
        return {k: _for_validation(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_for_validation(v) for v in value]
    return value


def render_delivery(name: str, config: object, indent: int) -> list[str]:
    """One delivery as YAML lines, indented to sit alongside the others"""
    text = yaml.dump(
        {name: config}, Dumper=_RawDumper, default_flow_style=False, allow_unicode=True, sort_keys=False
    ).replace(": null\n", ":\n")
    pad = " " * indent
    return [_QUOTED_TAG.sub(r"\1 \2", f"{pad}{line}") if line.strip() else line for line in text.splitlines()]


def revision_of(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _indent_of(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _is_content(line: str) -> bool:
    stripped = line.strip()
    return bool(stripped) and not stripped.startswith("#")


def has_inline_comment(line: str) -> bool:
    """A `#` starting a comment after some content, outside any quotes"""
    quote: str | None = None
    previous = " "
    for char in line:
        if quote:
            if char == quote:
                quote = None
        elif char in "'\"":
            quote = char
        elif char == "#" and previous in " \t":
            return True
        previous = char
    return False


@dataclass
class DeliveryBlock:
    """Where the deliveries are written, and the text span of each one"""

    editable: bool
    reason: str | None = None
    path: Path | None = None
    text: str = ""
    revision: str | None = None
    indent: int = 0
    newline: str = "\n"
    # line index ranges [start, end), in file order
    spans: dict[str, tuple[int, int]] = field(default_factory=dict)
    raw: dict[str, Any] = field(default_factory=dict)
    with_comments: list[str] = field(default_factory=list)

    @property
    def lines(self) -> list[str]:
        return self.text.splitlines()

    def rewrite(self, deliveries: dict[str, Any]) -> tuple[str, list[str]]:
        """The file with only the changed, added and removed deliveries rewritten"""
        lines = self.lines
        changed: list[str] = []
        added = [name for name in deliveries if name not in self.spans]
        if added:
            # after the last delivery's own lines, so any comments that follow stay after it,
            # and before the edits below, which only touch lines above this point
            at = max(end for _start, end in self.spans.values())
            new_lines: list[str] = []
            for name in added:
                new_lines.extend(render_delivery(name, deliveries[name], self.indent))
                changed.append(name)
            lines[at:at] = new_lines
        # bottom to top, so earlier spans keep their line numbers
        for name, (start, end) in sorted(self.spans.items(), key=lambda item: item[1][0], reverse=True):
            if name not in deliveries:
                del lines[start:end]
                # don't leave two blank lines where the delivery was
                if 0 < start < len(lines) and not lines[start].strip() and not lines[start - 1].strip():
                    del lines[start]
                changed.append(name)
            elif deliveries[name] != self.raw.get(name):
                lines[start:end] = render_delivery(name, deliveries[name], self.indent)
                changed.append(name)
        trailing = self.newline if self.text.endswith(("\n", "\r")) else ""
        return self.newline.join(lines) + trailing, sorted(changed)


def _not_editable(reason: str, path: Path | None = None) -> DeliveryBlock:
    return DeliveryBlock(editable=False, reason=reason, path=path)


def analyse_block(path: Path, text: str, key_lines: dict[str, int], parent_key_line: int | None) -> DeliveryBlock:
    """Find each delivery's span in the file text

    key_lines are the 1-based lines of each delivery's name, as Home Assistant's YAML loader
    recorded them; parent_key_line is the line of the `delivery:` key itself when it is in the
    same file (an inline block), or None when the deliveries are a whole included file.
    """
    lines = text.splitlines()
    starts = sorted(line - 1 for line in key_lines.values())
    if not starts or starts[-1] >= len(lines):
        return _not_editable("the file has changed since it was loaded", path)
    if parent_key_line is not None and parent_key_line - 1 >= starts[0]:
        return _not_editable("deliveries written in flow style", path)
    if len(set(starts)) != len(starts):
        return _not_editable("several deliveries on one line", path)
    indent = _indent_of(lines[starts[0]])
    if any(_indent_of(lines[start]) != indent for start in starts):
        return _not_editable("deliveries are not all at the same indent", path)

    # the block ends at the first line of content less indented than the deliveries
    region_end = len(lines)
    for index in range(starts[-1] + 1, len(lines)):
        if _is_content(lines[index]) and _indent_of(lines[index]) < indent:
            region_end = index
            break

    spans: dict[str, tuple[int, int]] = {}
    by_start = {line - 1: name for name, line in key_lines.items()}
    for position, start in enumerate(starts):
        limit = starts[position + 1] if position + 1 < len(starts) else region_end
        end = start + 1
        for index in range(start + 1, limit):
            if _is_content(lines[index]):
                if _indent_of(lines[index]) <= indent:
                    return _not_editable(f"unexpected line {index + 1} inside the deliveries", path)
                end = index + 1
        spans[by_start[start]] = (start, end)

    region = "\n".join(
        line[indent:] if line[:indent].strip() == "" else line.lstrip() for line in lines[starts[0] : region_end]
    )
    try:
        if any(getattr(event, "anchor", None) or isinstance(event, yaml.AliasEvent) for event in yaml.parse(region)):
            return _not_editable("deliveries use YAML anchors or aliases", path)
        raw = yaml.load(region, Loader=_RawLoader)  # ruff: ignore[unsafe-yaml-load]  # nosec B506: _RawLoader is a SafeLoader with three scalar tags added
    except yaml.YAMLError as e:
        return _not_editable(f"deliveries could not be read as written: {e}", path)
    if not isinstance(raw, dict) or set(raw) != set(spans):
        return _not_editable("deliveries could not be matched to their lines", path)

    with_comments = [
        name
        for name, (start, end) in spans.items()
        if any(
            (line.strip().startswith("#") and index > start) or (_is_content(line) and has_inline_comment(line))
            for index, line in enumerate(lines[start:end], start)
        )
    ]
    return DeliveryBlock(
        editable=True,
        path=path,
        text=text,
        revision=revision_of(text),
        indent=indent,
        newline="\r\n" if "\r\n" in text else "\n",
        spans=spans,
        raw=raw,
        with_comments=sorted(with_comments),
    )


def _read_text(path: Path) -> str:
    with path.open(encoding="utf-8", newline="") as file:
        return file.read()


async def async_locate_block(hass: HomeAssistant) -> DeliveryBlock:
    """Load the configuration as Home Assistant does, and find which file holds the deliveries"""
    try:
        config = await conf_util.async_hass_config_yaml(hass)
    except HomeAssistantError as e:
        return _not_editable(f"configuration could not be loaded: {e}")
    supernotify = config.get(DOMAIN)
    if not isinstance(supernotify, dict):
        return _not_editable("no supernotify: section in the configuration")
    parent_key = next((key for key in supernotify if key == CONF_DELIVERY), None)
    deliveries = supernotify.get(CONF_DELIVERY)
    if parent_key is None or not isinstance(deliveries, dict) or not deliveries:
        return _not_editable("no deliveries in the supernotify: section")

    files = {getattr(key, "__config_file__", None) for key in deliveries}
    if len(files) != 1 or None in files:
        return _not_editable("deliveries are spread across several files")
    path = Path(str(files.pop()))
    key_lines: dict[str, int] = {}
    for key in deliveries:
        line = getattr(key, "__line__", None)
        if not isinstance(line, int):
            return _not_editable("deliveries could not be matched to their lines", path)
        key_lines[str(key)] = line
    parent_line = getattr(parent_key, "__line__", None)
    inline = getattr(parent_key, "__config_file__", None) == str(path) and isinstance(parent_line, int)
    text = await hass.async_add_executor_job(_read_text, path)
    return analyse_block(path, text, key_lines, parent_line if inline else None)


def _engine(hass: HomeAssistant) -> SupernotifyEngine | None:
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.state is ConfigEntryState.LOADED:
            return entry.runtime_data  # type: ignore[no-any-return]
    return None


def loaded_transports(hass: HomeAssistant) -> list[str] | None:
    engine = _engine(hass)
    if engine is None:
        return None
    return sorted(engine.context.delivery_registry.transports)


def ui_deliveries(hass: HomeAssistant) -> dict[str, str]:
    """Deliveries that don't come from the YAML, for the editor to show read-only"""
    engine = _engine(hass)
    if engine is None:
        return {}
    return {
        name: str(delivery.provenance)
        for name, delivery in engine.context.delivery_registry.deliveries.items()
        if delivery.provenance != DeliveryProvenance.CONFIG
    }


def _plain(value: object) -> object:
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value


def _serialize(schema: vol.Schema) -> list[dict[str, Any]]:
    """Describe a schema as the field list config flows send to the frontend"""
    if vol.Schema.__module__.startswith("probatio"):  # Home Assistant 2026.10 onwards
        import probatio

        return cast("list[dict[str, Any]]", probatio.to_field_list(schema, custom_serializer=cv.custom_serializer))
    import voluptuous_serialize  # type: ignore[import-not-found,unused-ignore]  # ty: ignore[import-not-found]

    return cast("list[dict[str, Any]]", voluptuous_serialize.convert(schema, custom_serializer=cv.custom_serializer))


def describe_fields(transports: list[str] | None) -> list[dict[str, Any]]:
    """The delivery fields for a form, from the schema itself where it can be described,
    otherwise as free-form objects (data, options, conditions, target and the like)"""
    fields: list[dict[str, Any]] = []
    inner = DELIVERY_SCHEMA.validators[-1]
    for key, validator in inner.schema.items():
        name = str(key)
        try:
            described = _serialize(vol.Schema({key: validator}))[0]
        except Exception:  # custom validators can't be described, and that's expected
            described = {"name": name, "type": "object", "required": isinstance(key, vol.Required)}
        if name == CONF_TRANSPORT and transports is not None:
            described = {**described, "type": "select", "options": [[t, t] for t in transports]}
        fields.append(cast("dict[str, Any]", _plain(described)))
    return fields


def validate_deliveries(deliveries: object, transports: list[str] | None) -> dict[str, list[dict[str, str]]]:
    """Errors by delivery name, each with the path of the field and a message"""
    if not isinstance(deliveries, dict):
        return {"": [{"path": "", "message": "deliveries must be a mapping of name to delivery"}]}
    errors: dict[str, list[dict[str, str]]] = {}
    for name, config in deliveries.items():
        found: list[dict[str, str]] = []
        if not isinstance(name, str) or not name.strip():
            found.append({"path": "", "message": "a delivery needs a name"})
        try:
            DELIVERY_SCHEMA(_for_validation(config))
        except vol.MultipleInvalid as e:
            found.extend({"path": ".".join(str(p) for p in err.path), "message": err.msg} for err in e.errors)
        except vol.Invalid as e:
            found.append({"path": ".".join(str(p) for p in e.path), "message": e.msg})
        transport = config.get(CONF_TRANSPORT) if isinstance(config, dict) else None
        if transports is not None and isinstance(transport, str) and transport not in transports and not found:
            found.append({"path": CONF_TRANSPORT, "message": f"transport {transport} is not loaded"})
        if found:
            errors[str(name)] = found
    return errors


def _backups_for(backup_dir: Path, stem: str) -> list[Path]:
    return sorted(backup_dir.glob(f"{stem}.*.yaml"))


def write_backup(backup_dir: Path, source: Path, text: str, stamp: str) -> Path | None:
    """Keep a copy of a file that loaded, at most BACKUP_KEEP per file, oldest dropped first

    Only working files are backed up, and an unchanged one isn't backed up again, so the newest
    working copy is never rotated out by repeated saves"""
    backup_dir.mkdir(parents=True, exist_ok=True)
    existing = _backups_for(backup_dir, source.stem)
    if existing and _read_text(existing[-1]) == text:
        return None
    backup = backup_dir / f"{source.stem}.{stamp}.yaml"
    write_utf8_file_atomic(str(backup), text)
    for old in _backups_for(backup_dir, source.stem)[:-BACKUP_KEEP]:
        old.unlink()
    return backup


def _write(path: Path, text: str) -> None:
    write_utf8_file_atomic(str(path), text)


async def _async_config_loads(hass: HomeAssistant) -> dict[str, Any] | None:
    """The validated `supernotify:` section as on disk now, or None if it doesn't load"""
    try:
        config = await async_integration_yaml_config(hass, DOMAIN, raise_on_failure=True)
    except Exception as e:  # any failure to load means the file isn't a working one
        _LOGGER.warning("SUPERNOTIFY delivery editor: configuration does not load: %s", e)
        return None
    return cast("dict[str, Any]", config.get(DOMAIN, {}))


async def _async_apply(hass: HomeAssistant, yaml_config: dict[str, Any]) -> bool:
    """Reload every entry with this YAML section, True if they all came back loaded"""
    hass.data.setdefault(DOMAIN, {})[KEY_YAML_CONFIG] = yaml_config
    ok = True
    for entry in hass.config_entries.async_entries(DOMAIN):
        try:
            await hass.config_entries.async_reload(entry.entry_id)
        except Exception:
            _LOGGER.exception("SUPERNOTIFY delivery editor: reload failed")
            ok = False
        if entry.state is not ConfigEntryState.LOADED:
            ok = False
    return ok


async def async_save(hass: HomeAssistant, deliveries: dict[str, Any], revision: str) -> dict[str, Any]:
    """Validate, write, reload, and put the previous file back if that reload fails

    Raises DeliveryEditorError, carrying one of the ERR_* codes, when it refuses or undoes the save"""
    block = await async_locate_block(hass)
    if not block.editable or block.path is None:
        raise DeliveryEditorError(ERR_NOT_EDITABLE, block.reason or "deliveries can't be edited")
    if block.revision != revision:
        raise DeliveryEditorError(ERR_CHANGED_ON_DISK, f"{block.path.name} changed on disk, reload it before saving")
    if not deliveries:
        raise DeliveryEditorError(ERR_INVALID, "at least one delivery is needed")
    errors = validate_deliveries(deliveries, loaded_transports(hass))
    if errors:
        summary = "; ".join(
            f"{name}: {err['path'] or name} {err['message']}" for name, errs in errors.items() for err in errs
        )
        raise DeliveryEditorError(ERR_INVALID, f"deliveries are not valid - {summary}")

    new_text, changed = block.rewrite(deliveries)
    if not changed:
        return {"revision": block.revision, "changed": [], "backup": None}

    backup: Path | None = None
    if await _async_config_loads(hass) is not None:
        stamp = dt_util.now().strftime("%Y%m%d-%H%M%S")
        backup = await hass.async_add_executor_job(
            write_backup, Path(hass.config.path(BACKUP_DIR)), block.path, block.text, stamp
        )

    await hass.async_add_executor_job(_write, block.path, new_text)
    new_config = await _async_config_loads(hass)
    applied = new_config is not None
    if new_config is not None and await _async_apply(hass, new_config):
        _LOGGER.info("SUPERNOTIFY delivery editor: saved %s to %s", ", ".join(changed), block.path)
        return {
            "revision": revision_of(new_text),
            "changed": changed,
            "backup": _relative(hass, backup),
        }

    _LOGGER.warning("SUPERNOTIFY delivery editor: new deliveries did not load, putting %s back", block.path)
    await hass.async_add_executor_job(_write, block.path, block.text)
    # the running entries only need reloading back if they were reloaded with the new file
    if applied and (old_config := await _async_config_loads(hass)) is not None:
        await _async_apply(hass, old_config)
    raise DeliveryEditorError(ERR_RELOAD_FAILED, "the new deliveries did not load, the previous file has been put back")


def _relative(hass: HomeAssistant, path: Path | None) -> str | None:
    """A path as shown to the user, relative to the configuration directory when it's inside it"""
    if path is None:
        return None
    return str(path.relative_to(hass.config.config_dir)) if path.is_relative_to(hass.config.config_dir) else str(path)


@websocket_api.require_admin
@websocket_api.websocket_command({vol.Required("type"): WS_GET})
@websocket_api.async_response
async def websocket_get(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    block = await async_locate_block(hass)
    transports = loaded_transports(hass)
    connection.send_result(
        msg["id"],
        {
            "editable": block.editable,
            "reason": block.reason,
            "file": _relative(hass, block.path),
            "revision": block.revision,
            "deliveries": to_json(block.raw),
            "with_comments": block.with_comments,
            "transports": transports,
            "fields": describe_fields(transports),
            "ui_deliveries": ui_deliveries(hass),
        },
    )


@websocket_api.require_admin
@websocket_api.websocket_command({vol.Required("type"): WS_VALIDATE, vol.Required("deliveries"): dict})
@callback
def websocket_validate(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    errors = validate_deliveries(deliveries_from_json(msg["deliveries"]), loaded_transports(hass))
    connection.send_result(msg["id"], {"valid": not errors, "errors": errors})


@websocket_api.require_admin
@websocket_api.websocket_command({
    vol.Required("type"): WS_SAVE,
    vol.Required("deliveries"): dict,
    vol.Required("revision"): str,
})
@websocket_api.async_response
async def websocket_save(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    lock: asyncio.Lock = hass.data.setdefault(DOMAIN, {}).setdefault(KEY_SAVE_LOCK, asyncio.Lock())
    async with lock:
        try:
            result = await async_save(hass, deliveries_from_json(msg["deliveries"]), msg["revision"])
        except DeliveryEditorError as e:
            connection.send_error(msg["id"], e.code, e.message)
            return
    connection.send_result(msg["id"], result)


@callback
def async_register_commands(hass: HomeAssistant) -> None:
    websocket_api.async_register_command(hass, websocket_get)
    websocket_api.async_register_command(hass, websocket_validate)
    websocket_api.async_register_command(hass, websocket_save)
