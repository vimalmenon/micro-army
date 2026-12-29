"""Tests for improvements API route handlers (COM-36)."""

import pytest
from fastapi import HTTPException

from improvement_models import (
    Improvement,
    ImprovementCreate,
    ImprovementUpdate,
    Priority,
    Scope,
    Status,
)


@pytest.mark.asyncio
async def test_delete_improvement_endpoint_deletes(monkeypatch):
    from src import main

    calls = []

    async def fake_delete(improvement_id: str) -> bool:
        calls.append(improvement_id)
        return True

    monkeypatch.setattr(main, "delete_improvement", fake_delete)

    result = await main.delete_improvement_endpoint("abc")

    assert result == {"id": "abc", "deleted": True}
    assert calls == ["abc"]


@pytest.mark.asyncio
async def test_delete_improvement_endpoint_404_when_missing(monkeypatch):
    from src import main

    async def fake_delete(improvement_id: str) -> bool:
        return False

    monkeypatch.setattr(main, "delete_improvement", fake_delete)

    with pytest.raises(HTTPException) as exc:
        await main.delete_improvement_endpoint("missing")

    assert exc.value.status_code == 404
    assert exc.value.detail == "Improvement not found"


@pytest.mark.asyncio
async def test_get_improvement_endpoint_404_when_missing(monkeypatch):
    from src import main

    async def fake_get(improvement_id: str) -> Improvement | None:
        return None

    monkeypatch.setattr(main, "get_improvement", fake_get)

    with pytest.raises(HTTPException) as exc:
        await main.get_improvement_endpoint("missing")

    assert exc.value.status_code == 404
    assert exc.value.detail == "Improvement not found"


@pytest.mark.asyncio
async def test_update_improvement_endpoint_404_when_missing(monkeypatch):
    from src import main

    async def fake_update(improvement_id: str, update: ImprovementUpdate) -> Improvement | None:
        return None

    monkeypatch.setattr(main, "update_improvement", fake_update)

    with pytest.raises(HTTPException) as exc:
        await main.update_improvement_endpoint(
            "missing", ImprovementUpdate(status=Status.APPROVED)
        )

    assert exc.value.status_code == 404
    assert exc.value.detail == "Improvement not found"


@pytest.mark.asyncio
async def test_list_improvements_endpoint_parses_filters(monkeypatch):
    from src import main

    captured = {}

    async def fake_list(**kwargs):
        captured.update(kwargs)
        return [], 0

    monkeypatch.setattr(main, "list_improvements", fake_list)

    response = await main.list_improvements_endpoint(
        status="proposed,approved",
        proposer="code-analyst",
        priority="high,medium",
        category="testing",
        scope="admin",
        sort="priority",
        order="asc",
        limit=5,
        offset=10,
    )

    assert response.items == []
    assert response.total == 0
    assert response.limit == 5
    assert response.offset == 10
    assert captured["status"] == [Status.PROPOSED, Status.APPROVED]
    assert captured["priority"] == [Priority.HIGH, Priority.MEDIUM]
    assert captured["scope"] == Scope.ADMIN
    assert captured["sort"] == "priority"
    assert captured["order"] == "asc"
    assert captured["limit"] == 5
    assert captured["offset"] == 10


@pytest.mark.asyncio
async def test_create_improvement_endpoint_returns_created(monkeypatch):
    from src import main

    data = ImprovementCreate(
        title="Test",
        description="Desc",
        acceptance_criteria="Given X, When Y, Then Z",
        priority=Priority.HIGH,
        category="testing",
        scope=Scope.ADMIN,
        evidence="evidence",
        proposer="code-analyst",
    )
    improvement = Improvement(
        id="new-id",
        title=data.title,
        description=data.description,
        acceptance_criteria=data.acceptance_criteria,
        priority=data.priority,
        category=data.category,
        scope=data.scope,
        evidence=data.evidence,
        proposer=data.proposer,
        status=Status.PROPOSED,
        created_at="2026-12-26T00:00:00+00:00",
        updated_at="2026-12-26T00:00:00+00:00",
    )

    async def fake_create(payload: ImprovementCreate) -> Improvement:
        assert payload == data
        return improvement

    monkeypatch.setattr(main, "create_improvement", fake_create)

    result = await main.create_improvement_endpoint(data)

    assert result is improvement
