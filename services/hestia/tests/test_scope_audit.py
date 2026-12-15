import asyncio
from unittest.mock import AsyncMock, patch

import oracle_scope
import scope_audit


def test_record_scope_change_computes_diff_and_persists():
    put_item = AsyncMock()
    with patch.object(scope_audit, "put_item", new=put_item):
        doc = asyncio.run(
            scope_audit.record_scope_change(
                actor="vimal",
                reason="reorg",
                from_version=1,
                to_version=2,
                old_scope_text="old",
                new_scope_text="new",
                old_in_scope=["a", "b"],
                new_in_scope=["a", "c"],
                old_out_of_scope=["z"],
                new_out_of_scope=["z"],
            )
        )

    assert doc["actor"] == "vimal"
    assert doc["reason"] == "reorg"
    assert doc["scope_text_changed"] is True
    assert doc["in_scope"] == {"added": ["c"], "removed": ["b"]}
    assert doc["out_of_scope"] == {"added": [], "removed": []}
    put_item.assert_awaited_once()
    assert put_item.call_args.args[0] == "scope-audit-log"
    assert put_item.call_args.args[1].startswith("audit-")


def test_record_parameter_change_persists():
    put_item = AsyncMock()
    with patch.object(scope_audit, "put_item", new=put_item):
        doc = asyncio.run(
            scope_audit.record_parameter_change(
                actor="admin",
                key="risk_appetite",
                old_value="balanced",
                new_value="aggressive",
                from_version=1,
                to_version=2,
            )
        )

    assert doc["actor"] == "admin"
    assert doc["key"] == "risk_appetite"
    assert doc["old_value"] == "balanced"
    assert doc["new_value"] == "aggressive"
    assert doc["from_version"] == 1
    assert doc["to_version"] == 2
    put_item.assert_awaited_once()
    assert put_item.call_args.args[0] == "parameter-audit"
    assert put_item.call_args.args[1].startswith("param-")


def test_list_audit_events_sorts_newest_first_and_caps():
    items = [
        {
            "app": "scope-audit-log",
            "id": "audit-1",
            "changed_at": "2025-01-01T00:00:00+00:00",
        },
        {
            "app": "scope-audit-log",
            "id": "audit-3",
            "changed_at": "2025-01-03T00:00:00+00:00",
        },
        {
            "app": "scope-audit-log",
            "id": "audit-2",
            "changed_at": "2025-01-02T00:00:00+00:00",
        },
    ]
    with patch.object(scope_audit, "query_items", new=AsyncMock(return_value=items)):
        events = asyncio.run(scope_audit.list_audit_events(limit=2))

    assert len(events) == 2
    assert events[0]["changed_at"] > events[1]["changed_at"]
    assert all("app" not in event for event in events)


def test_set_scope_records_audit_entry():
    current = {
        "scope_text": "old",
        "version": 1,
        "in_scope": ["a"],
        "out_of_scope": ["b"],
        "updated_by": "admin",
        "updated_at": "t0",
        "history": [],
    }
    put_item = AsyncMock(
        return_value={
            "scope_text": "new text",
            "version": 2,
            "in_scope": ["a"],
            "out_of_scope": ["b"],
        }
    )
    audit = AsyncMock()
    with patch.object(
        oracle_scope, "get_item", new=AsyncMock(return_value=current)
    ), patch.object(oracle_scope, "put_item", new=put_item), patch.object(
        oracle_scope.scope_audit, "record_scope_change", new=audit
    ):
        asyncio.run(
            oracle_scope.set_scope(
                "new text",
                in_scope=["a"],
                out_of_scope=["b"],
                updated_by="vimal",
                reason="why",
            )
        )

    audit.assert_awaited_once()
    assert audit.call_args.kwargs["actor"] == "vimal"
    assert audit.call_args.kwargs["reason"] == "why"
    assert audit.call_args.kwargs["from_version"] == 1
    assert audit.call_args.kwargs["to_version"] == 2


def test_set_scope_audit_failure_is_soft():
    current = {
        "scope_text": "old",
        "version": 1,
        "in_scope": ["a"],
        "out_of_scope": ["b"],
        "updated_by": "admin",
        "updated_at": "t0",
        "history": [],
    }
    put_item = AsyncMock(
        return_value={
            "scope_text": "new text",
            "version": 2,
            "in_scope": ["a"],
            "out_of_scope": ["b"],
        }
    )
    with patch.object(
        oracle_scope, "get_item", new=AsyncMock(return_value=current)
    ), patch.object(oracle_scope, "put_item", new=put_item), patch.object(
        oracle_scope.scope_audit,
        "record_scope_change",
        new=AsyncMock(side_effect=Exception("clio down")),
    ):
        result = asyncio.run(
            oracle_scope.set_scope(
                "new text",
                in_scope=["a"],
                out_of_scope=["b"],
            )
        )

    assert result["version"] == 2
