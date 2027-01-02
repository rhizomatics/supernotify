"""Miscellaneous helper functions.

No same pkg dependencies permitted
"""

from __future__ import annotations

import datetime as dt
import hashlib
import logging
import re
import time
from abc import abstractmethod
from collections.abc import Callable, KeysView
from dataclasses import dataclass, field
from enum import Enum
from typing import TYPE_CHECKING, Any

from .const import (
    ATTR_DUPE_POLICY_MT,
    ATTR_DUPE_POLICY_MTSLP,
    ATTR_DUPE_POLICY_NONE,
    CONF_DUPE_POLICY,
    CONF_SIZE,
    CONF_TTL,
    PRIORITY_SYNONYMS,
    PRIORITY_VALUES,
)

if TYPE_CHECKING:
    from homeassistant.helpers.typing import ConfigType

_LOGGER = logging.getLogger(__name__)

_FALSY_STRINGS = frozenset({"false", "0", "no", "off", ""})


def safe_get(probably_a_dict: dict[Any, Any] | None, key: Any, default: Any = None) -> Any:  # ruff: ignore[any-type]
    probably_a_dict = probably_a_dict or {}
    return probably_a_dict.get(key, default)


def safe_extend(target: list[Any] | Any, extension: list[Any] | tuple[Any] | Any) -> list[Any]:  # ruff: ignore[any-type]
    if target is None:
        target = []
    elif not isinstance(target, list):
        target = [target]
    if isinstance(extension, list | tuple):
        target.extend(extension)
    elif extension:
        target.append(extension)
    return target


def nullable_ensure_list(v: Any) -> list[Any] | None:  # ruff: ignore[any-type]
    if v is None:
        return None
    return ensure_list(v)


def canonical_priority(priority: Any) -> Any:  # ruff: ignore[any-type]
    """Supernotify's own name for a priority given by a synonym, such as `highest` for `critical`"""
    return PRIORITY_SYNONYMS.get(priority, priority) if isinstance(priority, str) else priority


def spoken_name(name: str) -> str:
    """A name as it would be said, ignoring case, underscores and extra spaces, for matching spoken tags"""
    return " ".join(name.replace("_", " ").casefold().split())


def ensure_list(v: Any) -> list[Any]:  # ruff: ignore[any-type]
    if v is None:
        return []
    if isinstance(v, list):
        return v
    if isinstance(v, tuple):
        return list(v)
    return [v]


def ensure_dict(v: Any, default: Any = None) -> dict[Any, Any]:  # ruff: ignore[any-type]
    if v is None:
        return {}
    if isinstance(v, dict):
        return v
    if isinstance(v, set | list):
        return dict.fromkeys(v, default)
    return {v: default}


def sanitize(v: Any, minimal: bool = True, top_level_keys_only: bool = False, **kwargs: Any) -> Any:  # ruff: ignore[any-type]
    if isinstance(v, dt.datetime | dt.time | dt.date):
        return v.isoformat()
    if isinstance(v, str | int | float | bool):
        return v
    if isinstance(v, list | KeysView):
        return [sanitize(vv, minimal=minimal, **kwargs) for vv in v]
    if isinstance(v, tuple):
        return (sanitize(vv, minimal=minimal, **kwargs) for vv in v)
    if isinstance(v, dict):
        if top_level_keys_only:
            return [sanitize(k, minimal, **kwargs) for k in v]
        return {k: sanitize(vv, minimal=minimal, **kwargs) for k, vv in v.items()}
    if isinstance(v, Enum):
        return str(v)
    if isinstance(v, object):
        if hasattr(v, "contents"):
            return sanitize(v.contents(**kwargs), minimal=minimal, **kwargs)
        if hasattr(v, "as_dict"):
            return v.as_dict(**kwargs)
    return None


@dataclass
class CallRecord:
    timestamp: dt.datetime | None = field()
    elapsed: float = field()
    domain: str | None = field(default=None)
    action: str | None = field(default=None)
    action_data: dict[str, Any] | None = field(default=None)
    target_data: dict[str, Any] | None = field(default=None)
    exception: str | None = field(default=None)
    debug: bool = field(default=False)
    service_response: dict[str, Any] | None = field(default=None)

    def contents(self, **_kwargs: Any) -> dict[str, Any]:
        result = {
            "timestamp": self.timestamp.isoformat() if self.timestamp else None,
            "domain": self.domain,
            "action": self.action,
            "action_data": self.action_data,
            "elapsed": self.elapsed,
            "debug": self.debug,
        }
        if self.target_data is not None:
            result["target_data"] = self.target_data
        if self.exception is not None:
            result["exception"] = self.exception
        if self.service_response is not None:
            result["service_response"] = self.service_response
        return result


# how many trackers are remembered, the least recently sent forgotten first
TRACKED_MAX = 1000


class DupeCheckable:
    id: str
    priority: str

    @abstractmethod
    def hash(self) -> int:
        raise NotImplementedError

    def tracked(self) -> tuple[str, int, str] | None:
        """What it would take the place of: its delivery, a hash of its targets, and its tracker, if it has one"""
        return None


class DupeChecker:
    """Apply the duplicate checking policy to duplicate candidates"""

    def __init__(self, dupe_check_config: ConfigType, timer: Callable[[], float] = time.monotonic) -> None:
        self.policy = dupe_check_config.get(CONF_DUPE_POLICY, ATTR_DUPE_POLICY_MTSLP)
        self.size: int = dupe_check_config.get(CONF_SIZE, 100)
        self.ttl: int = dupe_check_config.get(CONF_TTL, 120)
        self.timer = timer
        # when each live send expires, key is (message hash, priority), oldest first
        self.cache: dict[tuple[int, int], float] = {}
        # separate cache for dry runs, so a dry run never suppresses the live send that follows it
        self.dry_run_cache: dict[tuple[int, int], float] = {}
        # trackers sent, and by dry runs, oldest first. Kept beyond the TTL, since what was sent may still be showing
        self.tracked: dict[tuple[str, int, str], None] = {}
        self.dry_run_tracked: dict[tuple[str, int, str], None] = {}

    def check(self, dupe_candidate: DupeCheckable, dry_run: bool = False, replaces: bool = False) -> bool:
        """Return True if the candidate is a dupe of one recorded within the TTL.

        A live send checks only the live cache. A dry run checks both caches, so it
        reports a dupe a live send would suppress.

        Where it replaces the last with the same tracker, it's never a dupe once there is one,
        which would be left out of date. The first for a tracker replaces nothing, so is checked.
        """
        if self.policy == ATTR_DUPE_POLICY_NONE:
            return False
        if (
            replaces
            and (tracked := dupe_candidate.tracked()) is not None
            and (tracked in self.tracked or (dry_run and tracked in self.dry_run_tracked))
        ):
            return False
        hashed: int = dupe_candidate.hash()
        ranked_priority: int = PRIORITY_VALUES.get(dupe_candidate.priority, 3)
        caches = (self.cache, self.dry_run_cache) if dry_run else (self.cache,)
        dupe: bool = any(self._matches(cache, hashed, ranked_priority) for cache in caches)
        if dupe:
            _LOGGER.debug("SUPERNOTIFY Detected dupe: %s", dupe_candidate.id)
        return dupe

    def record(self, dupe_candidate: DupeCheckable, dry_run: bool = False) -> None:
        """Remember a candidate that was sent, so a repeat within the TTL is a dupe.

        Only what was delivered is recorded, so a failed send can be retried, and a
        suppressed dupe doesn't keep resetting the TTL.
        """
        if self.policy == ATTR_DUPE_POLICY_NONE or self.size < 1:
            return
        cache = self.dry_run_cache if dry_run else self.cache
        self._expire(cache)
        key = (dupe_candidate.hash(), PRIORITY_VALUES.get(dupe_candidate.priority, 3))
        cache.pop(key, None)
        while len(cache) >= self.size:
            del cache[next(iter(cache))]
        cache[key] = self.timer() + self.ttl
        if (tracked := dupe_candidate.tracked()) is not None:
            trackers = self.dry_run_tracked if dry_run else self.tracked
            trackers.pop(tracked, None)
            while len(trackers) >= TRACKED_MAX:
                del trackers[next(iter(trackers))]
            trackers[tracked] = None

    def _expire(self, cache: dict[tuple[int, int], float]) -> None:
        now: float = self.timer()
        for key in [k for k, expires in cache.items() if expires <= now]:
            del cache[key]

    def _matches(self, cache: dict[tuple[int, int], float], hashed: int, ranked_priority: int) -> bool:
        self._expire(cache)
        if self.policy == ATTR_DUPE_POLICY_MTSLP:
            return any(prev_hash == hashed and prev_prior >= ranked_priority for prev_hash, prev_prior in cache)
        if self.policy == ATTR_DUPE_POLICY_MT:
            return any(prev_hash == hashed for prev_hash, _prev_prior in cache)
        return False


# leaves room for the digest of a tracker_id within 64 characters
SAFE_DEVICE_ID: re.Pattern[str] = re.compile(r"[A-Za-z0-9_-]{1,47}")


def tracker_key(tracker_device_id: str | None, tracker_id: str | None) -> str:
    """What a tracked notification or live activity is known by

    Also a live activity's Companion App tag, which iOS takes only as letters, digits, - and _, up to 64 characters, and
    a Herald card's id, which is much the same. A device's id is already that, and the caller's id, free form, goes in as a digest. Each kind is
    kept apart: a device's is hex alone, with an id it's followed by `_`, and an id alone starts `id_`"""
    if tracker_device_id and not SAFE_DEVICE_ID.fullmatch(tracker_device_id):
        # not a device's id at all, such as its name, which would otherwise have the notification refused
        tracker_device_id = f"device_{hashlib.sha256(tracker_device_id.encode()).hexdigest()[:16]}"
    if tracker_id is None:
        return str(tracker_device_id)
    digest = hashlib.sha256(tracker_id.encode()).hexdigest()[:16]
    return f"{tracker_device_id}_{digest}" if tracker_device_id else f"id_{digest}"


def tracker_label(tracker_device_id: str | None, tracker_id: str | None) -> str:
    """A tracker as the caller gave it, for logs and errors"""
    return ", ".join(
        f"{name} {value}" for name, value in (("device", tracker_device_id), ("id", tracker_id)) if value is not None
    )


def boolify(value: Any, default: bool) -> bool:  # ruff: ignore[any-type]
    """Convert a value to bool, correctly handling string 'false'/'true'.

    Python's built-in bool() treats any non-empty string as True, so
    bool("false") == True.  This helper avoids that pitfall for values
    that may arrive as YAML strings or Jinja2 template results.
    """
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() not in _FALSY_STRINGS
    return bool(value)


def int_or_none(v: Any) -> int | None:  # ruff: ignore[any-type]
    if v is not None:
        try:
            return int(v)
        except ValueError:
            _LOGGER.debug("SUPERNOTIFY Invalid int value %s", v)
    return None
