"""Tests for scope-change event hooks and downstream propagation (COM-822)."""

import asyncio
from unittest.mock import AsyncMock, patch

import automation_context
import intent_router
import metrics_dashboard
import oracle_scope
import pytest
import scope_events
import scope_profiles
from athena_client import UpstreamError
from src import main


@pytest.fixture(autouse=True)
def _reset_scope_contexts():
    intent_router.clear_scope_context()
    metrics_dashboard.clear_scope_context()
    automation_context.clear_scope_context()
    scope_events.clear_custom_listeners()
    yield
    intent_router.clear_scope_context()
    metrics_dashboard.clear_scope_context()
    automation_context.clear_scope_context()
    scope_events.clear_custom_listeners()


def _scope_snapshot():
    return {
        "scope_text": "New scope text",
        "in_scope": ["platform", "reliability"],
        "out_of_scope": ["finance"],
    }


def test_emit_scope_change_persists_event_and_refreshes_all_downstream_contexts():
    put_item = scope_events.put_item

    event = asyncio.run(
        scope_events.emit_scope_change(
            profile=" CompleteAutomate ",
            scope_kind="profile",
            from_version=2,
            to_version=3,
            action="update",
            actor="alice",
            reason="reorg",
            changed_fields=["scope_text", "in_scope"],
            scope_snapshot=_scope_snapshot(),
        )
    )

    assert event["id"].startswith("scope-event-")
    assert event["event_type"] == "scope.changed"
    assert event["scope_kind"] == "profile"
    assert event["profile"] == "completeautomate"
    assert event["from_version"] == 2
    assert event["version"] == 3
    assert event["action"] == "update"
    assert event["actor"] == "alice"
    assert event["reason"] == "reorg"
    assert event["changed_fields"] == ["scope_text", "in_scope"]
    assert event["scope"] == _scope_snapshot()
    assert event["persisted"] is True
    assert event["targets"] == ["analytics", "automations", "intent_routing"]
    assert event["propagation"]["intent_routing"]["status"] == "refreshed"
    assert event["propagation"]["analytics"]["status"] == "refreshed"
    assert event["propagation"]["automations"]["status"] == "refreshed"

    put_item.assert_awaited_once()
    assert put_item.await_args.args[0] == "scope-change-events"
    assert put_item.await_args.args[1] == event["id"]
    assert put_item.await_args.kwargs["event_type"] == "scope.changed"
    assert put_item.await_args.kwargs["profile"] == "completeautomate"
    assert put_item.await_args.kwargs["version"] == 3
    assert put_item.await_args.kwargs["propagation"] == event["propagation"]

    for context in (
        intent_router.get_scope_context(),
        metrics_dashboard.get_scope_context(),
        automation_context.get_scope_context(),
    ):
        assert context is not None
        assert context["profile"] == "completeautomate"
        assert context["scope_version"] == 3
        assert context["scope_text"] == "New scope text"
        assert context["in_scope"] == ["platform", "reliability"]
        assert context["out_of_scope"] == ["finance"]
        assert context["event_id"] == event["id"]
        assert context["refreshed_at"]


def test_emit_scope_change_persistence_failure_is_fail_soft(monkeypatch):
    monkeypatch.setattr(
        scope_events,
        "put_item",
        AsyncMock(side_effect=UpstreamError("clio down")),
    )

    event = asyncio.run(
        scope_events.emit_scope_change(
            profile="admin",
            from_version=1,
            to_version=2,
            actor="alice",
            scope_snapshot=_scope_snapshot(),
        )
    )

    assert event["persisted"] is False
    assert event["propagation"]["intent_routing"]["status"] == "refreshed"
    assert intent_router.get_scope_context()["profile"] == "admin"


def test_custom_listener_receives_event_and_failures_are_isolated():
    received: list[dict] = []

    async def good_listener(event: dict):
        received.append(event)
        return {"status": "refreshed", "note": "custom"}

    scope_events.register_scope_change_listener("custom_good", good_listener)
    scope_events.register_scope_change_listener(
        "custom_bad", AsyncMock(side_effect=RuntimeError("boom"))
    )
    assert "custom_good" in scope_events.list_scope_change_listeners()

    event = asyncio.run(
        scope_events.emit_scope_change(
            profile="admin",
            from_version=0,
            to_version=1,
            scope_snapshot={"scope_text": "s"},
        )
    )

    assert received and received[0]["id"] == event["id"]
    assert event["propagation"]["custom_good"]["status"] == "refreshed"
    assert event["propagation"]["custom_good"]["note"] == "custom"
    assert event["propagation"]["custom_bad"]["status"] == "failed"
    assert event["propagation"]["custom_bad"]["error"] == "boom"
    assert event["propagation"]["analytics"]["status"] == "refreshed"

    scope_events.unregister_scope_change_listener("custom_good")
    scope_events.unregister_scope_change_listener("custom_bad")
    assert "custom_good" not in scope_events.list_scope_change_listeners()


def test_list_scope_change_events_filters_sorts_and_strips_keys():
    rows = [
        {
            "app": scope_events.SCOPE_EVENTS_APP,
            "id": "e1",
            "profile": "admin",
            "changed_at": "2026-01-01",
        },
        {
            "app": scope_events.SCOPE_EVENTS_APP,
            "id": "e2",
            "profile": "completeautomate",
            "changed_at": "2026-01-03",
        },
        {
            "app": scope_events.SCOPE_EVENTS_APP,
            "id": "e3",
            "profile": "admin",
            "changed_at": "2026-01-02",
        },
    ]
    with patch.object(
        scope_events, "query_items", new=AsyncMock(return_value=rows)
    ) as query:
        all_events = asyncio.run(scope_events.list_scope_change_events())
        filtered = asyncio.run(
            scope_events.list_scope_change_events(limit=1, profile="ADMIN")
        )

    query.assert_awaited_with(scope_events.SCOPE_EVENTS_APP)
    assert [item["id"] for item in all_events] == ["e2", "e3", "e1"]
    assert all("app" not in item for item in all_events)
    assert [(item["id"], item["profile"]) for item in filtered] == [("e3", "admin")]


def test_oracle_scope_set_scope_emits_event_with_changes_and_actor():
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
        side_effect=lambda app, id_, **kw: {**kw, "app": app, "id": id_}
    )
    emit = AsyncMock(return_value={"id": "scope-event-1"})
    with (
        patch("oracle_scope.get_item", new=AsyncMock(return_value=current)),
        patch("oracle_scope.put_item", new=put_item),
        patch(
            "oracle_scope.validate_scope_change",
            new=AsyncMock(
                return_value={"conflicts": [], "warnings": [], "archived_story_ids": []}
            ),
        ),
        patch("oracle_scope.scope_audit.record_scope_change", new=AsyncMock()),
        patch("oracle_scope.scope_events.emit_scope_change", new=emit),
    ):
        result = asyncio.run(
            oracle_scope.set_scope(
                "new scope",
                in_scope=["a", "c"],
                updated_by="alice",
                reason="reorg",
            )
        )

    assert result["version"] == 3
    emit.assert_awaited_once()
    kwargs = emit.await_args.kwargs
    assert kwargs["profile"] == ""
    assert kwargs["scope_kind"] == "scope"
    assert kwargs["from_version"] == 2
    assert kwargs["to_version"] == 3
    assert kwargs["action"] == "update"
    assert kwargs["actor"] == "alice"
    assert kwargs["reason"] == "reorg"
    assert kwargs["changed_fields"] == ["scope_text", "in_scope"]
    assert kwargs["scope_snapshot"] == {
        "scope_text": "new scope",
        "in_scope": ["a", "c"],
        "out_of_scope": ["b"],
    }


def test_oracle_scope_set_scope_succeeds_when_event_emission_fails():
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
        side_effect=lambda app, id_, **kw: {**kw, "app": app, "id": id_}
    )
    with (
        patch("oracle_scope.get_item", new=AsyncMock(return_value=current)),
        patch("oracle_scope.put_item", new=put_item),
        patch("oracle_scope.validate_scope_change", new=AsyncMock()),
        patch("oracle_scope.scope_audit.record_scope_change", new=AsyncMock()),
        patch(
            "oracle_scope.scope_events.emit_scope_change",
            new=AsyncMock(side_effect=RuntimeError("hook failed")),
        ),
    ):
        result = asyncio.run(oracle_scope.set_scope("new scope", validate=False))

    assert result["version"] == 3
    assert result["scope_text"] == "new scope"


def test_set_scope_real_emission_refreshes_downstream_contexts():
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
        side_effect=lambda app, id_, **kw: {**kw, "app": app, "id": id_}
    )
    with (
        patch("oracle_scope.get_item", new=AsyncMock(return_value=current)),
        patch("oracle_scope.put_item", new=put_item),
        patch(
            "oracle_scope.validate_scope_change",
            new=AsyncMock(
                return_value={"conflicts": [], "warnings": [], "archived_story_ids": []}
            ),
        ),
        patch("oracle_scope.scope_audit.record_scope_change", new=AsyncMock()),
    ):
        result = asyncio.run(
            oracle_scope.set_scope("new scope", in_scope=["a", "c"], updated_by="alice")
        )

    assert result["version"] == 3
    for context in (
        intent_router.get_scope_context(),
        metrics_dashboard.get_scope_context(),
        automation_context.get_scope_context(),
    ):
        assert context is not None
        assert context["scope_version"] == 3
        assert context["scope_text"] == "new scope"
        assert context["in_scope"] == ["a", "c"]


def test_update_profile_emits_profile_updated_event():
    stored = {
        "profiles": {
            "work": {
                "name": "work",
                "label": "Old",
                "scope_text": "Old scope",
                "in_scope": ["platform"],
                "out_of_scope": [],
                "created_at": "t0",
                "updated_at": "t0",
            }
        },
        "active_profile": "default",
        "version": 2,
    }
    get_item = AsyncMock(return_value=stored)
    put_item = AsyncMock(
        side_effect=lambda app, id_, **kw: {**kw, "app": app, "id": id_}
    )
    emit = AsyncMock(return_value={"id": "scope-event-2"})
    with (
        patch("scope_profiles.get_item", new=get_item),
        patch("scope_profiles.put_item", new=put_item),
        patch("scope_profiles.record_profile_change", new=AsyncMock()),
        patch("scope_profiles.scope_events.emit_scope_change", new=emit),
    ):
        profile = asyncio.run(
            scope_profiles.update_profile(
                "work",
                label="New",
                scope_text="New scope",
                actor="alice",
            )
        )

    assert profile["label"] == "New"
    emit.assert_awaited_once()
    kwargs = emit.await_args.kwargs
    assert kwargs["profile"] == "work"
    assert kwargs["scope_kind"] == "profile"
    assert kwargs["from_version"] == 2
    assert kwargs["to_version"] == 3
    assert kwargs["action"] == "profile_updated"
    assert kwargs["actor"] == "alice"
    assert kwargs["changed_fields"] == ["label", "scope_text"]
    assert kwargs["scope_snapshot"] == {
        "scope_text": "New scope",
        "in_scope": ["platform"],
        "out_of_scope": [],
    }


def test_update_profile_succeeds_when_event_emission_fails():
    stored = {
        "profiles": {
            "work": {
                "name": "work",
                "label": "Old",
                "scope_text": "Old scope",
                "in_scope": ["platform"],
                "out_of_scope": [],
                "created_at": "t0",
                "updated_at": "t0",
            }
        },
        "active_profile": "default",
        "version": 1,
    }
    put_item = AsyncMock(
        side_effect=lambda app, id_, **kw: {**kw, "app": app, "id": id_}
    )
    with (
        patch("scope_profiles.get_item", new=AsyncMock(return_value=stored)),
        patch("scope_profiles.put_item", new=put_item),
        patch("scope_profiles.record_profile_change", new=AsyncMock()),
        patch(
            "scope_profiles.scope_events.emit_scope_change",
            new=AsyncMock(side_effect=RuntimeError("hook failed")),
        ),
    ):
        profile = asyncio.run(
            scope_profiles.update_profile("work", label="New", actor="alice")
        )

    assert profile["label"] == "New"


def test_activate_profile_emits_profile_activated_event():
    profile = {
        "name": "admin",
        "label": "Admin",
        "scope_text": "Admin scope",
        "in_scope": ["platform"],
        "out_of_scope": ["finance"],
        "created_at": "t0",
        "updated_at": "t0",
    }
    stored = {
        "profiles": {"admin": profile, "default": {"name": "default"}},
        "active_profile": "default",
        "version": 1,
    }
    get_item = AsyncMock(return_value=stored)
    put_item = AsyncMock(
        side_effect=lambda app, id_, **kw: {**kw, "app": app, "id": id_}
    )
    set_scope = AsyncMock(return_value={"version": 8})
    emit = AsyncMock(return_value={"id": "scope-event-3"})
    with (
        patch("scope_profiles.get_item", new=get_item),
        patch("scope_profiles.put_item", new=put_item),
        patch("scope_profiles.set_scope", new=set_scope),
        patch("scope_profiles.scope_events.emit_scope_change", new=emit),
    ):
        result = asyncio.run(scope_profiles.activate_profile("admin", actor="elara"))

    set_scope.assert_awaited_once_with(
        "Admin scope",
        ["platform"],
        ["finance"],
        updated_by="activate:admin",
        validate=False,
    )
    assert result["active_profile"] == "admin"
    assert result["scope_version"] == 8
    emit.assert_awaited_once()
    kwargs = emit.await_args.kwargs
    assert kwargs["profile"] == "admin"
    assert kwargs["scope_kind"] == "profile"
    assert kwargs["to_version"] == 8
    assert kwargs["action"] == "profile_activated"
    assert kwargs["actor"] == "elara"
    assert kwargs["changed_fields"] == ["active_profile", "scope"]
    assert "activated profile admin" in kwargs["reason"]
    assert kwargs["scope_snapshot"] == {
        "scope_text": "Admin scope",
        "in_scope": ["platform"],
        "out_of_scope": ["finance"],
    }


def test_intent_router_refresh_scope_context_replaces_stale_context_and_prompts():
    event_v2 = {
        "id": "scope-event-a",
        "profile": "completeautomate",
        "version": 2,
        "action": "update",
        "scope": {"scope_text": "old scope", "in_scope": ["a"], "out_of_scope": []},
    }
    event_v3 = {
        "id": "scope-event-b",
        "profile": "vimalmenon",
        "version": 3,
        "action": "rollback",
        "scope": {"scope_text": "new scope", "in_scope": ["b"], "out_of_scope": ["c"]},
    }
    first = asyncio.run(intent_router.refresh_scope_context(event_v2))
    second = asyncio.run(intent_router.refresh_scope_context(event_v3))

    assert first["profile"] == "completeautomate"
    context = intent_router.get_scope_context()
    assert context["profile"] == "vimalmenon"
    assert context["scope_version"] == 3
    assert context["scope_text"] == "new scope"
    assert context["event_id"] == "scope-event-b"
    assert second["profile"] == "vimalmenon"

    generate = AsyncMock(return_value="general")
    with patch("intent_router.pythia_client.generate_text", new=generate):
        result = asyncio.run(intent_router.classify_intent("tell me something"))
    assert result == {"intent": "general", "method": "llm"}
    prompt = generate.await_args.args[0]
    assert "vimalmenon" in prompt
    assert "version 3" in prompt


def test_metrics_dashboard_and_automation_context_refresh_and_generation():
    event = {
        "id": "scope-event-c",
        "profile": "admin",
        "version": 4,
        "action": "update",
        "scope": {"scope_text": "s", "in_scope": ["x"], "out_of_scope": ["y"]},
    }
    analytics = asyncio.run(metrics_dashboard.refresh_scope_context(event))
    automation = asyncio.run(automation_context.refresh_scope_context(event))
    asyncio.run(metrics_dashboard.refresh_scope_context({**event, "version": 5}))
    asyncio.run(automation_context.refresh_scope_context({**event, "version": 5}))

    assert analytics["target"] == "analytics"
    assert analytics["status"] == "refreshed"
    assert metrics_dashboard.get_scope_generation() == 2
    assert metrics_dashboard.get_scope_context()["scope_version"] == 5
    assert automation["target"] == "automations"
    assert automation["status"] == "refreshed"
    assert automation_context.get_scope_generation() == 2
    assert automation_context.get_scope_context()["scope_version"] == 5
    assert automation_context.get_scope_context()["profile"] == "admin"


def test_scope_events_route_lists_events_for_admin(client, admin_headers):
    sample = {
        "id": "scope-event-1",
        "event_type": "scope.changed",
        "scope_kind": "profile",
        "profile": "admin",
        "from_version": 1,
        "version": 2,
        "action": "update",
        "actor": "alice",
        "reason": "reorg",
        "changed_fields": ["scope_text"],
        "changed_at": "2026-01-02T00:00:00+00:00",
        "emitted_at": "2026-01-02T00:00:00+00:00",
        "scope": _scope_snapshot(),
        "targets": ["analytics", "automations", "intent_routing"],
        "propagation": {
            "intent_routing": {"target": "intent_routing", "status": "refreshed"}
        },
        "persisted": True,
    }
    listing = AsyncMock(return_value=[sample])
    with patch.object(main, "list_scope_change_events", new=listing):
        response = client.get(
            "/api/v1/scope-events",
            params={"limit": 25, "profile": "admin"},
            headers=admin_headers,
        )
        assert client.get("/api/v1/scope-events").status_code == 401

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 1
    assert body["items"] == [sample]
    listing.assert_awaited_once_with(25, profile="admin")


def test_scope_events_route_requires_admin(client, non_admin_headers):
    assert client.get("/api/v1/scope-events").status_code == 401
    assert (
        client.get("/api/v1/scope-events", headers=non_admin_headers).status_code == 403
    )


def test_scope_events_route_maps_upstream_errors(client, admin_headers):
    with patch.object(
        main,
        "list_scope_change_events",
        new=AsyncMock(side_effect=UpstreamError("clio down")),
    ):
        response = client.get("/api/v1/scope-events", headers=admin_headers)

    assert response.status_code == 502
    assert "clio down" in response.json()["detail"]
