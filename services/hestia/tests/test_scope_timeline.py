import asyncio
from unittest.mock import AsyncMock, patch

from athena_client import UpstreamError
from scope_timeline import build_profile_timeline


def _build(
    profile_events=None,
    scope_events=None,
    approvals=None,
    requests=None,
    active="admin",
):
    return (
        patch.multiple(
            "scope_timeline",
            list_profile_audit_events=AsyncMock(return_value=profile_events or []),
            list_audit_events=AsyncMock(return_value=scope_events or []),
            list_approval_audit_events=AsyncMock(return_value=approvals or []),
        ),
        patch(
            "scope_timeline.scope_profiles.get_active_profile",
            new=AsyncMock(return_value=active),
        ),
        patch(
            "scope_timeline.scope_change_request.list_change_requests",
            new=AsyncMock(return_value=requests or []),
        ),
    )


def test_profile_audit_events_mapped_with_actor_timestamp_kind():
    events = [
        {
            "id": "edit-1",
            "profile": "admin",
            "action": "edit",
            "actor": "owner",
            "changed_at": "2026-01-02",
            "audit_ref": "a1",
        },
        {
            "id": "clone-1",
            "profile": "admin",
            "action": "clone",
            "actor": "owner",
            "changed_at": "2026-01-03",
            "source_profile_id": "old",
        },
        {
            "id": "other",
            "profile": "other",
            "action": "edit",
            "changed_at": "2026-01-04",
        },
    ]
    with _build(events)[0], _build(events)[1], _build(events)[2]:
        result = asyncio.run(build_profile_timeline("admin"))
    assert [item["id"] for item in result["items"]] == ["clone-1", "edit-1"]
    assert result["items"][0]["kind"] == "creation"
    assert result["items"][0]["actor"] == "owner"
    assert result["items"][0]["summary"] == "Cloned from old"
    assert result["items"][0]["audit_ref"] is None


def test_activation_events_derived_from_scope_audit():
    event = {
        "id": "s1",
        "actor": "activate:vimalmenon",
        "action": "update",
        "from_version": 2,
        "to_version": 3,
        "changed_at": "2026-01-02",
    }
    with patch(
        "scope_timeline.list_profile_audit_events", new=AsyncMock(return_value=[])
    ), patch(
        "scope_timeline.list_audit_events", new=AsyncMock(return_value=[event])
    ), patch(
        "scope_timeline.list_approval_audit_events", new=AsyncMock(return_value=[])
    ), patch(
        "scope_timeline.scope_profiles.get_active_profile",
        new=AsyncMock(return_value="admin"),
    ), patch(
        "scope_timeline.scope_change_request.list_change_requests",
        new=AsyncMock(return_value=[]),
    ):
        item = asyncio.run(build_profile_timeline("vimalmenon"))["items"][0]
        assert item["action"] == "activate"
        assert item["kind"] == "activation"
        assert item["actor"] == "activate:vimalmenon"
        assert item["audit_ref"] == "s1"
        assert asyncio.run(build_profile_timeline("admin"))["items"] == []


def test_rollback_and_approvals_attached_to_active_profile():
    with patch(
        "scope_timeline.list_profile_audit_events", new=AsyncMock(return_value=[])
    ), patch(
        "scope_timeline.list_audit_events",
        new=AsyncMock(
            return_value=[
                {
                    "id": "r1",
                    "action": "rollback",
                    "actor": "owner",
                    "from_version": 3,
                    "to_version": 4,
                    "changed_at": "2026-01-01",
                }
            ]
        ),
    ), patch(
        "scope_timeline.list_approval_audit_events",
        new=AsyncMock(
            return_value=[
                {
                    "id": "sim-1",
                    "decision": "approved",
                    "approver": "owner",
                    "approved_at": "2026-01-02",
                    "applied_version": 5,
                    "audit_ref": "scope-sim:sim-1",
                }
            ]
        ),
    ), patch(
        "scope_timeline.scope_profiles.get_active_profile",
        new=AsyncMock(return_value="admin"),
    ), patch(
        "scope_timeline.scope_change_request.list_change_requests",
        new=AsyncMock(
            return_value=[
                {
                    "id": "scr-1",
                    "status": "approved",
                    "reviewer": "owner",
                    "reviewed_at": "2026-01-03",
                    "base_version": 4,
                    "applied_version": 5,
                }
            ]
        ),
    ):
        items = asyncio.run(build_profile_timeline("admin"))["items"]
        assert {item["kind"] for item in items} == {"rollback", "approval"}
        assert asyncio.run(build_profile_timeline("vimalmenon"))["items"] == []


def test_timeline_shape_sorting_and_limit():
    events = [
        {
            "id": str(i),
            "profile": "admin",
            "action": "edit",
            "changed_at": f"2026-01-0{i}",
        }
        for i in [1, 3, 2]
    ]
    with patch(
        "scope_timeline.list_profile_audit_events", new=AsyncMock(return_value=events)
    ), patch("scope_timeline.list_audit_events", new=AsyncMock(return_value=[])), patch(
        "scope_timeline.list_approval_audit_events", new=AsyncMock(return_value=[])
    ), patch(
        "scope_timeline.scope_profiles.get_active_profile",
        new=AsyncMock(return_value="admin"),
    ), patch(
        "scope_timeline.scope_change_request.list_change_requests",
        new=AsyncMock(return_value=[]),
    ):
        result = asyncio.run(build_profile_timeline("admin", limit=2))
    assert [item["id"] for item in result["items"]] == ["3", "2"]
    assert result["audit_url"] == "/api/v1/oracle/scope/audit"


def test_approval_and_change_request_fetch_failures_are_fail_soft():
    with patch(
        "scope_timeline.list_profile_audit_events",
        new=AsyncMock(
            return_value=[{"id": "p1", "profile": "admin", "changed_at": "2026-01-01"}]
        ),
    ), patch("scope_timeline.list_audit_events", new=AsyncMock(return_value=[])), patch(
        "scope_timeline.list_approval_audit_events",
        new=AsyncMock(side_effect=UpstreamError("down")),
    ), patch(
        "scope_timeline.scope_profiles.get_active_profile",
        new=AsyncMock(return_value="admin"),
    ), patch(
        "scope_timeline.scope_change_request.list_change_requests",
        new=AsyncMock(side_effect=Exception("down")),
    ):
        assert asyncio.run(build_profile_timeline("admin"))["items"][0]["id"] == "p1"


def test_timeline_route(client, admin_headers):
    event = {"id": "p1", "profile": "admin", "action": "edit"}
    with patch(
        "src.main.get_profile", new=AsyncMock(return_value={"name": "admin"})
    ), patch(
        "src.main.build_profile_timeline",
        new=AsyncMock(
            return_value={
                "profile": "admin",
                "items": [event],
                "audit_url": "/api/v1/oracle/scope/audit",
            }
        ),
    ):
        response = client.get(
            "/api/v1/oracle/scope/profiles/admin/timeline", headers=admin_headers
        )
    assert response.status_code == 200
    assert response.json()["items"][0]["id"] == "p1"


def test_timeline_route_missing_profile_and_upstream_error(client, admin_headers):
    with patch("src.main.get_profile", new=AsyncMock(return_value=None)):
        assert (
            client.get(
                "/api/v1/oracle/scope/profiles/admin/timeline", headers=admin_headers
            ).status_code
            == 404
        )
    with patch(
        "src.main.get_profile", new=AsyncMock(return_value={"name": "admin"})
    ), patch(
        "src.main.build_profile_timeline",
        new=AsyncMock(side_effect=UpstreamError("down")),
    ):
        assert (
            client.get(
                "/api/v1/oracle/scope/profiles/admin/timeline", headers=admin_headers
            ).status_code
            == 502
        )


def test_scope_audit_helpers_normalize_sort_and_limit():
    import scope_audit

    async def query(app):
        if app == scope_audit.PROFILE_AUDIT_APP:
            return [
                {"app": app, "id": "p1", "changed_at": "2026-01-01"},
                {"app": app, "id": "p2", "changed_at": "2026-01-02"},
            ]
        return [
            {"app": app, "id": "a1", "rejected_at": "2026-01-01"},
            {"app": app, "id": "a2", "approved_at": "2026-01-03"},
        ]

    with patch("scope_audit.query_items", new=AsyncMock(side_effect=query)):
        profiles = asyncio.run(scope_audit.list_profile_audit_events(limit=1))
        approvals = asyncio.run(scope_audit.list_approval_audit_events(limit=1))
    assert profiles[0]["id"] == "p2" and "app" not in profiles[0]
    assert approvals[0]["id"] == "a2"
