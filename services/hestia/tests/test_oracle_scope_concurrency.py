import asyncio
from unittest.mock import AsyncMock, patch

import oracle_scope
import pytest


def _doc(version, text="scope", in_scope=None, out_of_scope=None, history=None):
    return {
        "app": "oracle-scope",
        "id": "current",
        "version": version,
        "scope_text": text,
        "in_scope": in_scope or [],
        "out_of_scope": out_of_scope or [],
        "updated_by": "admin",
        "updated_at": "2025-01-01",
        "history": history or [],
    }


def test_set_scope_expected_version_match_succeeds():
    stored = _doc(2)
    put_item = AsyncMock(side_effect=lambda app, id, **kw: {**kw, "app": app, "id": id})

    with patch("oracle_scope.get_item", new=AsyncMock(return_value=stored)), patch(
        "oracle_scope.put_item", new=put_item
    ):
        result = asyncio.run(oracle_scope.set_scope("new", expected_version=2))

    assert result["version"] == 3
    assert put_item.call_args.kwargs["version"] == 3


def test_set_scope_expected_version_conflict_raises():
    stored = _doc(2)
    put_item = AsyncMock(side_effect=lambda app, id, **kw: {**kw, "app": app, "id": id})

    with patch("oracle_scope.get_item", new=AsyncMock(return_value=stored)), patch(
        "oracle_scope.put_item", new=put_item
    ), pytest.raises(oracle_scope.ScopeVersionConflict) as ei:
        asyncio.run(oracle_scope.set_scope("new", expected_version=1))

    assert ei.value.expected == 1
    assert ei.value.actual == 2
    put_item.assert_not_awaited()


def test_set_scope_no_expected_version_is_unconditional():
    stored = _doc(5)
    put_item = AsyncMock(side_effect=lambda app, id, **kw: {**kw, "app": app, "id": id})

    with patch("oracle_scope.get_item", new=AsyncMock(return_value=stored)), patch(
        "oracle_scope.put_item", new=put_item
    ):
        result = asyncio.run(oracle_scope.set_scope("new"))

    assert result["version"] == 6
    assert put_item.call_args.kwargs["version"] == 6


def test_set_scope_still_validates_empty_text():
    with pytest.raises(ValueError) as exc_info:
        asyncio.run(oracle_scope.set_scope(""))

    assert not isinstance(exc_info.value, oracle_scope.ScopeVersionConflict)


def test_patch_scope_merges_partial_fields():
    stored = _doc(
        1,
        text="old scope",
        in_scope=["a"],
        out_of_scope=["z"],
    )
    put_item = AsyncMock(side_effect=lambda app, id, **kw: {**kw, "app": app, "id": id})

    with patch("oracle_scope.get_item", new=AsyncMock(return_value=stored)), patch(
        "oracle_scope.put_item", new=put_item
    ):
        result = asyncio.run(oracle_scope.patch_scope(in_scope=["a", "b"]))

    assert result["scope_text"] == "old scope"
    assert result["in_scope"] == ["a", "b"]
    assert result["out_of_scope"] == ["z"]
    assert result["version"] == 2


def test_patch_scope_only_text():
    stored = _doc(
        1,
        text="old",
        in_scope=["a"],
        out_of_scope=["z"],
    )
    put_item = AsyncMock(side_effect=lambda app, id, **kw: {**kw, "app": app, "id": id})

    with patch("oracle_scope.get_item", new=AsyncMock(return_value=stored)), patch(
        "oracle_scope.put_item", new=put_item
    ):
        result = asyncio.run(oracle_scope.patch_scope(scope_text="only text changed"))

    assert result["scope_text"] == "only text changed"
    assert result["in_scope"] == ["a"]
    assert result["out_of_scope"] == ["z"]
    assert result["version"] == 2


def test_patch_scope_no_fields_raises():
    put_item = AsyncMock()

    with patch("oracle_scope.put_item", new=put_item), pytest.raises(
        ValueError, match="no fields"
    ):
        asyncio.run(oracle_scope.patch_scope())

    put_item.assert_not_awaited()


def test_patch_scope_expected_version_conflict():
    stored = _doc(1)
    put_item = AsyncMock(side_effect=lambda app, id, **kw: {**kw, "app": app, "id": id})

    with patch("oracle_scope.get_item", new=AsyncMock(return_value=stored)), patch(
        "oracle_scope.put_item", new=put_item
    ), pytest.raises(oracle_scope.ScopeVersionConflict):
        asyncio.run(oracle_scope.patch_scope(in_scope=["x"], expected_version=0))
