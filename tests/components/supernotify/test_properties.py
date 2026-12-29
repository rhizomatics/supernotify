"""Property tests, checking what the docs promise over generated input rather than chosen examples.

No `hass` fixture, as it's set up once for a test and not for each example Hypothesis generates. The
examples are the same on every run, with those that once found a bug always tried first.
"""

from __future__ import annotations

import datetime as dt
import json
from typing import Any
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfo

from homeassistant.core import Event
from homeassistant.util import dt as dt_util
from hypothesis import example, given, settings
from hypothesis import strategies as st

from custom_components.supernotify.model import CommandType, GlobalTargetType, RecipientType
from custom_components.supernotify.snoozer import Snooze, Snoozer
from custom_components.supernotify.target import Target
from custom_components.supernotify.transports.alexa_media_player import AlexaMediaPlayerTransport

# no time limit for each example, as CI machines vary
PROFILE = settings(max_examples=100, deadline=None, derandomize=True, database=None)

MINUTE = dt.timedelta(minutes=1)
SECOND = dt.timedelta(seconds=1)

# ---- How long a snooze lasts

# when the clocks change in 2026, by half an hour on Lord Howe Island
SPRING = dt.datetime(2026, 3, 29, 1, tzinfo=dt.UTC)
AUTUMN = dt.datetime(2026, 10, 25, 1, tzinfo=dt.UTC)
CLOCK_CHANGES = [
    ("Europe/London", SPRING),
    ("Europe/London", AUTUMN),
    ("America/New_York", dt.datetime(2026, 3, 8, 7, tzinfo=dt.UTC)),
    ("America/New_York", dt.datetime(2026, 11, 1, 6, tzinfo=dt.UTC)),
    ("Australia/Lord_Howe", dt.datetime(2026, 4, 4, 15, tzinfo=dt.UTC)),
    ("Australia/Lord_Howe", dt.datetime(2026, 10, 3, 15, 30, tzinfo=dt.UTC)),
]


@PROFILE
@given(
    change=st.sampled_from(CLOCK_CHANGES),
    before=st.integers(-120, 24 * 60),
    minutes=st.integers(1, 2 * 24 * 60),
    restarted=st.booleans(),
)
@example(change=("Europe/London", SPRING), before=15, minutes=60, restarted=False)
@example(change=("Europe/London", AUTUMN), before=15, minutes=60, restarted=False)
def test_snooze_lasts_as_long_as_asked(
    change: tuple[str, dt.datetime], before: int, minutes: int, restarted: bool
) -> None:
    """`minutes: 30` is "for some minutes", whatever the clocks do, and whether or not there's a restart"""
    zone = ZoneInfo(change[0])
    start = change[1] - before * MINUTE
    end = start + minutes * MINUTE
    instant = start
    with (
        patch.object(dt_util, "utcnow", lambda: instant),
        patch.object(dt_util, "now", lambda time_zone=None: instant.astimezone(time_zone or zone)),
    ):
        uut = Snooze(GlobalTargetType.EVERYTHING, RecipientType.EVERYONE, snooze_for=minutes * MINUTE)
        if restarted:
            restored = Snooze.from_storage_dict(json.loads(json.dumps(uut.to_storage_dict())))
            assert restored is not None
            uut = restored
        instant = end - SECOND
        assert uut.active(), "ended early"
        instant = end + SECOND
        assert not uut.active(), "still going"


# ---- Mobile actions

delivery_names = st.lists(st.sampled_from(["email", "hall", "chime", "2", "10"]), min_size=1, max_size=3).map("_".join)


@PROFILE
@given(name=delivery_names)
@example(name="email_2")
def test_silence_and_resume_are_for_the_delivery_named(name: str) -> None:
    """Neither takes minutes, so a number at the end can only be part of the name"""
    uut = Snoozer()
    for cmd, expected in ((CommandType.SILENCE, [(name, None)]), (CommandType.NORMAL, [])):
        action = f"SUPERNOTIFY_{cmd}_EVERYONE_DELIVERY_{name}"
        uut.handle_command_event(Event("mobile_app_notification_action", {"action": action}))
        assert [(s["target"], s["snooze_until"]) for s in uut.export()] == expected


# ---- Targets

# spaced as each country writes them, most from the numbers its regulator reserves for examples
PHONES = [
    "+44 20 7946 0958",
    "+44 (0)20 7946 0958",
    "020 7946 0958",
    "07700 900123",
    "+1 555-555-0123",
    "(555) 555-0123",
    "+33 1 99 00 12 34",
    "01.99.00.12.34",
    "+49 30 23125000",
    "+39 06 5550 1234",
    "+61 491 570 156",
]
names = st.text("abcdefghijklmnopqrstuvwxyz0123456789", min_size=1, max_size=6)
# each category, with values only accepted because the category is given with them
values: dict[str, st.SearchStrategy[str]] = {
    "entity_id": st.builds("{}.{}".format, st.sampled_from(["notify", "siren"]), names),
    "device_id": st.text("0123456789abcdef", min_size=32, max_size=32),
    "email": st.builds("{}@{}.org".format, names, names) | st.just("root@localhost"),
    "phone": st.sampled_from([*PHONES, "72345"]),
    "mobile_app_id": names.map("mobile_app_{}".format),
    "topic": st.builds("{}/{}".format, names, names),
    "telegram_chat_id": st.integers(-(10**13), 10**10).map(str),
}
entries = st.sampled_from(sorted(values)).flatmap(lambda c: st.tuples(st.just(c), values[c]))


@PROFILE
@given(st.lists(entries, max_size=8, unique=True))
@example([("phone", "+44 20 7946 0958")])
@example([("phone", "72345")])
def test_copying_selecting_and_splitting_lose_nothing(pairs: list[tuple[str, str]]) -> None:
    expected: dict[str, list[str]] = {}
    for category, value in pairs:
        expected.setdefault(category, []).append(value)
    uut = Target([f"{category}:{value}" for category, value in pairs])
    hass_api: Any = Mock(group_members=Mock(return_value=None))

    assert uut.as_dict() == expected
    assert uut.safe_copy().as_dict() == expected
    assert uut.direct().as_dict() == expected
    assert uut.select([], (), hass_api).as_dict() == expected
    split = uut.with_specific_data({"sound": "chirp"}).split_by_target_data() if pairs else []
    assert [t.as_dict() for t in split] == ([expected] if pairs else [])


@PROFILE
@given(st.sampled_from(PHONES), st.sampled_from([" ", "-", "", "\u00a0"]))
def test_phone_number_is_recognized_however_it_is_spaced(number: str, separator: str) -> None:
    number = number.replace(" ", separator)
    assert Target(number).as_dict() == {"phone": [number]}


@PROFILE
@given(st.integers(10**7, 10**15 - 1))
@example(4493932323200)
def test_unquoted_phone_number_is_the_same_as_quoted(number: int) -> None:
    """YAML gives `- +4493932323200` as a number"""
    assert Target([number]).as_dict() == Target([str(number)]).as_dict() == {"phone": [str(number)]}


# ---- Text for voice assistants

urls = st.builds(
    "{}://{}{}".format,
    st.sampled_from(["http", "https", "HTTPS"]),
    st.sampled_from(["example.org", "192.168.1.5:8123", "[fd00::5]:8123", "ha.local", "[id"]),
    st.sampled_from(["", "/", "/lovelace/cam_1?x=1&y=2#top", "/api/[id]"]),
)
wrapped_urls = st.builds(
    lambda wrap, url: wrap.format(url), st.sampled_from(["{}", "{}.", "({})", "<{}>", '"{}"', "_{}_"]), urls
)
words = st.sampled_from(["Door", "open", "21°C", "-3", "£5", "café", "front_door", "🚨", "3 > 2", "and/or", "//["])


@PROFILE
@given(st.lists(words | wrapped_urls, min_size=1, max_size=6))
@example(["(http://example.org)"])
@example(["//["])
def test_urls_are_not_read_out(message: list[str]) -> None:
    """docs/usage/voice.md: "strip out URLs (where beginning with a scheme like `https:`)", and nothing else"""
    uut = AlexaMediaPlayerTransport(Mock())
    spoken = uut.simplify(" ".join(message), strip_urls=True) or ""
    assert "://" not in spoken
    without_urls = " ".join(word for word in message if "://" not in word)
    assert spoken.split() == (uut.simplify(without_urls) or "").split()
