import asyncio
from unittest.mock import AsyncMock, patch

import oracle_scope
import pytest


def test_get_scope_defaults_when_absent():
    with patch("oracle_scope.get_item", new=AsyncMock(return_value=None)):
        s = asyncio.run(oracle_scope.get_scope())

    assert s["version"] == 0
    assert s["scope_text"] == oracle_scope.DEFAULT_SCOPE_TEXT
    assert s["in_scope"] == oracle_scope.DEFAULT_IN_SCOPE
    assert s["history"] == []


def test_get_scope_reads_stored():
    item = {
        "app": "oracle-scope",
        "id": "current",
        "scope_text": "Custom scope",
        "in_scope": ["a", "b"],
        "out_of_scope": ["c"],
        "version": 3,
        "updated_by": "vimal",
        "updated_at": "2025-01-01",
        "history": [],
    }

    with patch("oracle_scope.get_item", new=AsyncMock(return_value=item)):
        s = asyncio.run(oracle_scope.get_scope())

    assert s["scope_text"] == "Custom scope"
    assert s["version"] == 3
    assert s["in_scope"] == ["a", "b"]


def test_get_scope_filters_non_string_lists():
    with patch(
        "oracle_scope.get_item",
        new=AsyncMock(
            return_value={
                "scope_text": "X",
                "in_scope": ["ok", 123, None],
                "version": 1,
            }
        ),
    ):
        s = asyncio.run(oracle_scope.get_scope())

    assert s["in_scope"] == ["ok"]


def test_get_scope_text_returns_scope_text():
    with patch(
        "oracle_scope.get_item",
        new=AsyncMock(return_value={"scope_text": "Hi scope", "version": 1}),
    ):
        assert asyncio.run(oracle_scope.get_scope_text()) == "Hi scope"


def test_set_scope_requires_text():
    with pytest.raises(ValueError):
        asyncio.run(oracle_scope.set_scope(""))

    with pytest.raises(ValueError):
        asyncio.run(oracle_scope.set_scope("   "))


def test_set_scope_bumps_version_and_history():
    current = {
        "scope_text": "old",
        "version": 2,
        "in_scope": ["a"],
        "out_of_scope": ["b"],
        "updated_by": "vimal",
        "updated_at": "t0",
        "history": [],
    }
    put_item = AsyncMock(
        side_effect=lambda *a, **k: {**k, "app": "oracle-scope", "id": "current"}
    )

    with patch("oracle_scope.get_item", new=AsyncMock(return_value=current)), patch(
        "oracle_scope.put_item", new=put_item
    ):
        r = asyncio.run(oracle_scope.set_scope("new scope", updated_by="admin"))

    assert r["version"] == 3
    assert r["scope_text"] == "new scope"
    put_item.assert_awaited_once()
    assert put_item.call_args.kwargs["version"] == 3
    assert put_item.call_args.kwargs["scope_text"] == "new scope"
    assert any(
        entry["scope_text"] == "old" and entry["version"] == 2
        for entry in put_item.call_args.kwargs["history"]
    )


def test_set_scope_skips_validation_when_validate_false():
    current = {
        "scope_text": "old",
        "version": 0,
        "in_scope": ["a"],
        "out_of_scope": ["b"],
        "updated_by": "admin",
        "updated_at": "t0",
        "history": [],
    }
    validate_scope_change = AsyncMock(
        return_value={"conflicts": [], "warnings": [], "archived_story_ids": []}
    )
    put_item = AsyncMock(
        side_effect=lambda *a, **k: {**k, "app": "oracle-scope", "id": "current"}
    )

    with patch("oracle_scope.get_item", new=AsyncMock(return_value=current)), patch(
        "oracle_scope.put_item", new=put_item
    ), patch(
        "oracle_scope.validate_scope_change", new=validate_scope_change
    ), patch(
        "oracle_scope.scope_audit.record_scope_change", new=AsyncMock()
    ):
        asyncio.run(oracle_scope.set_scope("new scope", validate=False))
        validate_scope_change.assert_not_awaited()

        asyncio.run(oracle_scope.set_scope("newer scope"))
        validate_scope_change.assert_awaited_once()

    put_item.assert_awaited()


def test_set_scope_preserves_lists_when_none():
    current = {
        "scope_text": "old",
        "version": 1,
        "in_scope": ["a"],
        "out_of_scope": ["b"],
    }
    put_item = AsyncMock(
        side_effect=lambda *a, **k: {**k, "app": "oracle-scope", "id": "current"}
    )

    with patch("oracle_scope.get_item", new=AsyncMock(return_value=current)), patch(
        "oracle_scope.put_item", new=put_item
    ):
        asyncio.run(oracle_scope.set_scope("x"))

    assert put_item.call_args.kwargs["in_scope"] == ["a"]
    assert put_item.call_args.kwargs["out_of_scope"] == ["b"]


def test_set_scope_caps_history_to_20():
    current = {
        "scope_text": "old",
        "version": 1,
        "history": [{"i": i} for i in range(25)],
    }
    put_item = AsyncMock(
        side_effect=lambda *a, **k: {**k, "app": "oracle-scope", "id": "current"}
    )

    with patch("oracle_scope.get_item", new=AsyncMock(return_value=current)), patch(
        "oracle_scope.put_item", new=put_item
    ):
        asyncio.run(oracle_scope.set_scope("x"))

    hist = put_item.call_args.kwargs["history"]
    assert len(hist) == 20


def test_coerce_version_from_string():
    """Clio returns numeric fields as strings; version must still parse."""
    from unittest.mock import AsyncMock, patch

    with patch.object(
        oracle_scope,
        "get_item",
        new=AsyncMock(
            return_value={
                "app": "oracle-scope",
                "id": "current",
                "scope_text": "X",
                "in_scope": ["a"],
                "out_of_scope": ["b"],
                "version": "7",
                "updated_by": "vimal",
                "history": [],
            }
        ),
    ):
        s = asyncio.run(oracle_scope.get_scope())
    assert s["version"] == 7
