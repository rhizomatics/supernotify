from __future__ import annotations

import json
import logging
import tempfile
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, Mock, patch

import aiofiles
import anyio
import pytest
from homeassistant.const import CONF_ENABLED
from homeassistant.core import Context

from custom_components.supernotify.archive import (
    ArchivableObject,
    ArchiveDestination,
    ArchiveDirectory,
    ArchiveTopic,
    EventArchiver,
    NotificationArchive,
)
from custom_components.supernotify.const import (
    CONF_ARCHIVE_DAYS,
    CONF_ARCHIVE_DIAGNOSTICS,
    CONF_ARCHIVE_EVENT_SELECTION,
    CONF_ARCHIVE_MQTT_QOS,
    CONF_ARCHIVE_MQTT_RETAIN,
    CONF_ARCHIVE_MQTT_TOPIC,
    CONF_ARCHIVE_PATH,
)
from custom_components.supernotify.engine import SupernotifyEngine
from custom_components.supernotify.hass_api import HomeAssistantAPI as RealHomeAssistantAPI
from custom_components.supernotify.schema import SCENARIO_SCHEMA, EnvelopeOutcome, OutcomeSelection

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from custom_components.supernotify.hass_api import HomeAssistantAPI


class ArchiveCrashDummy(ArchivableObject):
    def contents(self, diagnostics: bool = False, **_kwargs: Any) -> dict[str, Any]:
        return {"a_dict": {}, "a_list": [], "a_str": "", "a_int": 984}

    def base_filename(self) -> str:
        return "testing"


@pytest.mark.parametrize(
    argnames="diagnostics",
    argvalues=[OutcomeSelection.NONE, OutcomeSelection.ALL],
    ids=["normal", "trace"],
)
async def test_integration_archive(mock_hass: HomeAssistant, diagnostics: OutcomeSelection) -> None:
    with tempfile.TemporaryDirectory() as archive:
        uut = SupernotifyEngine(
            mock_hass,
            scenarios={
                "critical": SCENARIO_SCHEMA({
                    "conditions": "{{notification_priority in ['critical']}}",
                }),
                "alarming": SCENARIO_SCHEMA({"delivery": {"chime": {"enabled": True}}}),
            },
            deliveries={"chime": {"transport": "chime"}},
            recipients=[],  # recipients will generate mock person_config data and break json
            archive={CONF_ENABLED: True, CONF_ARCHIVE_PATH: archive, CONF_ARCHIVE_DIAGNOSTICS: diagnostics},
        )
        await uut.initialize()
        await uut.async_send_message(
            "just a test", target="person.bob", data={"priority": "critical", "apply_scenarios": ["alarming"]}
        )

        assert uut.last_notification is not None
        obj_path: anyio.Path = anyio.Path(archive) / f"{uut.last_notification.base_filename()}.json"
        assert await obj_path.exists()
        async with aiofiles.open(obj_path) as stream:
            blob: str = "".join(await stream.readlines())
            reobj = json.loads(blob)
        assert reobj is not None
        assert reobj["priority"] == "critical"
        assert reobj["outcome"] == uut.last_notification.outcome()
        for outcome in EnvelopeOutcome:
            for delivery_name in uut.last_notification.deliveries:
                assert len(reobj["deliveries"][delivery_name].get(outcome, [])) == len(
                    uut.last_notification.deliveries[delivery_name].get(outcome, [])
                )

        if diagnostics == OutcomeSelection.NONE:
            assert reobj["enabled_scenarios"] == ["alarming", "critical"]
        else:
            assert reobj["enabled_scenarios"]["alarming"]["enabled"]


@pytest.mark.parametrize(argnames="debug", argvalues=[True, False], ids=["debug_call", "plain_call"])
async def test_debug_call_archives_trace_whatever_diagnostics(
    mock_hass: HomeAssistant, mock_hass_api: HomeAssistantAPI, debug: bool
) -> None:
    with tempfile.TemporaryDirectory() as archive:
        uut = SupernotifyEngine(
            mock_hass,
            scenarios={"quiet": SCENARIO_SCHEMA({"delivery": {"chime": {"enabled": False}}})},
            deliveries={"chime": {"transport": "chime"}},
            recipients=[],
            archive={
                CONF_ENABLED: True,
                CONF_ARCHIVE_PATH: archive,
                CONF_ARCHIVE_DIAGNOSTICS: OutcomeSelection.ERROR,
                CONF_ARCHIVE_EVENT_SELECTION: OutcomeSelection.NONE,
            },
        )
        await uut.initialize()
        await uut.async_send_message("just a test", data={"debug": debug, "apply_scenarios": ["quiet"]})

        assert uut.last_notification is not None
        assert uut.last_notification.outcome() != "error"
        obj_path: anyio.Path = anyio.Path(archive) / f"{uut.last_notification.base_filename()}.json"
        async with aiofiles.open(obj_path) as stream:
            reobj = json.loads("".join(await stream.readlines()))
        # provenance is archived for every notification, the rest of the trace only with debug
        if debug:
            # debug records every scenario disable, even of a delivery that wouldn't have been selected
            assert reobj["delivery_provenance"]["chime"]["disabled_by"] == ["scenario:quiet"]
            assert "resolved" in reobj["debug_trace"]
        else:
            assert "chime" not in reobj.get("delivery_provenance", {})
            assert "debug_trace" not in reobj

        # debug only changes the content archived, not which outcomes generate events
        events = NotificationArchive(
            {CONF_ENABLED: True, CONF_ARCHIVE_EVENT_SELECTION: OutcomeSelection.ERROR}, mock_hass_api
        )
        await events.initialize()
        await events.archive(uut.last_notification)
        mock_hass_api.fire_event.assert_not_called()  # type: ignore


async def test_integration_archive_with_ha_context(mock_hass: HomeAssistant) -> None:
    """A real automation/script call passes a homeassistant.core.Context, which used to
    crash archiving since Context.as_dict() doesn't accept the occupancy_only kwarg
    that Notification.contents() passes to every non-excluded attribute."""
    with tempfile.TemporaryDirectory() as archive:
        uut = SupernotifyEngine(
            mock_hass,
            scenarios={},
            deliveries={"chime": {"transport": "chime"}},
            recipients=[],
            archive={CONF_ENABLED: True, CONF_ARCHIVE_PATH: archive},
        )
        await uut.initialize()
        ha_context = Context()
        await uut.async_send_message("just a test", target="person.bob", context=ha_context)

        assert uut.last_notification is not None
        obj_path: anyio.Path = anyio.Path(archive) / f"{uut.last_notification.base_filename()}.json"
        assert await obj_path.exists()
        async with aiofiles.open(obj_path) as stream:
            blob: str = "".join(await stream.readlines())
            reobj = json.loads(blob)
        assert reobj["original_context"] == {
            "id": ha_context.id,
            "parent_id": ha_context.parent_id,
            "user_id": ha_context.user_id,
        }


async def test_file_archive(hass_api: HomeAssistantAPI) -> None:
    with tempfile.TemporaryDirectory() as archive:
        uut = NotificationArchive({CONF_ENABLED: True, CONF_ARCHIVE_PATH: archive, CONF_ARCHIVE_DAYS: "7"}, hass_api)
        await uut.initialize()
        msg = ArchiveCrashDummy()
        assert await uut.archive(msg)

        obj_path: anyio.Path = anyio.Path(archive).joinpath(f"{msg.base_filename()}.json")
        assert await obj_path.exists()
        async with aiofiles.open(obj_path) as stream:
            blob: str = "".join(await stream.readlines())
            reobj = json.loads(blob)
        assert reobj["a_int"] == 984


async def test_cleanup_archive(mock_hass_api: HomeAssistantAPI) -> None:
    archive = "config/archive/test"
    uut = NotificationArchive({CONF_ENABLED: True, CONF_ARCHIVE_PATH: archive, CONF_ARCHIVE_DAYS: "7"}, mock_hass_api)
    await uut.initialize()
    old_time = Mock(return_value=Mock(st_ctime=time.time() - (8 * 24 * 60 * 60)))
    new_time = Mock(return_value=Mock(st_ctime=time.time() - (5 * 24 * 60 * 60)))
    mock_files = [
        Mock(path="abc", stat=new_time),
        Mock(path="def", stat=new_time),
        Mock(path="xyz", stat=old_time),
    ]
    with patch("aiofiles.os.scandir", return_value=mock_files) as _scan, patch("aiofiles.os.unlink") as rmfr:
        await uut.cleanup()
        rmfr.assert_called_once_with("xyz")


async def test_archive_size(mock_hass_api: HomeAssistantAPI) -> None:
    with tempfile.TemporaryDirectory() as tmp_path:
        uut = NotificationArchive(
            {CONF_ENABLED: True, CONF_ARCHIVE_PATH: tmp_path, CONF_ARCHIVE_DAYS: "7"}, mock_hass_api
        )
        await uut.initialize()
        assert uut.enabled
        assert await uut.size() == 0
        async with aiofiles.open(Path(tmp_path) / "test.foo", mode="w") as f:
            await f.write("{}")
        assert await uut.size() == 1


async def test_archive_publish(mock_hass_api: HomeAssistantAPI) -> None:
    uut = NotificationArchive(
        {
            CONF_ENABLED: True,
            CONF_ARCHIVE_MQTT_TOPIC: "test.topic",
            CONF_ARCHIVE_MQTT_QOS: "3",
            CONF_ARCHIVE_MQTT_RETAIN: True,
        },
        mock_hass_api,
    )

    await uut.initialize()
    msg = ArchiveCrashDummy()
    assert await uut.archive(msg)
    mock_hass_api.mqtt_publish.assert_called_with(  # type: ignore
        topic="test.topic/testing", payload={"a_dict": {}, "a_list": [], "a_str": "", "a_int": 984}, qos=3, retain=True
    )
    mock_hass_api.mqtt_publish.reset_mock()  # type: ignore
    mock_hass_api.mqtt_publish.async_publish.reset_mock()  # type: ignore

    uut = NotificationArchive(
        {
            CONF_ENABLED: True,
            CONF_ARCHIVE_MQTT_TOPIC: "test.topic",
            CONF_ARCHIVE_MQTT_QOS: "3",
            CONF_ARCHIVE_MQTT_RETAIN: True,
        },
        mock_hass_api,
    )

    mock_hass_api.mqtt_available = AsyncMock(return_value=False)  # type: ignore
    await uut.initialize()
    msg = ArchiveCrashDummy()
    assert await uut.archive(msg) is False
    mock_hass_api.mqtt_publish.assert_not_called()  # type: ignore


async def test_archive_no_mqtt_publish_when_topic_blank(mock_hass_api: HomeAssistantAPI) -> None:
    """The options flow always stores mqtt_topic as "" rather than omitting it, so
    NotificationArchive must treat a blank topic as "not configured", not just a missing key."""
    uut = NotificationArchive(
        {CONF_ENABLED: True, CONF_ARCHIVE_MQTT_TOPIC: "", CONF_ARCHIVE_MQTT_QOS: "3", CONF_ARCHIVE_MQTT_RETAIN: True},
        mock_hass_api,
    )
    await uut.initialize()
    assert uut.archive_topic is None
    msg = ArchiveCrashDummy()
    assert await uut.archive(msg) is False
    mock_hass_api.mqtt_publish.assert_not_called()  # type: ignore


def test_event_archiver_logs_event_selection_not_diagnostics(
    mock_hass_api: HomeAssistantAPI, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    archiver = EventArchiver(mock_hass_api, "test.event", OutcomeSelection.DUPE, OutcomeSelection.ERROR)
    assert archiver.selection == OutcomeSelection.DUPE
    assert archiver.diagnostics == OutcomeSelection.ERROR
    assert "Archiving DUPE notifications as test.event events" in caplog.text
    assert "ERROR" not in caplog.text


async def test_archive_directory_init_path_not_creatable() -> None:

    with (
        patch.object(anyio.Path, "exists", new=AsyncMock(return_value=False)),
        patch.object(anyio.Path, "mkdir", new=AsyncMock(side_effect=PermissionError("no permission"))),
    ):
        uut = ArchiveDirectory("/no/permission/path")
        await uut.initialize()
        assert not uut.enabled


async def test_archive_directory_cleanup_no_path() -> None:

    uut = ArchiveDirectory("/some/path")
    # skip initialize so archive_path stays None
    result = await uut.cleanup(1)
    assert result == 0


async def test_archive_directory_cleanup_skips_startup(mock_hass_api: HomeAssistantAPI) -> None:
    import time
    from pathlib import Path
    from unittest.mock import MagicMock, patch

    with tempfile.TemporaryDirectory() as tmp:
        uut = ArchiveDirectory(tmp)
        await uut.initialize()
        old_time = MagicMock(return_value=MagicMock(st_ctime=time.time() - (8 * 24 * 60 * 60)))
        startup_entry = MagicMock()
        startup_entry.name = ".startup"
        startup_entry.stat = old_time
        old_entry = MagicMock()
        old_entry.name = "old_file.json"
        old_entry.path = str(Path(tmp) / "old_file.json")
        old_entry.stat = old_time
        with patch("aiofiles.os.scandir", return_value=[startup_entry, old_entry]):
            with patch("aiofiles.os.unlink") as mock_unlink:
                purged = await uut.cleanup(1)
        assert purged == 1  # startup skipped, old_file purged
        mock_unlink.assert_called_once()


def test_selected_returns_false_for_none_policy() -> None:
    msg = ArchiveCrashDummy()
    assert msg.selected(OutcomeSelection.NONE) is False


async def test_archivable_object_abstract_stubs_return_none() -> None:
    obj = ArchivableObject()  # type: ignore[abstract]  # ty: ignore[abstract-class-instantiation]
    assert obj.base_filename() is None
    assert obj.contents() is None


async def test_archive_destination_abstract_stub_returns_none() -> None:
    destination = ArchiveDestination()  # type: ignore[abstract]  # ty: ignore[abstract-class-instantiation]
    result = await destination.archive(ArchiveCrashDummy())
    assert result is None


def test_event_archiver_no_selection_logs_nothing(
    mock_hass_api: HomeAssistantAPI, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    EventArchiver(mock_hass_api, "test.event", OutcomeSelection.NONE)
    assert "events" not in caplog.text


async def test_event_archiver_fires_nothing_for_unselected_outcome(mock_hass_api: HomeAssistantAPI) -> None:
    uut = EventArchiver(mock_hass_api, "test.event", OutcomeSelection.ERROR)
    assert await uut.archive(ArchiveCrashDummy()) is False  # a NO_DELIVERY outcome
    mock_hass_api.fire_event.assert_not_called()  # type: ignore


async def test_event_archiver_archive_fires_event(mock_hass_api: HomeAssistantAPI) -> None:
    uut = EventArchiver(mock_hass_api, "test.event", OutcomeSelection.ALL)
    msg = ArchiveCrashDummy()
    result = await uut.archive(msg)
    assert result is True
    mock_hass_api.fire_event.assert_called_once()  # type: ignore


async def test_event_archiver_archive_handles_fire_event_exception(mock_hass_api: HomeAssistantAPI) -> None:
    mock_hass_api.fire_event.side_effect = Exception("boom")  # type: ignore
    uut = EventArchiver(mock_hass_api, "test.event", OutcomeSelection.ALL)
    msg = ArchiveCrashDummy()
    result = await uut.archive(msg)
    assert result is False


async def test_archive_topic_archive_handles_publish_exception(mock_hass_api: HomeAssistantAPI) -> None:
    mock_hass_api.mqtt_publish = AsyncMock(side_effect=Exception("boom"))  # type: ignore
    uut = ArchiveTopic(mock_hass_api, "test.topic")
    await uut.initialize()
    msg = ArchiveCrashDummy()
    assert await uut.archive(msg) is False


async def test_archive_directory_init_touch_fails() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        with patch.object(anyio.Path, "touch", new=AsyncMock(side_effect=PermissionError("no permission"))):
            uut = ArchiveDirectory(tmp)
            await uut.initialize()
        assert not uut.enabled


async def test_archive_directory_size_without_initialize() -> None:
    uut = ArchiveDirectory("/never/initialized")
    assert await uut.size() == 0


async def test_archive_directory_cleanup_handles_scandir_exception() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        uut = ArchiveDirectory(tmp)
        await uut.initialize()
        with patch("aiofiles.os.scandir", side_effect=OSError("boom")):
            purged = await uut.cleanup(1)
        assert purged == 0


class ArchiveFirstCallCrashes(ArchivableObject):
    def base_filename(self) -> str:
        return "crashy"

    def contents(self, diagnostics: bool = False, **_kwargs: Any) -> dict[str, Any]:
        if diagnostics:
            raise ValueError("boom on full contents")
        return {"minimal": True}


async def test_archive_directory_archive_falls_back_to_minimal_on_error() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        uut = ArchiveDirectory(tmp, diagnostics=OutcomeSelection.ALL)
        await uut.initialize()
        msg = ArchiveFirstCallCrashes()
        assert await uut.archive(msg) is True
        obj_path: anyio.Path = anyio.Path(tmp) / "crashy.json"
        assert await obj_path.exists()
        async with aiofiles.open(obj_path) as stream:
            blob: str = "".join(await stream.readlines())
        assert json.loads(blob) == {"minimal": True}


class ArchiveAlwaysCrashes(ArchivableObject):
    def base_filename(self) -> str:
        return "always_crashy"

    def contents(self, diagnostics: bool = False, **_kwargs: Any) -> dict[str, Any]:
        raise ValueError("boom always")


async def test_archive_directory_archive_fallback_also_fails() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        uut = ArchiveDirectory(tmp, diagnostics=OutcomeSelection.ALL)
        await uut.initialize()
        msg = ArchiveAlwaysCrashes()
        assert await uut.archive(msg) is False


async def test_notification_archive_fires_event_when_selected(mock_hass_api: HomeAssistantAPI) -> None:
    uut = NotificationArchive({CONF_ENABLED: True, CONF_ARCHIVE_EVENT_SELECTION: OutcomeSelection.ALL}, mock_hass_api)
    await uut.initialize()
    msg = ArchiveCrashDummy()
    assert await uut.archive(msg) is False  # no directory/topic configured, but event still fires
    mock_hass_api.fire_event.assert_called_once()  # type: ignore


async def test_relative_archive_path_resolved_in_config_dir(mock_hass: HomeAssistant, tmp_path: Path) -> None:
    uut = NotificationArchive(
        {CONF_ENABLED: True, CONF_ARCHIVE_PATH: "supernotify/archive"}, RealHomeAssistantAPI(mock_hass)
    )
    await uut.initialize()
    assert uut.archive_directory is not None
    assert str(uut.archive_directory.archive_path) == str(tmp_path / "supernotify" / "archive")
    assert uut.archive_directory.enabled


async def test_cleanup_with_zero_days_purges_everything(mock_hass_api: HomeAssistantAPI, tmp_path: Path) -> None:
    uut = NotificationArchive(
        {CONF_ENABLED: True, CONF_ARCHIVE_PATH: str(tmp_path), CONF_ARCHIVE_DAYS: 3}, mock_hass_api
    )
    await uut.initialize()
    (tmp_path / "2026-10-30T05-57_abc.json").write_text("{}")
    assert await uut.cleanup(days=0) == 1


class SecretiveDummy(ArchivableObject):
    def contents(self, diagnostics: bool = False, **_kwargs: Any) -> dict[str, Any]:
        return {
            "message": "the token is in the data",
            "deliveries": {
                "events": {"success": [{"calls": [{"action_data": {"data": {"token": "s3cr3t", "level": "info"}}}]}]}
            },
        }

    def base_filename(self) -> str:
        return "2026-11-16T10-30_01JABCDEFGHJKMNPQRSTVWXYZ0"


async def test_file_archive_leaves_out_credentials(hass_api: HomeAssistantAPI, tmp_path: Path) -> None:
    uut = NotificationArchive({CONF_ENABLED: True, CONF_ARCHIVE_PATH: str(tmp_path), CONF_ARCHIVE_DAYS: "7"}, hass_api)
    await uut.initialize()
    assert await uut.archive(SecretiveDummy())

    archived: str = (tmp_path / "2026-11-16T10-30_01JABCDEFGHJKMNPQRSTVWXYZ0.json").read_text()
    assert "s3cr3t" not in archived
    call_data = json.loads(archived)["deliveries"]["events"]["success"][0]["calls"][0]["action_data"]["data"]
    assert call_data == {"token": "**REDACTED**", "level": "info"}


async def test_read_entry_needs_the_whole_id(hass_api: HomeAssistantAPI, tmp_path: Path) -> None:
    """Part of an id, like a single digit, used to give back whichever notification had it in its file name"""
    uut = NotificationArchive({CONF_ENABLED: True, CONF_ARCHIVE_PATH: str(tmp_path), CONF_ARCHIVE_DAYS: "7"}, hass_api)
    await uut.initialize()
    assert await uut.archive(SecretiveDummy())
    assert uut.archive_directory is not None

    assert await uut.archive_directory.read_entry("2") is None
    assert await uut.archive_directory.read_entry("01JABCDEFGHJKMNPQRSTVWXYZ") is None
    entry = await uut.archive_directory.read_entry("01JABCDEFGHJKMNPQRSTVWXYZ0")
    assert entry is not None
    assert entry["message"] == "the token is in the data"


def test_summarize_notification_title_from_old_archive_condition_variables() -> None:
    """Archive files from before 2026-10-14 have the title only in condition_variables, which newer
    ones leave out unless archived with diagnostics"""
    from custom_components.supernotify.archive import summarize_notification

    engine = Mock()
    assert summarize_notification(engine, {"title": "Security"})["title"] == "Security"
    assert (
        summarize_notification(engine, {"condition_variables": {"notification_title": "Security"}})["title"]
        == "Security"
    )
