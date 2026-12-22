import asyncio
from unittest.mock import AsyncMock, patch

import oracle_scope
import pytest
import scope_audit
import scope_timeline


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


def test_record_duplicate_flag_resolution_persists():
    put_item = AsyncMock()
    with patch.object(scope_audit, "put_item", new=put_item):
        doc = asyncio.run(
            scope_audit.record_duplicate_flag_resolution(
                actor="vimal",
                request_id="scr-new",
                candidate_request_id="scr-old",
                decision="merged",
                reason="duplicate proposal",
                merged_into="scr-old",
            )
        )

    assert doc["id"].startswith("dup-")
    assert doc["event_type"] == "duplicate_flag_resolution"
    assert doc["action"] == doc["decision"] == "merged"
    assert doc["actor"] == "vimal"
    assert doc["reason"] == "duplicate proposal"
    assert doc["request_id"] == "scr-new"
    assert doc["candidate_request_id"] == doc["merged_into"] == "scr-old"
    assert doc["changed_at"]
    assert doc["from_version"] == doc["to_version"] == 0
    assert doc["scope_text_changed"] is False
    assert doc["in_scope"] == doc["out_of_scope"] == {"added": [], "removed": []}
    put_item.assert_awaited_once_with("scope-audit-log", doc["id"], **doc)


def test_list_audit_events_includes_duplicate_decisions_newest_first():
    change = {"id": "audit-1", "event_type": "scope_change", "changed_at": "2026-01-01"}
    resolution = {
        "id": "dup-1",
        "event_type": "duplicate_flag_resolution",
        "changed_at": "2026-01-02",
        "request_id": "scr-new",
        "candidate_request_id": "scr-old",
        "decision": "dismissed",
        "merged_into": None,
    }
    items = [{"app": "scope-audit-log", **doc} for doc in (change, resolution)]
    with patch.object(scope_audit, "query_items", new=AsyncMock(return_value=items)):
        events = asyncio.run(scope_audit.list_audit_events())

    assert events == [resolution, change]


def test_record_and_list_focus_change():
    put_item = AsyncMock()
    with patch.object(scope_audit, "put_item", new=put_item):
        doc = asyncio.run(
            scope_audit.record_focus_change(
                actor="owner",
                action="focus_activate",
                profile="admin",
                version=7,
                focuses=["delivery", "quality"],
                active="delivery",
                reason="Prioritize delivery",
                source_profile_id="default",
            )
        )

    assert doc["id"].startswith("focus-")
    assert doc["changed_at"]
    assert doc == {
        "id": doc["id"],
        "changed_at": doc["changed_at"],
        "actor": "owner",
        "action": "focus_activate",
        "profile": "admin",
        "source_profile_id": "default",
        "version": 7,
        "focuses": ["delivery", "quality"],
        "active": "delivery",
        "reason": "Prioritize delivery",
    }
    put_item.assert_awaited_once_with(scope_audit.PROFILE_AUDIT_APP, doc["id"], **doc)
    stored = {"app": put_item.await_args.args[0], **put_item.await_args.kwargs}
    query = AsyncMock(return_value=[stored])
    with patch.object(scope_audit, "query_items", new=query):
        assert asyncio.run(scope_audit.list_profile_audit_events()) == [doc]
    query.assert_awaited_once_with(scope_audit.PROFILE_AUDIT_APP)


@pytest.mark.parametrize(
    "action,kind,summary",
    [
        ("focus_migrate", "creation", "Focus areas migrated to profile-keyed store"),
        ("focus_derive", "edit", "Focus areas derived from business intent"),
        ("focus_add", "edit", "Focus area added"),
        ("focus_edit", "edit", "Focus areas edited"),
        ("focus_update", "edit", "Focus areas edited"),
        ("focus_activate", "activation", "Focus area activated"),
        ("focus_set", "activation", "Focus area activated"),
        ("focus_clear", "edit", "Active focus cleared"),
        ("focus_delete", "edit", "Focus area deleted"),
    ],
)
def test_profile_timeline_renders_focus_changes(action, kind, summary):
    event = {
        "id": "focus-test",
        "profile": "work",
        "actor": "owner",
        "action": action,
        "changed_at": "2026-01-02",
        "reason": "Delivery planning",
    }
    with patch.multiple(
        scope_timeline,
        list_profile_audit_events=AsyncMock(return_value=[event]),
        list_audit_events=AsyncMock(return_value=[]),
        list_approval_audit_events=AsyncMock(return_value=[]),
    ), patch.object(
        scope_timeline.scope_profiles,
        "get_active_profile",
        new=AsyncMock(return_value="admin"),
    ), patch.object(
        scope_timeline.scope_change_request,
        "list_change_requests",
        new=AsyncMock(return_value=[]),
    ):
        (item,) = asyncio.run(scope_timeline.build_profile_timeline("work"))["items"]

    assert (item["kind"], item["summary"], item["reason"]) == (
        kind,
        summary,
        event["reason"],
    )
    assert item["id"] == event["id"]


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
