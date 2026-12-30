"""Every `supernotify.notify` example in the docs must be a call the action would accept, in the
current (non-legacy) shape - the docs are what users copy, and a wrong example otherwise only
surfaces as a bug report."""

import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast

import pytest
import voluptuous as vol
import yaml
from _pytest.mark.structures import ParameterSet

from custom_components.supernotify.actions import lift_legacy_nested_data
from custom_components.supernotify.schema import NOTIFY_ACTION_SCHEMA, TRANSPORT_SCHEMA

ROOT = Path(__file__).parents[3]
ACTION = "supernotify.notify"
NOTIFY_FIELDS: frozenset[str] = frozenset(str(key) for key in NOTIFY_ACTION_SCHEMA.validators[-1].schema)
# a sanity floor, so a parsing regression can't silently turn this into a test of nothing
MIN_EXAMPLES = 20


class _Unresolved:
    """Stands in for values only known at runtime, e.g. blueprint `!input`"""


class _DocLoader(yaml.SafeLoader):
    pass


_DocLoader.add_multi_constructor("!", lambda _loader, _suffix, _node: _Unresolved())


def _is_runtime_value(value: object) -> bool:
    return isinstance(value, _Unresolved) or (isinstance(value, str) and ("{{" in value or "{%" in value))


def _prune_runtime_values(obj: object) -> object:
    """Drop values Home Assistant would only resolve at call time, which can't be schema checked"""
    if isinstance(obj, dict):
        return {k: _prune_runtime_values(v) for k, v in obj.items() if not _is_runtime_value(v)}
    if isinstance(obj, list):
        return [_prune_runtime_values(v) for v in obj if not _is_runtime_value(v)]
    return obj


def _dicts(obj: object) -> Iterator[dict[str, Any]]:
    if isinstance(obj, dict):
        yield obj
        for value in obj.values():
            yield from _dicts(value)
    elif isinstance(obj, list):
        for value in obj:
            yield from _dicts(value)


def _yaml_blocks(path: Path) -> Iterator[tuple[int, str]]:
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".yaml":
        yield 1, text
        return
    for match in re.finditer(r"```ya?ml[^\n]*\n(.*?)```", text, re.DOTALL):
        yield text[: match.start(1)].count("\n") + 1, match.group(1)


def _doc_paths() -> list[Path]:
    # RFCs describe proposed, not yet implemented, config so are exempt
    rfcs = ROOT / "docs" / "developer" / "rfcs"
    docs = [p for p in sorted((ROOT / "docs").rglob("*.md")) if not p.is_relative_to(rfcs)]
    return [ROOT / "README.md", *docs, *sorted((ROOT / "examples").rglob("*.yaml"))]


def _blocks() -> list[Any]:
    """Every YAML block that mentions the action, whether or not it turns out to parse"""
    found = []
    for path in _doc_paths():
        for line, block in _yaml_blocks(path):
            if ACTION in block:
                found.append(pytest.param(block, id=f"{path.relative_to(ROOT)}:{line}"))
    return found


def _transport_examples() -> list[Any]:
    """Every transport configured under a `transports:` key in a YAML block"""
    found: list[ParameterSet | Any] = []
    for path in _doc_paths():
        for line, block in _yaml_blocks(path):
            if "transports:" not in block:
                continue
            try:
                doc = yaml.load(block, _DocLoader)  # ruff: ignore[unsafe-yaml-load] - _DocLoader is a SafeLoader
            except yaml.YAMLError:
                continue
            for mapping in _dicts(doc):
                transports = mapping.get("transports")
                if isinstance(transports, dict):
                    found.extend(
                        pytest.param(config, id=f"{path.relative_to(ROOT)}:{line}#{name}")
                        for name, config in transports.items()
                        if isinstance(config, dict)
                    )
    return found


def _examples() -> list[Any]:
    found = []
    for param in BLOCKS:
        try:
            doc = yaml.load(param.values[0], _DocLoader)  # ruff: ignore[unsafe-yaml-load] - _DocLoader is a SafeLoader
        except yaml.YAMLError:
            continue  # reported by test_docs_block_is_valid_yaml
        for index, call in enumerate(_dicts(doc)):
            if (call.get("action") or call.get("service")) == ACTION and isinstance(call.get("data"), dict):
                payload = dict(call["data"])
                if "target" in call:
                    payload.setdefault("target", call["target"])
                found.append(pytest.param(payload, id=f"{param.id}#{index}"))
    return found


BLOCKS = _blocks()
EXAMPLES = _examples()
TRANSPORT_EXAMPLES = _transport_examples()


@pytest.mark.parametrize("block", BLOCKS)
def test_docs_block_is_valid_yaml(block: str) -> None:
    """Skipping blocks that don't parse would hide exactly the copy-paste failures this guards against"""
    try:
        yaml.load(block, _DocLoader)  # ruff: ignore[unsafe-yaml-load] - _DocLoader is a SafeLoader
    except yaml.YAMLError as e:
        pytest.fail(f"docs example is not valid YAML: {e}")


def test_docs_examples_were_found() -> None:
    assert len(EXAMPLES) >= MIN_EXAMPLES


def _checkable(payload: dict[str, Any]) -> dict[str, Any]:
    """Payload minus values only resolved at call time"""
    return cast("dict[str, Any]", _prune_runtime_values(payload))


@pytest.mark.parametrize("payload", EXAMPLES)
def test_docs_example_is_valid_action_call(payload: dict[str, Any]) -> None:
    try:
        NOTIFY_ACTION_SCHEMA(_checkable(payload))
    except vol.Invalid as e:
        pytest.fail(f"docs example rejected by supernotify.notify schema: {e}")


@pytest.mark.parametrize("payload", EXAMPLES)
def test_docs_example_does_not_use_legacy_nested_data(payload: dict[str, Any]) -> None:
    # unpruned: only keys matter here, and a templated value must not hide the key it belongs to
    if lift_legacy_nested_data(payload) != payload:  # not an assert - diffing large payloads can crash xdist workers
        pytest.fail("Supernotify fields belong at top level, not inside `data:`")


def _allowed_keys(example_id: str) -> set[str]:
    """Keys a doc lets through for all its examples, with `<!-- docs-check: allow-keys key1 key2 -->`"""
    text = (ROOT / example_id.split(":", maxsplit=1)[0]).read_text()
    return {
        key
        for match in re.finditer(r"docs-check: allow-keys ([\w ,]+)", text)
        for key in re.split(r"[ ,]+", match.group(1))
        if key
    }


@pytest.mark.parametrize(
    ("payload", "allowed"), [pytest.param(p.values[0], _allowed_keys(p.id), id=p.id) for p in EXAMPLES]
)
def test_docs_example_has_no_unknown_keys(payload: dict[str, Any], allowed: set[str]) -> None:
    """The action lets unknown keys through, so a misspelt one in an example is silently ignored by anyone copying it"""
    unknown = sorted(set(payload) - NOTIFY_FIELDS - allowed)
    if unknown:
        pytest.fail(
            f"docs example has keys supernotify.notify doesn't know: {unknown}. Fix, or allow with docs-check: allow-keys"
        )


def test_docs_transport_examples_were_found() -> None:
    assert len(TRANSPORT_EXAMPLES) >= MIN_EXAMPLES


@pytest.mark.parametrize("config", TRANSPORT_EXAMPLES)
def test_docs_transport_example_is_valid(config: dict[str, Any]) -> None:
    """A transport config copied from the docs that the schema refuses stops the whole integration loading"""
    try:
        TRANSPORT_SCHEMA(_checkable(config))
    except vol.Invalid as e:
        pytest.fail(f"docs example rejected by transport schema: {e}")
