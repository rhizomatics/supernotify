from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import TYPE_CHECKING

from homeassistant.const import CONF_ENABLED, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType

from custom_components.supernotify import DOMAIN, MEDIA_DIR, TEMPLATE_DIR
from custom_components.supernotify.config_flow import ARCHIVE_DOCS_URL, DUPE_CHECK_DOCS_URL
from custom_components.supernotify.const import (
    ATTR_DUPE_POLICY_MT,
    CONF_ARCHIVE,
    CONF_ARCHIVE_DAYS,
    CONF_ARCHIVE_DIAGNOSTICS,
    CONF_ARCHIVE_EVENT_NAME,
    CONF_ARCHIVE_EVENT_SELECTION,
    CONF_ARCHIVE_MQTT_TOPIC,
    CONF_ARCHIVE_PATH,
    CONF_CALLER_TEMPLATES,
    CONF_DELIVERY,
    CONF_DUPE_CHECK,
    CONF_DUPE_POLICY,
    CONF_HOUSEKEEPING,
    CONF_HOUSEKEEPING_TIME,
    CONF_LLM_ACTION_TOOLS,
    CONF_LLM_DIAGNOSTIC_TOOLS,
    CONF_LLM_TOOLS,
    CONF_MEDIA_MAX_SIZE,
    CONF_MEDIA_PATH,
    CONF_MEDIA_STORAGE_DAYS,
    CONF_MEDIA_URL_PREFIX,
    CONF_MOBILE_DISCOVERY,
    CONF_RECIPIENTS_DISCOVERY,
    CONF_SENTENCE_COMMANDS,
    CONF_SIZE,
    CONF_SNAPSHOT_URL_LOCAL,
    CONF_TEMPLATE_PATH,
    CONF_TTL,
)
from custom_components.supernotify.schema import OutcomeSelection
from tests.components.supernotify.ha_testing import MockConfigEntry

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant


def _suggested_value(schema, *path: str):
    """Walk a vol.Schema, recursing through section markers, and return the
    description.suggested_value the frontend uses to pre-fill the field at `path`."""
    current_schema = schema
    for key in path[:-1]:
        marker = next(m for m in current_schema.schema if m == key)
        current_schema = current_schema.schema[marker].schema
    marker = next(m for m in current_schema.schema if m == path[-1])
    return marker.description["suggested_value"]


async def test_user_step_defaults_create_entry(hass: HomeAssistant) -> None:
    """Submitting the user step with no input reproduces minimal.yaml's zero-config defaults."""
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "user"

    result2 = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result2["type"] == FlowResultType.CREATE_ENTRY
    assert result2["title"] == "Supernotify"
    assert result2["data"] == {
        CONF_NAME: DOMAIN,
        CONF_TEMPLATE_PATH: TEMPLATE_DIR,
        CONF_MEDIA_PATH: MEDIA_DIR,
        CONF_MEDIA_URL_PREFIX: "/supernotify/media",
        CONF_MEDIA_MAX_SIZE: 20,
        # the safer of each for a new install
        CONF_SNAPSHOT_URL_LOCAL: True,
        CONF_CALLER_TEMPLATES: False,
        CONF_MOBILE_DISCOVERY: True,
        CONF_RECIPIENTS_DISCOVERY: True,
    }
    await hass.async_block_till_done()


async def test_single_instance_only(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    await hass.config_entries.flow.async_configure(result["flow_id"], {})
    await hass.async_block_till_done()

    result2 = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert result2["type"] == FlowResultType.ABORT
    assert result2["reason"] == "single_instance_allowed"


async def test_reconfigure_updates_global_settings(hass: HomeAssistant, tmp_path: Path) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    entry_result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    await hass.async_block_till_done()
    entry = entry_result["result"]

    reconfigure = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "reconfigure", "entry_id": entry.entry_id}
    )
    assert reconfigure["type"] == FlowResultType.FORM
    assert reconfigure["step_id"] == "reconfigure"
    # pre-filled from the entry's current data
    reconfigure_schema = reconfigure["data_schema"]
    assert reconfigure_schema is not None
    assert reconfigure_schema({})[CONF_TEMPLATE_PATH] == TEMPLATE_DIR

    custom_template_path = str(tmp_path / "templates" / "custom")
    result2 = await hass.config_entries.flow.async_configure(
        reconfigure["flow_id"],
        {
            CONF_TEMPLATE_PATH: custom_template_path,
            CONF_MEDIA_PATH: MEDIA_DIR,
            CONF_MEDIA_URL_PREFIX: "/supernotify/media",
            CONF_MOBILE_DISCOVERY: False,
            CONF_RECIPIENTS_DISCOVERY: True,
        },
    )
    assert result2["type"] == FlowResultType.ABORT
    assert result2["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()

    # reconfigure must apply immediately, without a manual reload/restart - the update
    # listener registered in async_setup_entry reloads the entry as soon as entry.data changes
    assert entry.data[CONF_TEMPLATE_PATH] == custom_template_path
    assert str(entry.runtime_data.context.custom_template_path) == custom_template_path

    assert entry.data[CONF_TEMPLATE_PATH] == custom_template_path
    assert entry.data[CONF_MOBILE_DISCOVERY] is False


async def test_options_flow_menu(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    entry_result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    await hass.async_block_till_done()
    entry_id = entry_result["result"].entry_id

    options_result = await hass.config_entries.options.async_init(entry_id)
    assert options_result["type"] == FlowResultType.MENU
    assert options_result["menu_options"] == ["archive", "dupe_check", "housekeeping", "delivery_control", "llm_tools"]


async def test_options_flow_archive(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    entry_result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    await hass.async_block_till_done()
    entry = entry_result["result"]

    options_init = await hass.config_entries.options.async_init(entry.entry_id)
    menu_result = await hass.config_entries.options.async_configure(
        options_init["flow_id"], {"next_step_id": "archive"}
    )
    assert menu_result["type"] == FlowResultType.FORM
    assert menu_result["step_id"] == "archive"
    assert menu_result["description_placeholders"] == {"learn_more_url": ARCHIVE_DOCS_URL}

    result = await hass.config_entries.options.async_configure(
        menu_result["flow_id"],
        {
            CONF_ENABLED: True,
            # a real submission always includes every section, even untouched/collapsed ones -
            # the section wrapper keys are vol.Required with no default (see async_step_archive)
            "file": {CONF_ARCHIVE_DAYS: 5},
            "mqtt": {},
            "event": {
                CONF_ARCHIVE_EVENT_SELECTION: ["error", "dupe"],
                CONF_ARCHIVE_DIAGNOSTICS: [],
            },
        },
    )
    assert result["type"] == FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.options[CONF_ARCHIVE][CONF_ENABLED] is True
    assert entry.options[CONF_ARCHIVE][CONF_ARCHIVE_DAYS] == 5
    # the ticked checkboxes are stored as the pipe-separated string parse_event_policy expects
    assert entry.options[CONF_ARCHIVE][CONF_ARCHIVE_EVENT_SELECTION] == "ERROR|DUPE"
    assert entry.options[CONF_ARCHIVE][CONF_ARCHIVE_DIAGNOSTICS] == "NONE"

    # re-opening the step is pre-filled with the values just saved, as a checkbox list again
    options_init2 = await hass.config_entries.options.async_init(entry.entry_id)
    menu_result2 = await hass.config_entries.options.async_configure(
        options_init2["flow_id"], {"next_step_id": "archive"}
    )
    schema = menu_result2["data_schema"]
    assert _suggested_value(schema, "file", CONF_ARCHIVE_DAYS) == 5
    assert _suggested_value(schema, "event", CONF_ARCHIVE_EVENT_SELECTION) == ["error", "dupe"]
    assert _suggested_value(schema, "event", CONF_ARCHIVE_DIAGNOSTICS) == []


async def test_options_flow_dupe_check(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    entry_result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    await hass.async_block_till_done()
    entry = entry_result["result"]

    options_init = await hass.config_entries.options.async_init(entry.entry_id)
    menu_result = await hass.config_entries.options.async_configure(
        options_init["flow_id"], {"next_step_id": "dupe_check"}
    )
    assert menu_result["step_id"] == "dupe_check"
    assert menu_result["description_placeholders"] == {"learn_more_url": DUPE_CHECK_DOCS_URL}

    result = await hass.config_entries.options.async_configure(
        menu_result["flow_id"], {CONF_TTL: 30, CONF_SIZE: 10, CONF_DUPE_POLICY: ATTR_DUPE_POLICY_MT}
    )
    assert result["type"] == FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.options[CONF_DUPE_CHECK][CONF_TTL] == 30
    assert entry.options[CONF_DUPE_CHECK][CONF_DUPE_POLICY] == ATTR_DUPE_POLICY_MT


async def test_options_flow_housekeeping(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    entry_result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    await hass.async_block_till_done()
    entry = entry_result["result"]

    options_init = await hass.config_entries.options.async_init(entry.entry_id)
    menu_result = await hass.config_entries.options.async_configure(
        options_init["flow_id"], {"next_step_id": "housekeeping"}
    )
    assert menu_result["step_id"] == "housekeeping"
    # a new install has no deprecated entities, so isn't offered keeping them
    assert "deprecated_entities" not in menu_result["data_schema"].schema

    result = await hass.config_entries.options.async_configure(
        menu_result["flow_id"], {CONF_HOUSEKEEPING_TIME: "01:02:03", CONF_MEDIA_STORAGE_DAYS: 14}
    )
    assert result["type"] == FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.options[CONF_HOUSEKEEPING][CONF_HOUSEKEEPING_TIME] == "01:02:03"
    assert entry.options[CONF_HOUSEKEEPING][CONF_MEDIA_STORAGE_DAYS] == 14


async def test_options_flow_llm_tools(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    entry_result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    await hass.async_block_till_done()
    entry = entry_result["result"]

    options_init = await hass.config_entries.options.async_init(entry.entry_id)
    menu_result = await hass.config_entries.options.async_configure(
        options_init["flow_id"], {"next_step_id": "llm_tools"}
    )
    assert menu_result["step_id"] == "llm_tools"
    defaults = {str(k): k.default() for k in menu_result["data_schema"].schema}
    assert defaults == {CONF_LLM_ACTION_TOOLS: False, CONF_LLM_DIAGNOSTIC_TOOLS: False, CONF_SENTENCE_COMMANDS: False}

    result = await hass.config_entries.options.async_configure(
        menu_result["flow_id"],
        {CONF_LLM_ACTION_TOOLS: False, CONF_LLM_DIAGNOSTIC_TOOLS: True, CONF_SENTENCE_COMMANDS: True},
    )
    assert result["type"] == FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.options[CONF_LLM_TOOLS] == {
        CONF_LLM_ACTION_TOOLS: False,
        CONF_LLM_DIAGNOSTIC_TOOLS: True,
        CONF_SENTENCE_COMMANDS: True,
    }

    options_again = await hass.config_entries.options.async_init(entry.entry_id)
    menu_again = await hass.config_entries.options.async_configure(
        options_again["flow_id"], {"next_step_id": "llm_tools"}
    )
    defaults = {str(k): k.default() for k in menu_again["data_schema"].schema}
    assert defaults == {CONF_LLM_ACTION_TOOLS: False, CONF_LLM_DIAGNOSTIC_TOOLS: True, CONF_SENTENCE_COMMANDS: True}


async def test_options_flow_delivery_control(hass: HomeAssistant) -> None:
    """Delivery Control's "not set" choices are stored by leaving the option out, so deliveries keep
    their transport's own defaults"""
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    entry_result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    await hass.async_block_till_done()
    entry = entry_result["result"]

    async def configure(user_input: dict) -> None:
        options_init = await hass.config_entries.options.async_init(entry.entry_id)
        menu = await hass.config_entries.options.async_configure(
            options_init["flow_id"], {"next_step_id": "delivery_control"}
        )
        assert menu["step_id"] == "delivery_control"
        done = await hass.config_entries.options.async_configure(menu["flow_id"], user_input)
        assert done["type"] == FlowResultType.CREATE_ENTRY
        await hass.async_block_till_done()

    await configure({"default_inclusion": "explicit", "voice_occupancy": "only_in"})
    assert entry.options["delivery_control"] == {"default_inclusion": "explicit", "voice_occupancy": "only_in"}
    assert entry.runtime_data.context.delivery_registry.default_inclusion == "explicit"

    await configure({"default_inclusion": "transport", "voice_occupancy": "not_controlled"})
    assert entry.options["delivery_control"] == {}
    assert entry.runtime_data.context.delivery_registry.default_inclusion is None


async def test_import_mirrors_yaml_config(hass: HomeAssistant) -> None:
    import_data = {
        CONF_TEMPLATE_PATH: "/config/templates/supernotify",
        CONF_MEDIA_PATH: "supernotify/media",
        CONF_MEDIA_URL_PREFIX: "/supernotify/media",
        CONF_MOBILE_DISCOVERY: True,
        CONF_RECIPIENTS_DISCOVERY: False,
        CONF_ARCHIVE: {CONF_ENABLED: True, CONF_ARCHIVE_PATH: "/config/archive/supernotify", CONF_ARCHIVE_DAYS: 5},
        CONF_DUPE_CHECK: {CONF_TTL: 30},
        CONF_HOUSEKEEPING: {CONF_HOUSEKEEPING_TIME: "00:00:01"},
        CONF_DELIVERY: {"some_delivery": {}},
    }
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "import"}, data=import_data)
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["title"] == "Supernotify"
    entry = result["result"]

    assert entry.data[CONF_TEMPLATE_PATH] == "/config/templates/supernotify"
    assert entry.data[CONF_RECIPIENTS_DISCOVERY] is False
    assert CONF_ARCHIVE_PATH not in entry.data

    # archive_path lives in the mirrored archive options, alongside the rest of archive
    assert entry.options[CONF_ARCHIVE] == {
        CONF_ENABLED: True,
        CONF_ARCHIVE_PATH: "/config/archive/supernotify",
        CONF_ARCHIVE_DAYS: 5,
    }
    assert entry.options[CONF_DUPE_CHECK] == {CONF_TTL: 30}
    assert entry.options[CONF_HOUSEKEEPING] == {CONF_HOUSEKEEPING_TIME: "00:00:01"}
    # deliveries/transports/scenarios etc are not mirrored - YAML-only for this phase
    assert CONF_DELIVERY not in entry.data
    assert CONF_DELIVERY not in entry.options


async def test_import_normalizes_event_selection_and_time(hass: HomeAssistant) -> None:
    """Regression test: a YAML-imported archive config carries real OutcomeSelection/time
    objects (already coerced by ARCHIVE_SCHEMA), which must be stored as the plain
    "NAME|NAME" strings and ISO time string the options form expects - not the raw
    IntFlag/datetime.time values, which would render as a bare, meaningless number in the UI."""
    import_data = {
        CONF_ARCHIVE: {
            CONF_ENABLED: True,
            CONF_ARCHIVE_EVENT_SELECTION: OutcomeSelection.NO_DELIVERY | OutcomeSelection.ERROR,
            CONF_ARCHIVE_DIAGNOSTICS: OutcomeSelection.ERROR,
        },
        CONF_HOUSEKEEPING: {CONF_HOUSEKEEPING_TIME: dt.time(0, 0, 1)},
    }
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "import"}, data=import_data)
    entry = result["result"]

    assert entry.options[CONF_ARCHIVE][CONF_ARCHIVE_EVENT_SELECTION] == "NO_DELIVERY|ERROR"
    assert entry.options[CONF_ARCHIVE][CONF_ARCHIVE_DIAGNOSTICS] == "ERROR"
    assert entry.options[CONF_HOUSEKEEPING][CONF_HOUSEKEEPING_TIME] == "00:00:01"


async def test_archive_options_form_normalizes_stale_raw_values(hass: HomeAssistant) -> None:
    """Defensive path: an entry already holding raw int/time values (e.g. imported before
    the fix above existed) must still render sensible text in the options form, not numbers."""
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    entry_result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    await hass.async_block_till_done()
    entry = entry_result["result"]
    hass.config_entries.async_update_entry(
        entry,
        options={
            CONF_ARCHIVE: {CONF_ARCHIVE_EVENT_SELECTION: 30, CONF_ARCHIVE_DIAGNOSTICS: 16},
            CONF_HOUSEKEEPING: {CONF_HOUSEKEEPING_TIME: dt.time(1, 2, 3)},
        },
    )

    options_init = await hass.config_entries.options.async_init(entry.entry_id)
    menu_result = await hass.config_entries.options.async_configure(
        options_init["flow_id"], {"next_step_id": "archive"}
    )
    schema = menu_result["data_schema"]
    assert _suggested_value(schema, "event", CONF_ARCHIVE_EVENT_SELECTION) == [
        "no_delivery",
        "partial_delivery",
        "fallback_delivery",
        "error",
    ]
    assert _suggested_value(schema, "event", CONF_ARCHIVE_DIAGNOSTICS) == ["error"]

    options_init2 = await hass.config_entries.options.async_init(entry.entry_id)
    menu_result2 = await hass.config_entries.options.async_configure(
        options_init2["flow_id"], {"next_step_id": "housekeeping"}
    )
    schema2 = menu_result2["data_schema"]
    assert schema2 is not None
    prefilled2 = schema2({})
    assert prefilled2[CONF_HOUSEKEEPING_TIME] == "01:02:03"


async def test_archive_options_form_prefills_from_yaml_import(hass: HomeAssistant) -> None:
    """Regression test: opening the archive options form on an entry freshly imported from
    YAML (never touched via the UI before) must pre-fill from the imported values, not blanks."""
    import_data = {
        CONF_ARCHIVE: {
            CONF_ENABLED: True,
            CONF_ARCHIVE_PATH: "/config/archive/supernotify",
            CONF_ARCHIVE_DAYS: 9,
            CONF_ARCHIVE_MQTT_TOPIC: "supernotify/archive",
            CONF_ARCHIVE_EVENT_NAME: "my_archive_event",
        },
    }
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "import"}, data=import_data)
    entry = result["result"]

    options_init = await hass.config_entries.options.async_init(entry.entry_id)
    menu_result = await hass.config_entries.options.async_configure(
        options_init["flow_id"], {"next_step_id": "archive"}
    )
    schema = menu_result["data_schema"]
    assert _suggested_value(schema, CONF_ENABLED) is True
    assert _suggested_value(schema, "file", CONF_ARCHIVE_PATH) == "/config/archive/supernotify"
    assert _suggested_value(schema, "file", CONF_ARCHIVE_DAYS) == 9
    assert _suggested_value(schema, "mqtt", CONF_ARCHIVE_MQTT_TOPIC) == "supernotify/archive"
    assert _suggested_value(schema, "event", CONF_ARCHIVE_EVENT_NAME) == "my_archive_event"


async def test_import_without_archive_path(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "import"}, data={})
    entry = result["result"]
    assert CONF_ARCHIVE_PATH not in entry.data
    assert CONF_ARCHIVE not in entry.options


async def test_import_preserves_legacy_name(hass: HomeAssistant) -> None:
    """A legacy YAML `name:` (e.g. `name: SuperNotifier`) determines the actual registered
    notify.<name> action - the bootstrap-a-default-entry import path must carry it across so
    that name keeps working once the config entry becomes the sole owner of the service."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "import"}, data={CONF_NAME: "SuperNotifier"}
    )
    entry = result["result"]
    assert entry.data[CONF_NAME] == "SuperNotifier"


async def test_import_declines_second_entry(hass: HomeAssistant) -> None:
    first = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "import"}, data={})
    await hass.async_block_till_done()
    assert first["type"] == FlowResultType.CREATE_ENTRY

    second = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "import"}, data={})
    assert second["type"] == FlowResultType.ABORT
    assert second["reason"] == "single_instance_allowed"


async def test_user_step_creates_missing_template_path(hass: HomeAssistant, tmp_path: Path) -> None:
    """A template_path that doesn't exist yet is created on submit, not rejected - matching
    media_path's own tolerant behavior."""
    new_template_path = tmp_path / "templates" / "subdir"
    assert not new_template_path.exists()

    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result2 = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_TEMPLATE_PATH: str(new_template_path)}
    )

    assert result2["type"] == FlowResultType.CREATE_ENTRY
    assert new_template_path.exists()


async def test_user_step_rejects_unusable_template_path(hass: HomeAssistant, tmp_path: Path) -> None:
    """A template_path that can never be created (blocked by a plain file in the way) is a
    form error, not silently accepted."""
    blocking_file = tmp_path / "not_a_directory"
    blocking_file.write_text("")
    unusable_path = str(blocking_file / "templates")

    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result2 = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_TEMPLATE_PATH: unusable_path})

    assert result2["type"] == FlowResultType.FORM
    assert result2["step_id"] == "user"
    assert result2["errors"] == {CONF_TEMPLATE_PATH: "template_path_invalid"}


async def test_user_step_creates_missing_media_path(hass: HomeAssistant, tmp_path: Path) -> None:
    """A media_path that doesn't exist yet is created on submit, not rejected - matching
    MediaStorage.initialize()'s own tolerant runtime behavior (media_grab.py)."""
    new_media_path = tmp_path / "media" / "subdir"
    assert not new_media_path.exists()

    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result2 = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_MEDIA_PATH: str(new_media_path)})

    assert result2["type"] == FlowResultType.CREATE_ENTRY
    assert new_media_path.exists()


async def test_user_step_rejects_unusable_media_path(hass: HomeAssistant, tmp_path: Path) -> None:
    """A media_path that can never be created (blocked by a plain file in the way) is a form
    error, not silently accepted."""
    blocking_file = tmp_path / "not_a_directory"
    blocking_file.write_text("")
    unusable_path = str(blocking_file / "media")

    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result2 = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_MEDIA_PATH: unusable_path})

    assert result2["type"] == FlowResultType.FORM
    assert result2["step_id"] == "user"
    assert result2["errors"] == {CONF_MEDIA_PATH: "media_path_invalid"}


async def test_reconfigure_step_rejects_unusable_media_path(hass: HomeAssistant, tmp_path: Path) -> None:
    """The reconfigure step validates the same way as the user step, re-showing the
    just-submitted (invalid) values rather than reverting to the entry's prior data."""
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    entry_result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    await hass.async_block_till_done()
    entry = entry_result["result"]

    blocking_file = tmp_path / "not_a_directory"
    blocking_file.write_text("")
    unusable_path = str(blocking_file / "media")

    reconfigure = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "reconfigure", "entry_id": entry.entry_id}
    )
    result2 = await hass.config_entries.flow.async_configure(
        reconfigure["flow_id"],
        {
            CONF_TEMPLATE_PATH: TEMPLATE_DIR,
            CONF_MEDIA_PATH: unusable_path,
            CONF_MEDIA_URL_PREFIX: "/supernotify/media",
            CONF_MOBILE_DISCOVERY: True,
            CONF_RECIPIENTS_DISCOVERY: True,
        },
    )

    assert result2["type"] == FlowResultType.FORM
    assert result2["step_id"] == "reconfigure"
    assert result2["errors"] == {CONF_MEDIA_PATH: "media_path_invalid"}
    # entry untouched - the invalid submission was never applied
    assert entry.data[CONF_MEDIA_PATH] == MEDIA_DIR


async def test_user_step_rejects_media_path_holding_config(hass: HomeAssistant) -> None:
    """The media folder is served without a login, and old files in it removed, so it can't be
    the config folder, whether named outright or reached by climbing out of it"""
    for unsafe_path in (".", "media/../..", hass.config.config_dir, ".storage/media"):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
        result2 = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_MEDIA_PATH: unsafe_path})

        assert result2["type"] == FlowResultType.FORM
        assert result2["errors"] == {CONF_MEDIA_PATH: "media_path_unsafe"}


async def test_import_of_new_install_has_caller_templates_off(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "import"}, data={})
    assert result["result"].data[CONF_CALLER_TEMPLATES] is False
    assert result["result"].data[CONF_SNAPSHOT_URL_LOCAL] is True


async def test_import_of_legacy_config_keeps_caller_templates_on(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "import"}, data={CONF_NAME: "supernotify"}
    )
    assert result["result"].data[CONF_CALLER_TEMPLATES] is True
    assert result["result"].data[CONF_SNAPSHOT_URL_LOCAL] is False


async def test_reconfigure_offers_caller_templates_on_for_existing_install(hass: HomeAssistant) -> None:
    """An entry from before there was a choice has always had templates from callers rendered"""
    entry = MockConfigEntry(domain=DOMAIN, data={})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.runtime_data.context.caller_templates is True
    assert entry.runtime_data.context.media_storage.snapshot_url_local is False

    reconfigure = await entry.start_reconfigure_flow(hass)
    marker = next(m for m in reconfigure["data_schema"].schema if m == CONF_CALLER_TEMPLATES)
    assert marker.default() is True
    marker = next(m for m in reconfigure["data_schema"].schema if m == CONF_SNAPSHOT_URL_LOCAL)
    assert marker.default() is False
