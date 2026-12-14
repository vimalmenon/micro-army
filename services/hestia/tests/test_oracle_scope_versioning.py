import asyncio
from unittest.mock import AsyncMock, patch

import oracle_scope
import pytest


def _doc(
    version,
    text,
    in_scope=None,
    out_of_scope=None,
    history=None,
    updated_by="admin",
    updated_at="2025-01-01",
):
    return {
        "app": "oracle-scope",
        "id": "current",
        "version": version,
        "scope_text": text,
        "in_scope": in_scope or [],
        "out_of_scope": out_of_scope or [],
        "updated_by": updated_by,
        "updated_at": updated_at,
        "history": history or [],
    }


def test_list_versions_default_only():
    with patch("oracle_scope.get_item", new=AsyncMock(return_value=None)):
        versions = asyncio.run(oracle_scope.list_versions())

    assert len(versions) == 1
    assert versions[0]["version"] == 0
    assert versions[0]["is_current"] is True


def test_list_versions_includes_history_and_current_ascending():
    stored = _doc(
        2,
        "current",
        history=[
            {"version": 1, "scope_text": "one"},
            {"version": 0, "scope_text": "zero"},
        ],
    )
    with patch("oracle_scope.get_item", new=AsyncMock(return_value=stored)):
        versions = asyncio.run(oracle_scope.list_versions())

    assert [version["version"] for version in versions] == [0, 1, 2]
    assert [version["is_current"] for version in versions] == [False, False, True]


def test_list_versions_dedupes_version_collision():
    stored = _doc(
        1,
        "current",
        history=[{"version": 1, "scope_text": "stale"}],
    )
    with patch("oracle_scope.get_item", new=AsyncMock(return_value=stored)):
        versions = asyncio.run(oracle_scope.list_versions())

    matches = [version for version in versions if version["version"] == 1]
    assert len(matches) == 1
    assert matches[0]["is_current"] is True


def test_get_version_found():
    stored = _doc(
        2,
        "current",
        history=[
            {"version": 0, "scope_text": "zero"},
            {"version": 1, "scope_text": "one"},
        ],
    )
    with patch("oracle_scope.get_item", new=AsyncMock(return_value=stored)):
        version = asyncio.run(oracle_scope.get_version(1))

    assert version["version"] == 1
    assert version["scope_text"] == "one"


def test_get_version_missing():
    with patch(
        "oracle_scope.get_item",
        new=AsyncMock(return_value=_doc(1, "current")),
    ):
        assert asyncio.run(oracle_scope.get_version(99)) is None


def test_diff_versions_scope_text_changed():
    stored = _doc(
        1,
        "new scope",
        history=[{"version": 0, "scope_text": "old scope"}],
    )
    with patch("oracle_scope.get_item", new=AsyncMock(return_value=stored)):
        diff = asyncio.run(oracle_scope.diff_versions(0, 1))

    assert diff is not None
    assert diff["scope_text"]["changed"] is True
    assert "-old scope" in diff["scope_text"]["unified"]
    assert "+new scope" in diff["scope_text"]["unified"]
    assert diff["from"] == 0
    assert diff["to"] == 1


def test_diff_versions_unchanged():
    stored = _doc(
        1,
        "same scope",
        history=[{"version": 0, "scope_text": "same scope"}],
    )
    with patch("oracle_scope.get_item", new=AsyncMock(return_value=stored)):
        diff = asyncio.run(oracle_scope.diff_versions(0, 1))

    assert diff["scope_text"]["changed"] is False
    assert diff["scope_text"]["unified"] == ""


def test_diff_versions_list_add_remove():
    stored = _doc(
        1,
        "scope",
        in_scope=["b", "c"],
        history=[{"version": 0, "scope_text": "scope", "in_scope": ["a", "b"]}],
    )
    with patch("oracle_scope.get_item", new=AsyncMock(return_value=stored)):
        diff = asyncio.run(oracle_scope.diff_versions(0, 1))

    assert diff["in_scope"]["added"] == ["c"]
    assert diff["in_scope"]["removed"] == ["a"]


def test_diff_versions_missing_returns_none():
    with patch(
        "oracle_scope.get_item",
        new=AsyncMock(return_value=_doc(1, "current")),
    ):
        assert asyncio.run(oracle_scope.diff_versions(0, 99)) is None


def test_rollback_creates_new_version():
    stored = _doc(
        2,
        "current scope",
        in_scope=["current"],
        history=[{"version": 1, "scope_text": "target scope", "in_scope": ["x"]}],
    )
    put_item = AsyncMock(side_effect=lambda app, id, **kw: {**kw, "app": app, "id": id})

    with patch("oracle_scope.get_item", new=AsyncMock(return_value=stored)), patch(
        "oracle_scope.put_item", new=put_item
    ):
        result = asyncio.run(oracle_scope.rollback_scope(1))

    put_item.assert_awaited_once()
    kwargs = put_item.call_args.kwargs
    assert kwargs["scope_text"] == "target scope"
    assert kwargs["version"] == 3
    assert any(entry["version"] == 2 for entry in kwargs["history"])
    assert result["scope_text"] == "target scope"


def test_rollback_missing_version_raises():
    with patch(
        "oracle_scope.get_item",
        new=AsyncMock(return_value=_doc(1, "current")),
    ), pytest.raises(ValueError):
        asyncio.run(oracle_scope.rollback_scope(5))


def test_set_scope_snapshots_lists_into_history():
    put_item = AsyncMock(side_effect=lambda app, id, **kw: {**kw, "app": app, "id": id})

    with patch("oracle_scope.get_item", new=AsyncMock(return_value=None)), patch(
        "oracle_scope.put_item", new=put_item
    ), patch(
        "oracle_scope.validate_scope_change",
        new=AsyncMock(
            return_value={"conflicts": [], "warnings": [], "archived_story_ids": []}
        ),
    ):
        asyncio.run(
            oracle_scope.set_scope(
                "Brand new scope",
                in_scope=["p", "q"],
                out_of_scope=["r"],
            )
        )

    kwargs = put_item.call_args.kwargs
    assert kwargs["version"] == 1
    snapshot = kwargs["history"][0]
    assert snapshot["version"] == 0
    assert sorted(snapshot["in_scope"]) == sorted(oracle_scope.DEFAULT_IN_SCOPE)
    assert sorted(snapshot["out_of_scope"]) == sorted(oracle_scope.DEFAULT_OUT_OF_SCOPE)
