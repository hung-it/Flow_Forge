import hashlib
import json
from uuid import UUID

import pytest

from flowforge.runs.input import fingerprint, load_exact_json, resolve_pointer

WORKFLOW = UUID(int=1)


@pytest.mark.parametrize(
    ("pointer", "expected"),
    [
        ("", {"a/b": {"~": [None, "ok"]}, "": 2}),
        ("/a~1b/~0/0", None),
        ("/a~1b/~0/1", "ok"),
        ("/", 2),
    ],
)
def test_resolve_pointer(pointer, expected):
    assert resolve_pointer({"a/b": {"~": [None, "ok"]}, "": 2}, pointer) == expected


@pytest.mark.parametrize("pointer", ["/missing", "/a/-", "/a/01", "/a/+1", "/a/1", "/a/0/key"])
def test_missing_or_invalid_pointer(pointer):
    with pytest.raises(ValueError):
        resolve_pointer({"a": [None]}, pointer)


def test_fingerprint_preserves_intent():
    value = {"a": {"x": 1, "y": 2}, "b": [1, 2]}
    base = fingerprint(WORKFLOW, 1, value)
    assert base == fingerprint(WORKFLOW, 1, {"b": [1, 2], "a": {"y": 2, "x": 1}})
    assert base != fingerprint(WORKFLOW, 1, {**value, "b": [2, 1]})
    assert base != fingerprint(WORKFLOW, 1, {**value, "b": [1.0, 2]})
    assert base != fingerprint(WORKFLOW, 2, value)
    assert base != fingerprint(UUID(int=2), 1, value)


@pytest.mark.parametrize("original", ["1.23", "-0.0", "1e-07", "1.0", "9007199254740993"])
def test_exact_fingerprint_matches_existing_non_lossy_inputs(original):
    raw = '{"value":' + original + '}'
    legacy = {"workflow_id": str(WORKFLOW), "version": 1, "input": json.loads(raw)}
    expected = hashlib.sha256(
        json.dumps(legacy, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    value = load_exact_json(raw)
    assert isinstance(value, dict)
    assert fingerprint(WORKFLOW, 1, value) == expected
