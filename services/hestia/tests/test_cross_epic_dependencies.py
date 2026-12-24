"""Tests for cross-epic dependency record CRUD endpoints (COM-258)."""

import asyncio
from unittest.mock import AsyncMock, patch

import pytest
from athena_client import UpstreamError

import cross_epic_dependencies
from auth.dependencies import require_admin
from sophia_models import CrossEpicDependencyUpdate


@pytest.fixture
def memory_store(monkeypatch):
    items: dict[tuple[str, str], dict] = {}

    async def fake_put(app, id_, **fields):
        record = {"app": app, "id": id_, **fields}
        items[(app, id_)] = record
        return {"item": record}

    async def fake_get(app, id_):
        return items.get((app, id_))

    async def fake_query(app, **kwargs):
        return [item for (item_app, _), item in items.items() if item_app == app]

    monkeypatch.setattr(cross_epic_dependencies, "put_item", fake_put)
    monkeypatch.setattr(cross_epic_dependencies, "get_item_strict", fake_get)
    monkeypatch.setattr(cross_epic_dependencies, "query_items", fake_query)
    return items


def test_create_read_update_round_trip(client, memory_store):
    created = client.post(
        "/po/cross-epic-dependencies",
        json={
            "source_epic": "COM-100",
            "target_epic": "COM-200",
            "source_story": "COM-101",
            "target_story": "COM-201",
            "description": "Payments epic depends on identity work",
            "owner": "team-payments",
        },
    )
    assert created.status_code == 201, created.text
    record = created.json()
    assert record["id"].startswith("dep-")
    assert record["source_epic"] == "COM-100"
    assert record["target_epic"] == "COM-200"
    assert record["status"] == "open"
    assert record["description"] == "Payments epic depends on identity work"
    assert record["owner"] == "team-payments"
    assert record["created_at"] == record["updated_at"]
    assert record["created_by"] == "admin"
    dependency_id = record["id"]
    assert (cross_epic_dependencies.APP_PARTITION, dependency_id) in memory_store

    fetched = client.get(f"/po/cross-epic-dependencies/{dependency_id}")
    assert fetched.status_code == 200
    assert fetched.json() == record

    listed = client.get("/po/cross-epic-dependencies")
    assert listed.status_code == 200
    assert listed.json()["total"] == 1
    assert listed.json()["items"][0]["id"] == dependency_id

    updated = client.patch(
        f"/po/cross-epic-dependencies/{dependency_id}",
        json={"status": "in_progress", "description": "In delivery", "owner": "team-b"},
    )
    assert updated.status_code == 200, updated.text
    updated_record = updated.json()
    assert updated_record["id"] == dependency_id
    assert updated_record["status"] == "in_progress"
    assert updated_record["description"] == "In delivery"
    assert updated_record["owner"] == "team-b"
    assert updated_record["created_at"] == record["created_at"]
    assert updated_record["updated_at"] >= record["updated_at"]

    refetched = client.get(f"/po/cross-epic-dependencies/{dependency_id}")
    assert refetched.status_code == 200
    assert refetched.json()["status"] == "in_progress"

    put_updated = client.put(
        f"/po/cross-epic-dependencies/{dependency_id}",
        json={"status": "resolved"},
    )
    assert put_updated.status_code == 200
    assert put_updated.json()["status"] == "resolved"


def test_create_accepts_source_target_aliases(client, memory_store):
    response = client.post(
        "/po/cross-epic-dependencies",
        json={"source": "COM-10", "target": "COM-20"},
    )
    assert response.status_code == 201
    body = response.json()
    assert body["source_epic"] == "COM-10"
    assert body["target_epic"] == "COM-20"


def test_invalid_create_requests_return_422_without_persisting(client, memory_store):
    invalid_payloads = [
        {"source_epic": "COM-100"},
        {"target_epic": "COM-200"},
        {"source_epic": "COM-100", "target_epic": "COM-100"},
        {"source_epic": "   ", "target_epic": "COM-200"},
        {"source_epic": "COM-100", "target_epic": "COM-200", "status": "bogus"},
        {"source_epic": "COM-100", "target_epic": "COM-200", "unexpected": "x"},
    ]
    for payload in invalid_payloads:
        response = client.post("/po/cross-epic-dependencies", json=payload)
        assert response.status_code == 422, payload
    assert memory_store == {}


def test_invalid_update_requests_return_422_without_persisting(client, memory_store):
    created = client.post(
        "/po/cross-epic-dependencies",
        json={"source_epic": "COM-100", "target_epic": "COM-200"},
    ).json()
    dependency_id = created["id"]

    for payload in (
        {},
        {"status": "bogus"},
        {"source_epic": " "},
        {"source_epic": "COM-200"},
        {"source_epic": "COM-300", "target_epic": "COM-300"},
        {"source_epic": None},
    ):
        response = client.patch(
            f"/po/cross-epic-dependencies/{dependency_id}", json=payload
        )
        assert response.status_code == 422, payload

    stored = client.get(f"/po/cross-epic-dependencies/{dependency_id}").json()
    assert stored["source_epic"] == "COM-100"
    assert stored["target_epic"] == "COM-200"


def test_unknown_dependency_returns_404(client, memory_store):
    assert client.get("/po/cross-epic-dependencies/dep-missing").status_code == 404
    assert (
        client.patch(
            "/po/cross-epic-dependencies/dep-missing", json={"status": "resolved"}
        ).status_code
        == 404
    )


def test_upstream_failures_return_502(client, memory_store):
    with patch.object(
        cross_epic_dependencies,
        "put_item",
        new=AsyncMock(side_effect=UpstreamError("boom")),
    ):
        response = client.post(
            "/po/cross-epic-dependencies",
            json={"source_epic": "COM-1", "target_epic": "COM-2"},
        )
    assert response.status_code == 502

    with patch.object(
        cross_epic_dependencies,
        "query_items",
        new=AsyncMock(side_effect=UpstreamError("boom")),
    ):
        assert client.get("/po/cross-epic-dependencies").status_code == 502

    with patch.object(
        cross_epic_dependencies,
        "get_item_strict",
        new=AsyncMock(side_effect=UpstreamError("boom")),
    ):
        assert client.get("/po/cross-epic-dependencies/dep-1").status_code == 502
        assert (
            client.patch(
                "/po/cross-epic-dependencies/dep-1", json={"status": "resolved"}
            ).status_code
            == 502
        )


def test_store_helpers_normalize_and_skip_malformed(monkeypatch):
    async def fake_get(app, id_):
        return {
            "id": "dep-old",
            "source": " COM-1 ",
            "target": "COM-2",
            "status": "bogus",
        }

    async def fake_query(app, **kwargs):
        return [
            {
                "id": "dep-1",
                "source_epic": "COM-1",
                "target_epic": "COM-2",
                "created_at": "2026-01-01T00:00:00Z",
            },
            {"id": "dep-2", "source_epic": "COM-1", "target_epic": "COM-1"},
            "not-a-record",
            {
                "id": "dep-3",
                "source_epic": "COM-3",
                "target_epic": "COM-4",
                "created_at": "2026-02-01T00:00:00Z",
            },
        ]

    monkeypatch.setattr(cross_epic_dependencies, "get_item_strict", fake_get)
    monkeypatch.setattr(cross_epic_dependencies, "query_items", fake_query)

    record = asyncio.run(cross_epic_dependencies.get_cross_epic_dependency("dep-old"))
    assert record["source_epic"] == "COM-1"
    assert record["status"] == "open"

    listed = asyncio.run(cross_epic_dependencies.list_cross_epic_dependencies())
    assert [item["id"] for item in listed] == ["dep-3", "dep-1"]


def test_update_helper_rejects_same_epics_and_missing(monkeypatch):
    async def fake_get(app, id_):
        if id_ == "dep-1":
            return {
                "id": "dep-1",
                "source_epic": "COM-1",
                "target_epic": "COM-2",
                "created_at": "2026-01-01T00:00:00Z",
                "updated_at": "2026-01-01T00:00:00Z",
            }
        return None

    async def fake_put(app, id_, **fields):
        return fields

    monkeypatch.setattr(cross_epic_dependencies, "get_item_strict", fake_get)
    monkeypatch.setattr(cross_epic_dependencies, "put_item", fake_put)

    assert (
        asyncio.run(
            cross_epic_dependencies.update_cross_epic_dependency(
                "dep-missing", CrossEpicDependencyUpdate(status="resolved")
            )
        )
        is None
    )

    with pytest.raises(ValueError, match="must differ"):
        asyncio.run(
            cross_epic_dependencies.update_cross_epic_dependency(
                "dep-1", CrossEpicDependencyUpdate(source_epic="COM-2")
            )
        )


def test_cross_epic_routes_require_admin():
    routes = [
        route
        for route in __import__("sophia_routes").router.routes
        if getattr(route, "path", "").startswith("/po/cross-epic-dependencies")
    ]
    assert len(routes) == 5
    for route in routes:
        assert any(dep.call is require_admin for dep in route.dependant.dependencies)
