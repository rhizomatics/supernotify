"""The websocket backend of the YAML delivery editor, issue #337"""

from __future__ import annotations

from datetime import date
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

import pytest
from homeassistant import config as conf_util
from homeassistant.config_entries import ConfigEntryState
from homeassistant.setup import async_setup_component

from conftest import DummyNotificationService
from custom_components.supernotify import DOMAIN
from custom_components.supernotify.delivery_editor import (
    BACKUP_KEEP,
    ERR_NOT_EDITABLE,
    DeliveryEditorError,
    TaggedScalar,
    analyse_block,
    async_save,
    deliveries_from_json,
    has_inline_comment,
    loaded_transports,
    to_json,
    ui_deliveries,
    validate_deliveries,
    write_backup,
)

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from tests.components.supernotify.ha_testing import WebSocketGenerator

SUPERNOTIFY_YAML = """\
# my notifications
delivery:
  # the doorbell one
  chime_like:
    transport: generic
    action: notify.dummy   # keep this one
    data:
      priority: high
  # old_sms:
  #   transport: sms

  plain:
    transport: generic
    action: notify.dummy
    message: "{{ 'hello' }}"

  secret_one:
    transport: generic
    action: notify.dummy
    data:
      token: !secret dummy_token

scenarios: {}
"""


def _write_config(tmp_path: Path, supernotify_yaml: str = SUPERNOTIFY_YAML) -> Path:
    (tmp_path / "configuration.yaml").write_text("homeassistant:\nsupernotify: !include supernotify.yaml\n")
    (tmp_path / "secrets.yaml").write_text("dummy_token: not-for-the-frontend\n")
    target = tmp_path / "supernotify.yaml"
    target.write_text(supernotify_yaml)
    return target


async def _setup(hass: HomeAssistant, tmp_path: Path, supernotify_yaml: str = SUPERNOTIFY_YAML) -> Path:
    hass.config.config_dir = str(tmp_path)
    target = _write_config(tmp_path, supernotify_yaml)
    config = await conf_util.async_hass_config_yaml(hass)
    assert await async_setup_component(hass, DOMAIN, {DOMAIN: config[DOMAIN]})
    await hass.async_block_till_done()
    return target


async def _ws(client: Any, message_id: int, **msg: Any) -> dict[str, Any]:  # ruff: ignore[any-type] - websocket test client
    await client.send_json({"id": message_id, **msg})
    return await client.receive_json()  # type: ignore[no-any-return]


def _lines(text: str) -> dict[str, int]:
    """1-based lines of top-level-of-block keys, as Home Assistant's loader records them"""
    found = {}
    for index, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        if (
            stripped.endswith(":")
            and not stripped.startswith("#")
            and line.startswith("  ")
            and not line.startswith("   ")
        ):
            found[stripped[:-1]] = index
    return found


def test_spans_leave_comments_between_deliveries_alone() -> None:
    block = analyse_block(Path("x.yaml"), SUPERNOTIFY_YAML, _lines(SUPERNOTIFY_YAML), parent_key_line=2)
    assert block.editable, block.reason
    lines = SUPERNOTIFY_YAML.splitlines()
    start, end = block.spans["chime_like"]
    assert lines[start] == "  chime_like:"
    # ends on its last line of content, so the commented-out old_sms after it isn't part of it
    assert lines[end - 1] == "      priority: high"
    assert block.with_comments == ["chime_like"]
    assert block.raw["secret_one"]["data"]["token"] == TaggedScalar("!secret", "dummy_token")
    assert block.raw["plain"]["message"] == "{{ 'hello' }}"


def test_rewrite_only_changed_delivery() -> None:
    block = analyse_block(Path("x.yaml"), SUPERNOTIFY_YAML, _lines(SUPERNOTIFY_YAML), parent_key_line=2)
    deliveries = deliveries_from_json(to_json(block.raw))  # type: ignore[arg-type]
    deliveries["plain"]["message"] = "changed"
    new_text, changed = block.rewrite(deliveries)
    assert changed == ["plain"]
    assert "  plain:\n    transport: generic\n    action: notify.dummy\n    message: changed\n" in new_text
    # everything else byte for byte
    assert new_text.replace("    message: changed\n", "    message: \"{{ 'hello' }}\"\n") == SUPERNOTIFY_YAML


def test_rewrite_add_and_remove() -> None:
    block = analyse_block(Path("x.yaml"), SUPERNOTIFY_YAML, _lines(SUPERNOTIFY_YAML), parent_key_line=2)
    deliveries = deliveries_from_json(to_json(block.raw))  # type: ignore[arg-type]
    del deliveries["plain"]
    deliveries["extra"] = {
        "transport": "generic",
        "action": "notify.dummy",
        "data": {"token": TaggedScalar("!secret", "x")},
    }
    new_text, changed = block.rewrite(deliveries)
    assert changed == ["extra", "plain"]
    assert "plain:" not in new_text
    assert "# old_sms:" in new_text
    assert "  extra:\n    transport: generic\n    action: notify.dummy\n    data:\n      token: !secret x\n" in new_text
    assert new_text.endswith("scenarios: {}\n")
    # the new one goes after the last delivery, inside the block
    assert new_text.index("extra:") > new_text.index("secret_one:")
    assert new_text.index("extra:") < new_text.index("scenarios:")


def test_rewrite_keeps_windows_line_ends() -> None:
    text = SUPERNOTIFY_YAML.replace("\n", "\r\n")
    block = analyse_block(Path("x.yaml"), text, _lines(SUPERNOTIFY_YAML), parent_key_line=2)
    deliveries = deliveries_from_json(to_json(block.raw))  # type: ignore[arg-type]
    deliveries["plain"]["message"] = "changed"
    new_text, _ = block.rewrite(deliveries)
    assert "\n" not in new_text.replace("\r\n", "")


def test_included_file_at_top_level() -> None:
    text = "# deliveries\nalpha:\n  transport: generic\n\nbeta:\n  transport: generic\n"
    block = analyse_block(Path("d.yaml"), text, {"alpha": 2, "beta": 5}, parent_key_line=None)
    assert block.editable
    assert block.indent == 0
    deliveries = deliveries_from_json(to_json(block.raw))  # type: ignore[arg-type]
    deliveries["beta"]["enabled"] = False
    new_text, _ = block.rewrite(deliveries)
    assert new_text == "# deliveries\nalpha:\n  transport: generic\n\nbeta:\n  transport: generic\n  enabled: false\n"


@pytest.mark.parametrize(
    ("text", "lines", "parent", "reason"),
    [
        ("delivery: {a: {transport: generic}}\n", {"a": 1}, 1, "flow style"),
        ("delivery:\n  a: &x\n    transport: generic\n  b: *x\n", {"a": 2, "b": 4}, 1, "anchors"),
        ("delivery:\n  a:\n    transport: generic\n    data: !input foo\n", {"a": 2}, 1, "could not be read"),
        # a kept tag takes a single value
        ("delivery:\n  a:\n    transport: generic\n    data: !secret [a, b]\n", {"a": 2}, 1, "could not be read"),
        ("delivery:\n  a:\n    transport: generic\n", {"a": 9}, 1, "changed since it was loaded"),
        ("delivery:\n  a: {}\n", {"a": 2, "b": 2}, 1, "several deliveries on one line"),
        (
            "delivery:\n  a:\n    transport: generic\n   b:\n    transport: generic\n",
            {"a": 2, "b": 4},
            1,
            "same indent",
        ),
        (
            "delivery:\n  a:\n    transport: generic\n  stray\n  b:\n    transport: generic\n",
            {"a": 2, "b": 5},
            1,
            "unexpected line 4",
        ),
        ("delivery:\n  a:\n    transport: generic\n  b:\n    transport: generic\n", {"a": 2, "z": 4}, 1, "matched"),
    ],
)
def test_not_editable(text: str, lines: dict[str, int], parent: int, reason: str) -> None:
    block = analyse_block(Path("x.yaml"), text, lines, parent_key_line=parent)
    assert not block.editable
    assert block.reason is not None
    assert reason in block.reason


def test_inline_comment_detection() -> None:
    assert has_inline_comment("    action: notify.dummy   # keep")
    assert not has_inline_comment('    message: "no # comment here"')
    assert not has_inline_comment("    url: http://x/#anchor")


def test_validate() -> None:
    errors = validate_deliveries(
        {
            "ok": {"transport": "generic", "action": "notify.dummy"},
            "no_transport": {"action": "notify.dummy"},
            "not_loaded": {"transport": "sms"},
            "secret_ok": {"transport": "generic", "data": {"token": TaggedScalar("!secret", "t")}},
        },
        ["generic"],
    )
    assert set(errors) == {"no_transport", "not_loaded"}
    assert errors["no_transport"][0]["path"] == "transport"
    assert errors["not_loaded"] == [{"path": "transport", "message": "transport sms is not loaded"}]


@pytest.mark.parametrize("config", [None, "some condition", ["generic"]])
def test_validate_a_delivery_that_isnt_a_mapping(config: object) -> None:
    """A name with nothing under it, or a value in place of its settings, is an error, not a crash"""
    assert validate_deliveries({"chime": config}, ["generic"]) == {"chime": [{"path": "", "message": "expected dict"}]}


def test_validate_names_and_shape() -> None:
    assert validate_deliveries([], None) == {
        "": [{"path": "", "message": "deliveries must be a mapping of name to delivery"}]
    }
    assert validate_deliveries({" ": {"transport": "generic"}}, None) == {
        " ": [{"path": "", "message": "a delivery needs a name"}]
    }
    # kept tags in lists are validated by their names too
    target = {"transport": "generic", "target": [TaggedScalar("!secret", "phone")]}
    assert validate_deliveries({"ok": target}, ["generic"]) == {}


class _Level(Enum):
    HIGH = "high"


def test_json_round_trip_of_lists_enums_and_dates() -> None:
    raw = {"a": {"target": [TaggedScalar("!secret", "phone"), "x"], "priority": _Level.HIGH, "on": date(2026, 12, 26)}}
    sent = to_json(raw)
    assert sent == {"a": {"target": [{"!secret": "phone"}, "x"], "priority": "high", "on": "2026-12-26"}}
    assert deliveries_from_json(cast("dict[str, Any]", sent))["a"]["target"] == [TaggedScalar("!secret", "phone"), "x"]


async def test_nothing_loaded(hass: HomeAssistant) -> None:
    assert loaded_transports(hass) is None
    assert ui_deliveries(hass) == {}


async def test_save_when_the_configuration_wont_load(hass: HomeAssistant, tmp_path: Path) -> None:
    hass.config.config_dir = str(tmp_path)
    (tmp_path / "configuration.yaml").write_text("supernotify: [\n")
    with pytest.raises(DeliveryEditorError) as raised:
        await async_save(hass, {"plain": {"transport": "generic"}}, "any")
    assert raised.value.code == ERR_NOT_EDITABLE
    assert "could not be loaded" in str(raised.value)


def test_backups_rotate_and_skip_unchanged(tmp_path: Path) -> None:
    source = tmp_path / "supernotify.yaml"
    backup_dir = tmp_path / "backups"
    assert write_backup(backup_dir, source, "v0", "20261125-000000") is not None
    # the same content again isn't another copy of it
    assert write_backup(backup_dir, source, "v0", "20261125-000001") is None
    for n in range(1, BACKUP_KEEP + 2):
        write_backup(backup_dir, source, f"v{n}", f"20261125-00010{n}")
    kept = sorted(backup_dir.glob("supernotify.*.yaml"))
    assert len(kept) == BACKUP_KEEP
    assert kept[-1].read_text() == f"v{BACKUP_KEEP + 1}"


async def test_get_validate_save(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, dummy_notify: DummyNotificationService, tmp_path: Path
) -> None:
    target = await _setup(hass, tmp_path)
    client = await hass_ws_client(hass)

    got = await _ws(client, 1, type="supernotify/delivery/get")
    assert got["success"], got
    result = got["result"]
    assert result["editable"], result["reason"]
    assert result["file"] == "supernotify.yaml"
    assert result["with_comments"] == ["chime_like"]
    # secrets stay markers, never their value
    assert result["deliveries"]["secret_one"]["data"]["token"] == {"!secret": "dummy_token"}
    assert "not-for-the-frontend" not in str(result)
    assert "generic" in result["transports"]
    assert any(f["name"] == "transport" for f in result["fields"])
    assert all(name not in result["ui_deliveries"] for name in result["deliveries"])

    deliveries = result["deliveries"]
    deliveries["plain"]["message"] = "edited from the frontend"
    checked = await _ws(client, 2, type="supernotify/delivery/validate", deliveries=deliveries)
    assert checked["result"] == {"valid": True, "errors": {}}

    saved = await _ws(client, 3, type="supernotify/delivery/save", deliveries=deliveries, revision=result["revision"])
    assert saved["success"], saved
    assert saved["result"]["changed"] == ["plain"]
    assert saved["result"]["backup"].startswith("supernotify/backups/supernotify.")
    text = target.read_text()
    assert "message: edited from the frontend" in text
    assert "# old_sms:" in text
    assert "token: !secret dummy_token" in text
    assert (tmp_path / saved["result"]["backup"]).read_text() == SUPERNOTIFY_YAML

    # live without a restart
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    assert entry.state is ConfigEntryState.LOADED
    assert entry.runtime_data.context.delivery_registry.deliveries["plain"].message == "edited from the frontend"

    # the old revision is stale now
    again = await _ws(client, 4, type="supernotify/delivery/save", deliveries=deliveries, revision=result["revision"])
    assert not again["success"]
    assert again["error"]["code"] == "changed_on_disk"


async def test_save_refuses_hand_edit(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, dummy_notify: DummyNotificationService, tmp_path: Path
) -> None:
    target = await _setup(hass, tmp_path)
    client = await hass_ws_client(hass)
    got = (await _ws(client, 1, type="supernotify/delivery/get"))["result"]
    hand_edited = target.read_text().replace("priority: high", "priority: low")
    target.write_text(hand_edited)
    saved = await _ws(
        client, 2, type="supernotify/delivery/save", deliveries=got["deliveries"], revision=got["revision"]
    )
    assert saved["error"]["code"] == "changed_on_disk"
    assert target.read_text() == hand_edited


async def test_save_refuses_invalid(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, dummy_notify: DummyNotificationService, tmp_path: Path
) -> None:
    target = await _setup(hass, tmp_path)
    client = await hass_ws_client(hass)
    got = (await _ws(client, 1, type="supernotify/delivery/get"))["result"]
    got["deliveries"]["plain"]["occupancy"] = "sometimes"
    checked = await _ws(client, 2, type="supernotify/delivery/validate", deliveries=got["deliveries"])
    assert not checked["result"]["valid"]
    assert checked["result"]["errors"]["plain"][0]["path"] == "occupancy"
    saved = await _ws(
        client, 3, type="supernotify/delivery/save", deliveries=got["deliveries"], revision=got["revision"]
    )
    assert saved["error"]["code"] == "invalid"
    assert target.read_text() == SUPERNOTIFY_YAML


async def test_failed_reload_puts_the_file_back(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    dummy_notify: DummyNotificationService,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = await _setup(hass, tmp_path)
    client = await hass_ws_client(hass)
    got = (await _ws(client, 1, type="supernotify/delivery/get"))["result"]
    got["deliveries"]["plain"]["message"] = "never loads"

    from custom_components.supernotify import delivery_editor

    real_apply = delivery_editor._async_apply
    calls: list[dict[str, Any]] = []

    async def failing_first(hass: HomeAssistant, yaml_config: dict[str, Any]) -> bool:
        calls.append(yaml_config)
        ok = await real_apply(hass, yaml_config)
        return ok and len(calls) > 1

    monkeypatch.setattr(delivery_editor, "_async_apply", failing_first)
    saved = await _ws(
        client, 2, type="supernotify/delivery/save", deliveries=got["deliveries"], revision=got["revision"]
    )
    assert saved["error"]["code"] == "reload_failed"
    assert target.read_text() == SUPERNOTIFY_YAML
    # the previous deliveries are the running ones again
    assert len(calls) == 2
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    assert entry.runtime_data.context.delivery_registry.deliveries["plain"].message == "{{ 'hello' }}"


async def test_get_not_editable_for_split_files(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, dummy_notify: DummyNotificationService, tmp_path: Path
) -> None:
    hass.config.config_dir = str(tmp_path)
    (tmp_path / "deliveries").mkdir()
    (tmp_path / "deliveries" / "a.yaml").write_text("transport: generic\naction: notify.dummy\n")
    (tmp_path / "deliveries" / "b.yaml").write_text("transport: generic\naction: notify.dummy\n")
    (tmp_path / "configuration.yaml").write_text("supernotify:\n  delivery: !include_dir_named deliveries\n")
    config = await conf_util.async_hass_config_yaml(hass)
    assert await async_setup_component(hass, DOMAIN, {DOMAIN: config[DOMAIN]})
    await hass.async_block_till_done()
    client = await hass_ws_client(hass)
    got = (await _ws(client, 1, type="supernotify/delivery/get"))["result"]
    assert not got["editable"]
    assert "several files" in got["reason"]


async def test_admin_only(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    dummy_notify: DummyNotificationService,
    tmp_path: Path,
    hass_read_only_access_token: str,
) -> None:
    await _setup(hass, tmp_path)
    client = await hass_ws_client(hass, hass_read_only_access_token)
    got = await _ws(client, 1, type="supernotify/delivery/get")
    assert not got["success"]
    assert got["error"]["code"] == "unauthorized"


def test_render_indents_lists_and_keeps_templates_readable() -> None:
    from custom_components.supernotify.delivery_editor import render_delivery

    lines = render_delivery(
        "door", {"transport": "generic", "target": ["media_player.a"], "message": "line one\n{{ two }}\n"}, 2
    )
    assert lines == [
        "  door:",
        "    transport: generic",
        "    target:",
        "      - media_player.a",
        "    message: |",
        "      line one",
        "      {{ two }}",
    ]
