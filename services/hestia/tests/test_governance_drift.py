import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest

from governance_drift import (
    GovernanceSnapshot,
    SnapshotStory,
    build_drift_report,
    load_snapshot,
    take_snapshot,
)

SNAPSHOT_AT = "2026-01-01T00:00:00+00:00"
DRIFT_URL = "/po/governance/drift"
SNAPSHOT_URL = "/po/governance/snapshot"


@pytest.fixture
def app(app, monkeypatch):
    for name in (
        "seed_scope_profiles",
        "seed_profile_scopes",
        "migrate_focus_store",
        "seed_parameters",
        "seed_qa_wiki_articles",
    ):
        monkeypatch.setattr(f"src.main.{name}", AsyncMock())
    return app


@pytest.fixture
def snapshot():
    return GovernanceSnapshot(
        id="latest",
        created_at=SNAPSHOT_AT,
        stories=[SnapshotStory(identifier="COM-1", priority=2)],
    )


def test_build_drift_report_added_removed_changed():
    items = build_drift_report(
        [
            SnapshotStory(identifier="COM-1"),
            SnapshotStory(identifier="COM-2", priority=2),
        ],
        [{"identifier": "COM-2", "priority": 1}, {"identifier": "COM-3"}],
        [],
        snapshot_created_at=SNAPSHOT_AT,
    )

    assert {(item.kind, item.story_id, item.field) for item in items} == {
        ("added", "COM-3", None),
        ("removed", "COM-1", None),
        ("changed", "COM-2", "priority"),
    }
    changed = next(item for item in items if item.kind == "changed")
    assert (changed.old_value, changed.new_value, changed.audit_ref) == (2, 1, None)
    assert items[-1].timestamp == SNAPSHOT_AT
    timestamps = [datetime.fromisoformat(item.timestamp) for item in items]
    assert timestamps == sorted(timestamps, reverse=True)


def test_build_drift_report_no_changes():
    story = SnapshotStory(
        identifier="COM-1",
        priority=2,
        parent="COM-10",
        state="Todo",
        labels=["governed"],
    )
    assert build_drift_report([story], [story.model_dump()], []) == []


@pytest.mark.parametrize(
    "mention",
    [
        {"request_id": "COM-1"},
        {"in_scope": {"added": ["Deliver COM-1 first"]}},
        {"in_scope": {"removed": ["COM-1"]}},
    ],
)
def test_build_drift_report_audit_ref_linkage(mention):
    now = datetime.now(timezone.utc)
    latest = (now - timedelta(hours=1)).isoformat()
    audit_events = [
        {
            "id": "older",
            "changed_at": (now - timedelta(hours=2)).isoformat(),
            **mention,
        },
        {"id": "latest", "changed_at": latest, **mention},
        {
            "id": "stale",
            "changed_at": (now - timedelta(hours=25)).isoformat(),
            **mention,
        },
        {"id": "invalid", "changed_at": "not a timestamp", **mention},
        {"id": "other-story", "changed_at": now.isoformat(), "request_id": "COM-10"},
    ]
    items = build_drift_report(
        [SnapshotStory(identifier="COM-1")],
        [
            {
                "identifier": "COM-1",
                "parent": "COM-2",
                "state": "Todo",
                "labels": ["governed"],
            }
        ],
        audit_events,
    )

    assert {item.field: (item.old_value, item.new_value) for item in items} == {
        "parent": (None, "COM-2"),
        "state": (None, "Todo"),
        "labels": ([], ["governed"]),
    }
    assert {(item.timestamp, item.audit_ref) for item in items} == {(latest, "latest")}
    for event in (audit_events[2], audit_events[4]):
        (item,) = build_drift_report(
            [SnapshotStory(identifier="COM-1")],
            [{"identifier": "COM-1", "priority": 1}],
            [event],
        )
        assert item.audit_ref is None


def test_take_snapshot_calls_get_backlog_and_put_item(monkeypatch):
    story = {
        "identifier": "COM-1",
        "priority": 2,
        "parent": "COM-2",
        "state": "Todo",
        "labels": ["governed"],
    }
    backlog = AsyncMock(return_value=[{**story, "title": "Not snapshotted"}])
    put = AsyncMock()
    monkeypatch.setattr("governance_drift.get_backlog", backlog)
    monkeypatch.setattr("governance_drift.put_item", put)

    snapshot = asyncio.run(take_snapshot())

    backlog.assert_awaited_once_with(compact=True)
    put.assert_awaited_once_with(
        "governance-snapshot", "latest", created_at=snapshot.created_at, stories=[story]
    )
    assert snapshot.id == "latest"
    assert snapshot.stories == [SnapshotStory(**story)]


def test_load_snapshot_returns_none_when_absent(monkeypatch):
    get = AsyncMock(return_value=None)
    monkeypatch.setattr("governance_drift.get_item", get)

    assert asyncio.run(load_snapshot()) is None
    get.assert_awaited_once_with("governance-snapshot", "latest")


def test_load_snapshot_parses_stories(monkeypatch, snapshot):
    item = {
        **snapshot.model_dump(),
        "stories": [{"identifier": "COM-1", "priority": 2}],
    }
    monkeypatch.setattr("governance_drift.get_item", AsyncMock(return_value=item))

    assert asyncio.run(load_snapshot()) == snapshot


def test_load_snapshot_returns_none_for_malformed_stories(monkeypatch, snapshot):
    item = {**snapshot.model_dump(), "stories": [{"priority": 2}]}
    monkeypatch.setattr("governance_drift.get_item", AsyncMock(return_value=item))

    assert asyncio.run(load_snapshot()) is None


def test_po_governance_drift_no_snapshot(client, admin_headers, monkeypatch):
    monkeypatch.setattr("sophia_routes.load_snapshot", AsyncMock(return_value=None))

    response = client.get(DRIFT_URL, headers=admin_headers)

    assert response.status_code == 200
    assert response.json()["has_snapshot"] is False


def test_po_governance_drift_with_drift(client, admin_headers, monkeypatch, snapshot):
    backlog = AsyncMock(return_value=[{"identifier": "COM-2"}])
    audit = AsyncMock(return_value=[])
    monkeypatch.setattr("sophia_routes.load_snapshot", AsyncMock(return_value=snapshot))
    monkeypatch.setattr("sophia_routes.get_backlog", backlog)
    monkeypatch.setattr("sophia_routes.list_audit_events", audit)

    response = client.get(DRIFT_URL, headers=admin_headers)

    assert response.status_code == 200
    body = response.json()
    assert body["has_snapshot"] is True
    assert body["snapshot_id"] == snapshot.id
    assert body["snapshot_created_at"] == snapshot.created_at
    added, removed = body["items"]
    assert (added["kind"], added["story_id"], added["field"]) == (
        "added",
        "COM-2",
        None,
    )
    assert (removed["kind"], removed["story_id"], removed["timestamp"]) == (
        "removed",
        "COM-1",
        snapshot.created_at,
    )
    backlog.assert_awaited_once_with(compact=True)
    audit.assert_awaited_once_with(limit=200)


def test_po_governance_drift_fail_soft(client, admin_headers, monkeypatch):
    monkeypatch.setattr(
        "sophia_routes.load_snapshot",
        AsyncMock(side_effect=RuntimeError("Clio offline")),
    )

    response = client.get(DRIFT_URL, headers=admin_headers)

    assert response.status_code == 200
    assert response.json()["has_snapshot"] is False


def test_po_governance_drift_upstream_failure(
    client, admin_headers, monkeypatch, snapshot
):
    monkeypatch.setattr("sophia_routes.load_snapshot", AsyncMock(return_value=snapshot))
    monkeypatch.setattr(
        "sophia_routes.get_backlog",
        AsyncMock(side_effect=RuntimeError("Backlog offline")),
    )

    response = client.get(DRIFT_URL, headers=admin_headers)

    assert response.status_code == 200
    assert response.json() == {
        "has_snapshot": True,
        "snapshot_id": snapshot.id,
        "snapshot_created_at": snapshot.created_at,
        "items": [],
    }


def test_po_governance_snapshot_success(client, admin_headers, monkeypatch, snapshot):
    monkeypatch.setattr("sophia_routes.take_snapshot", AsyncMock(return_value=snapshot))

    response = client.post(SNAPSHOT_URL, headers=admin_headers)

    assert response.status_code == 200
    assert response.json() == {
        "id": snapshot.id,
        "created_at": snapshot.created_at,
        "story_count": 1,
    }


def test_po_governance_snapshot_upstream_failure(client, admin_headers, monkeypatch):
    monkeypatch.setattr(
        "sophia_routes.take_snapshot",
        AsyncMock(side_effect=RuntimeError("Clio offline")),
    )

    response = client.post(SNAPSHOT_URL, headers=admin_headers)

    assert response.status_code == 502
    assert response.json()["detail"] == "Clio offline"


@pytest.mark.parametrize("method, url", [("GET", DRIFT_URL), ("POST", SNAPSHOT_URL)])
def test_po_governance_requires_admin(client, non_admin_headers, method, url):
    assert client.request(method, url, headers=non_admin_headers).status_code == 403
