import datetime as dt
from unittest.mock import Mock

from pytest import fixture

from custom_components.supernotify.common import (
    CallRecord,
    DupeChecker,
    boolify,
    ensure_dict,
    ensure_list,
    int_or_none,
    safe_extend,
    safe_get,
)
from custom_components.supernotify.const import ATTR_DUPE_POLICY_MT, ATTR_DUPE_POLICY_NONE, CONF_DUPE_POLICY
from custom_components.supernotify.delivery import Delivery
from custom_components.supernotify.envelope import Envelope
from custom_components.supernotify.notification import Notification
from custom_components.supernotify.transport import Transport


def test_int_or_none():
    assert int_or_none("cheese!") is None
    assert int_or_none(23) == 23
    assert int_or_none("23") == 23
    assert int_or_none(23.12) == 23
    assert int_or_none("-23") == -23
    assert int_or_none("") is None


def test_safe_get():
    assert safe_get(None, "foo") is None
    assert safe_get({}, "foo") is None
    assert safe_get({"foo": "fum"}, "foo") == "fum"


def test_safe_extend():
    assert safe_extend(None, None) == []  # type:ignore[invalid-argument-type]
    assert safe_extend(1, 3) == [1, 3]  # type:ignore[invalid-argument-type]
    assert safe_extend([], 3) == [3]
    assert safe_extend([1], (2, 3)) == [1, 2, 3]
    assert safe_extend([1, 2], 3) == [1, 2, 3]


def test_ensure_list():
    assert ensure_list((1, 2, 3)) == [1, 2, 3]
    assert ensure_list([1, 2, 3]) == [1, 2, 3]
    assert ensure_list([]) == []
    assert ensure_list(3) == [3]
    assert ensure_list("foo") == ["foo"]


def test_ensure_dict():
    assert ensure_dict({}) == {}
    assert ensure_dict(None) == {}
    assert ensure_dict(["a", 123]) == {"a": None, 123: None}
    assert ensure_dict(["a", 123], default=False) == {"a": False, 123: False}
    assert ensure_dict({"a": 123}) == {"a": 123}
    assert ensure_dict("a", default=123) == {"a": 123}


def test_call_record():
    assert CallRecord(
        dt.datetime(2026, 3, 12, 8, 14, 3, 100, tzinfo=dt.UTC), 13.4, "switch", "toggle", {}, None, None
    ).contents() == {
        "timestamp": "2026-03-12T08:14:03.000100+00:00",
        "domain": "switch",
        "action": "toggle",
        "action_data": {},
        "elapsed": 13.4,
        "debug": False,
    }


@fixture
def delivery() -> Delivery:
    d = Mock(Delivery, name="test_delivery", message=None, title=None, tracking={})
    d.name = "testdel"
    d.transport = Mock(Transport, "test_transport")
    d.transport.name = "testtrans"
    d.supported_features = d.dropped_features = 0
    return d


def send(uut: DupeChecker, envelope: Envelope, dry_run: bool = False) -> bool:
    """Check as a delivery does, recording what wasn't a dupe as successfully sent"""
    dupe: bool = uut.check(envelope, dry_run=dry_run)
    if not dupe:
        uut.record(envelope, dry_run=dry_run)
    return dupe


def test_dupe_check_suppresses_same_priority_and_message(delivery: Delivery) -> None:
    uut = DupeChecker({})
    e1 = Envelope(delivery, Notification(Mock(), "message here", "title here"))
    assert send(uut, e1) is False
    e2 = Envelope(delivery, Notification(Mock(), "message here", "title here"))
    assert send(uut, e2) is True


def test_dupe_check_allows_higher_priority_and_same_message(delivery: Delivery) -> None:
    uut = DupeChecker({})
    e1 = Envelope(delivery, Notification(Mock(), "message here", "title here"))
    assert send(uut, e1) is False
    e2 = Envelope(delivery, Notification(Mock(), "message here", "title here"), data={"priority": "high"})
    assert send(uut, e2) is False


def test_dupe_policy_mt_suppresses_same_message(delivery: Delivery) -> None:
    uut = DupeChecker({CONF_DUPE_POLICY: ATTR_DUPE_POLICY_MT})
    e1 = Envelope(delivery, Notification(Mock(), "message here", "title here"))
    assert send(uut, e1) is False
    e2 = Envelope(delivery, Notification(Mock(), "message here", "title here"))
    assert send(uut, e2) is True


def test_dupe_policy_mt_suppresses_higher_priority_same_message(delivery: Delivery) -> None:
    """Unlike MTSLP, MT suppresses even when priority escalates."""
    uut = DupeChecker({CONF_DUPE_POLICY: ATTR_DUPE_POLICY_MT})
    e1 = Envelope(delivery, Notification(Mock(), "message here", "title here"))
    assert send(uut, e1) is False
    e2 = Envelope(delivery, Notification(Mock(), "message here", "title here"), data={"priority": "high"})
    assert send(uut, e2) is True


def test_dupe_policy_mt_allows_different_message(delivery: Delivery) -> None:
    uut = DupeChecker({CONF_DUPE_POLICY: ATTR_DUPE_POLICY_MT})
    e1 = Envelope(delivery, Notification(Mock(), "message here", "title here"))
    assert send(uut, e1) is False
    e2 = Envelope(delivery, Notification(Mock(), "different message", "title here"))
    assert send(uut, e2) is False


def test_dupe_check_allows_different_camera_entity_same_message(delivery: Delivery) -> None:
    uut = DupeChecker({})
    e1 = Envelope(
        delivery,
        Notification(Mock(), "message here", "title here", action_data={"media": {"camera_entity_id": "camera.a"}}),
    )
    assert send(uut, e1) is False
    e2 = Envelope(
        delivery,
        Notification(Mock(), "message here", "title here", action_data={"media": {"camera_entity_id": "camera.b"}}),
    )
    assert send(uut, e2) is False


def test_dupe_check_suppresses_same_camera_entity_and_message(delivery: Delivery) -> None:
    uut = DupeChecker({})
    e1 = Envelope(
        delivery,
        Notification(Mock(), "message here", "title here", action_data={"media": {"camera_entity_id": "camera.a"}}),
    )
    assert send(uut, e1) is False
    e2 = Envelope(
        delivery,
        Notification(Mock(), "message here", "title here", action_data={"media": {"camera_entity_id": "camera.a"}}),
    )
    assert send(uut, e2) is True


def test_dupe_check_allows_different_clip_url_same_message(delivery: Delivery) -> None:
    uut = DupeChecker({})
    e1 = Envelope(
        delivery,
        Notification(Mock(), "message here", "title here", action_data={"media": {"clip_url": "http://cam/1.mp4"}}),
    )
    assert send(uut, e1) is False
    e2 = Envelope(
        delivery,
        Notification(Mock(), "message here", "title here", action_data={"media": {"clip_url": "http://cam/2.mp4"}}),
    )
    assert send(uut, e2) is False


def test_dupe_check_suppresses_different_snapshot_url_same_message(delivery: Delivery) -> None:
    """Frigate mints a unique thumbnail per detection, so it must not defeat dupe detection"""
    uut = DupeChecker({})
    e1 = Envelope(
        delivery,
        Notification(Mock(), "message here", "title here", action_data={"media": {"snapshot_url": "http://cam/1.jpg"}}),
    )
    assert send(uut, e1) is False
    e2 = Envelope(
        delivery,
        Notification(Mock(), "message here", "title here", action_data={"media": {"snapshot_url": "http://cam/2.jpg"}}),
    )
    assert send(uut, e2) is True


def test_dupe_check_suppressed_dupes_do_not_extend_ttl(delivery: Delivery) -> None:
    """Repeated triggers inside the TTL must not keep the original alive indefinitely"""
    now = [0.0]
    uut = DupeChecker({}, timer=lambda: now[0])
    assert send(uut, Envelope(delivery, Notification(Mock(), "message here", "title here"))) is False
    for t in (60, 110):
        now[0] = t
        assert send(uut, Envelope(delivery, Notification(Mock(), "message here", "title here"))) is True
    now[0] = 130
    assert send(uut, Envelope(delivery, Notification(Mock(), "message here", "title here"))) is False


def test_dupe_check_dry_run_does_not_suppress_live(delivery: Delivery) -> None:
    uut = DupeChecker({})
    assert send(uut, Envelope(delivery, Notification(Mock(), "message here", "title here")), dry_run=True) is False
    assert send(uut, Envelope(delivery, Notification(Mock(), "message here", "title here"))) is False
    assert len(uut.cache) == 1
    assert len(uut.dry_run_cache) == 1


def test_dupe_check_dry_run_sees_live_cache(delivery: Delivery) -> None:
    uut = DupeChecker({})
    assert send(uut, Envelope(delivery, Notification(Mock(), "message here", "title here"))) is False
    assert send(uut, Envelope(delivery, Notification(Mock(), "message here", "title here")), dry_run=True) is True
    assert len(uut.dry_run_cache) == 0


def test_dupe_check_dry_run_sees_dry_run_cache(delivery: Delivery) -> None:
    uut = DupeChecker({})
    assert send(uut, Envelope(delivery, Notification(Mock(), "message here", "title here")), dry_run=True) is False
    assert send(uut, Envelope(delivery, Notification(Mock(), "message here", "title here")), dry_run=True) is True
    assert len(uut.cache) == 0


def test_dupe_check_dry_run_respects_priority_policy(delivery: Delivery) -> None:
    uut = DupeChecker({})
    assert send(uut, Envelope(delivery, Notification(Mock(), "message here", "title here"))) is False
    e2 = Envelope(delivery, Notification(Mock(), "message here", "title here"), data={"priority": "high"})
    assert send(uut, e2, dry_run=True) is False


def test_dupe_policy_none_never_suppresses(delivery: Delivery) -> None:
    uut = DupeChecker({CONF_DUPE_POLICY: ATTR_DUPE_POLICY_NONE})
    e1 = Envelope(delivery, Notification(Mock(), "message here", "title here"))
    assert send(uut, e1) is False
    e2 = Envelope(delivery, Notification(Mock(), "message here", "title here"))
    assert send(uut, e2) is False


def test_dupe_check_does_not_record_until_sent(delivery: Delivery) -> None:
    """A failed send isn't recorded, so a retry isn't suppressed as a dupe of it"""
    uut = DupeChecker({})
    assert uut.check(Envelope(delivery, Notification(Mock(), "message here", "title here"))) is False
    assert uut.check(Envelope(delivery, Notification(Mock(), "message here", "title here"))) is False
    assert len(uut.cache) == 0


def test_dupe_check_evicts_oldest_when_full(delivery: Delivery) -> None:
    uut = DupeChecker({"size": 2})
    for message in ("first", "second", "third"):
        assert send(uut, Envelope(delivery, Notification(Mock(), message))) is False
    assert len(uut.cache) == 2
    assert send(uut, Envelope(delivery, Notification(Mock(), "first"))) is False
    assert send(uut, Envelope(delivery, Notification(Mock(), "third"))) is True


def test_dupe_check_size_zero_remembers_nothing(delivery: Delivery) -> None:
    uut = DupeChecker({"size": 0})
    assert send(uut, Envelope(delivery, Notification(Mock(), "first"))) is False
    assert send(uut, Envelope(delivery, Notification(Mock(), "first"))) is False


class TestBoolify:
    def test_true_bool(self):
        assert boolify(True, default=False) is True

    def test_false_bool(self):
        assert boolify(False, default=True) is False

    def test_string_false_lowercase(self):
        assert boolify("false", default=True) is False

    def test_string_false_capitalized(self):
        assert boolify("False", default=True) is False

    def test_string_zero(self):
        assert boolify("0", default=True) is False

    def test_string_no(self):
        assert boolify("no", default=True) is False

    def test_string_off(self):
        assert boolify("off", default=True) is False

    def test_string_true(self):
        assert boolify("true", default=False) is True

    def test_string_yes(self):
        assert boolify("yes", default=False) is True

    def test_integer_one(self):
        assert boolify(1, default=False) is True

    def test_integer_zero(self):
        assert boolify(0, default=True) is False

    def test_empty_string(self):
        assert boolify("", default=True) is False

    def test_none_true(self):
        assert boolify(None, default=True)

    def test_none_false(self):
        assert not boolify(None, default=False)


def test_canonical_priority():
    from custom_components.supernotify.common import canonical_priority

    assert canonical_priority("highest") == "critical"
    assert canonical_priority("normal") == "medium"
    assert canonical_priority("lowest") == "minimum"
    assert canonical_priority("high") == "high"
    assert canonical_priority("most_urgent") == "most_urgent"  # a custom priority is left as it is
    assert canonical_priority(4) == 4
