from __future__ import annotations

import pytest
import voluptuous as vol

from custom_components.supernotify.const import (
    ATTR_EMAIL,
    ATTR_MEDIA,
    ATTR_MEDIA_SNAPSHOT_PATH,
    ATTR_SCENARIOS_CONSTRAIN,
    CONF_DATA,
    CONF_DELIVERY_DEFAULTS,
    CONF_OCCUPANCY,
    CONF_PERSON,
    CONF_TEMPLATE,
    CONF_USER_ID,
    OCCUPANCY_ALL_IN,
)
from custom_components.supernotify.schema import NOTIFY_ACTION_SCHEMA, RECIPIENT_SCHEMA, TARGET_SCHEMA, TRANSPORT_SCHEMA


def test_transport_delivery_defaults_accepts_delivery_only_fields() -> None:
    """delivery_defaults can now set template/message/title/alias/occupancy/conditions -
    fields previously only valid on an explicit Delivery - so a Transport alone can carry
    them without needing a Delivery to be defined."""
    validated = TRANSPORT_SCHEMA({
        CONF_DELIVERY_DEFAULTS: {CONF_TEMPLATE: "transport_template", CONF_OCCUPANCY: OCCUPANCY_ALL_IN},
    })
    assert validated[CONF_DELIVERY_DEFAULTS][CONF_TEMPLATE] == "transport_template"
    assert validated[CONF_DELIVERY_DEFAULTS][CONF_OCCUPANCY] == OCCUPANCY_ALL_IN


def test_target_schema_email_list_stays_strings() -> None:
    validated = TARGET_SCHEMA({ATTR_EMAIL: ["tester1@example.com"]})
    assert validated[ATTR_EMAIL] == ["tester1@example.com"]
    assert all(isinstance(address, str) for address in validated[ATTR_EMAIL])


def test_notify_action_schema_allows_null_in_nested_data() -> None:
    """Regression test: the HA UI leaves an untouched multi-select field (e.g.

    constrain_scenarios) as an explicit null rather than omitting it, and that null can end
    up nested inside the generic passthrough `data:` field alongside other extra data. That
    nested value previously failed schema validation, since DATA_SCHEMA only accepted str,
    int, bool, float, dict or list - not None.
    """
    validated = NOTIFY_ACTION_SCHEMA({
        "message": "Frigate Daily Summary",
        "target": ["person.home_owner"],
        CONF_DATA: {"delivery": ["plain_email"], ATTR_SCENARIOS_CONSTRAIN: None},
    })
    assert validated[CONF_DATA][ATTR_SCENARIOS_CONSTRAIN] is None


def test_notify_action_schema_accepts_media_snapshot_image_path() -> None:
    """Regression test: snapshot_image_path is documented and handled by media_grab, but was
    missing from MEDIA_SCHEMA so validation rejected it as an extra key."""
    validated = NOTIFY_ACTION_SCHEMA({
        "message": "hello",
        ATTR_MEDIA: {ATTR_MEDIA_SNAPSHOT_PATH: "/config/media/supernotify/image/shot.jpg"},
    })
    assert validated[ATTR_MEDIA][ATTR_MEDIA_SNAPSHOT_PATH] == "/config/media/supernotify/image/shot.jpg"


@pytest.mark.parametrize("reprocess", ["always", "never", "preserve"])
def test_notify_action_schema_accepts_media_reprocess(reprocess: str) -> None:
    """Regression test: reprocess is documented and read by media_grab from media, but was
    missing from MEDIA_SCHEMA so validation rejected it as an extra key."""
    validated = NOTIFY_ACTION_SCHEMA({"message": "hello", ATTR_MEDIA: {"reprocess": reprocess}})
    assert validated[ATTR_MEDIA]["reprocess"] == reprocess


def test_notify_action_schema_rejects_invalid_media_reprocess() -> None:
    with pytest.raises(vol.Invalid):
        NOTIFY_ACTION_SCHEMA({"message": "hello", ATTR_MEDIA: {"reprocess": "bogus"}})


def test_recipient_schema_accepts_user_id_without_person() -> None:
    """A household that only sets up HA Users (no Person records) can still be a recipient."""
    validated = RECIPIENT_SCHEMA({CONF_USER_ID: "abc123"})
    assert validated[CONF_USER_ID] == "abc123"
    assert CONF_PERSON not in validated


def test_recipient_schema_accepts_person_without_user_id() -> None:
    validated = RECIPIENT_SCHEMA({CONF_PERSON: "person.alice"})
    assert validated[CONF_PERSON] == "person.alice"


def test_recipient_schema_rejects_recipient_with_no_person_user_id_or_alias() -> None:
    with pytest.raises(vol.Invalid):
        RECIPIENT_SCHEMA({"email": "nobody@example.com"})


def test_recipient_schema_accepts_alias_alone_for_someone_not_a_user() -> None:
    assert RECIPIENT_SCHEMA({"alias": "Granny", "email": "granny@example.com"})["alias"] == "Granny"


def test_target_exclude_only_accepted_by_notify_action() -> None:
    target = {"floor_id": "ground", "exclude": {"area_id": "kitchen"}}
    assert NOTIFY_ACTION_SCHEMA({"target": target})["target"] == {
        "floor_id": ["ground"],
        "exclude": {"area_id": ["kitchen"]},
    }
    # not a target category in delivery, recipient or scenario config
    with pytest.raises(vol.Invalid):
        TARGET_SCHEMA(target)
