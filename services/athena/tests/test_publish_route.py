import asyncio
import inspect
from datetime import datetime
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

import main
from auth.dependencies import require_user
from config import settings
from models import PublishRequest, PublishResponse

TIMESTAMP = "2026-01-01T00:00:00+00:00"


def test_publish_route_registered_as_async_post():
    assert inspect.iscoroutinefunction(main.publish_knowledge)
    for path in ("/wiki/publish", "/publish"):
        route = next(route for route in main.app.routes if route.path == path and "POST" in route.methods)
        assert route.endpoint is main.publish_knowledge


def test_publish_knowledge_delegates_to_persist_helper():
    expected = PublishResponse(id="entry", created_at=TIMESTAMP, updated_at=TIMESTAMP)
    helper = AsyncMock(return_value=expected)
    body = PublishRequest(body="# Entry", tags=["Wiki"], metadata={"title": "Entry"})

    with patch.object(main, "persist_knowledge_entry", helper):
        result = asyncio.run(main.publish_knowledge(body))

    helper.assert_awaited_once_with(body)
    assert result == expected


def test_post_publish_success_returns_201_id_and_timestamps(client: TestClient, monkeypatch):
    helper = AsyncMock(return_value=PublishResponse(id="entry-1", created_at=TIMESTAMP, updated_at=TIMESTAMP))
    main.app.dependency_overrides[require_user] = lambda: None
    try:
        with patch.object(main, "persist_knowledge_entry", helper):
            resp = client.post(
                "/wiki/publish",
                json={"body": "# Entry", "tags": ["wiki"], "metadata": {"title": "Entry"}},
            )
    finally:
        main.app.dependency_overrides.clear()

    assert resp.status_code == 201
    assert resp.json() == {"id": "entry-1", "created_at": TIMESTAMP, "updated_at": TIMESTAMP}
    helper.assert_awaited_once()
    body = helper.await_args.args[0]
    assert isinstance(body, PublishRequest)
    assert body.body == "# Entry"
    assert body.tags == ["wiki"]


def test_unauthenticated_publish_rejected_401(client: TestClient, monkeypatch):
    monkeypatch.setattr(settings, "cognito_user_pool_id", "us-east-1_TESTPOOL")
    monkeypatch.setattr(settings, "cognito_app_client_id", "client")
    monkeypatch.setattr(settings, "cognito_region", "us-east-1")
    helper = AsyncMock()
    payload = {"body": "# Entry", "tags": []}

    with patch.object(main, "persist_knowledge_entry", helper):
        assert client.post("/wiki/publish", json=payload).status_code in (401, 403)
        assert client.post("/publish", json=payload).status_code == 401

    helper.assert_not_awaited()


def test_persist_knowledge_entry_puts_clio_item_and_returns_response():
    put = AsyncMock(return_value={"item": {}})
    payload = PublishRequest(body="# Title\nBody", tags=["Wiki"], metadata={"id": "entry-9", "title": "Title"})

    with patch.object(main, "_put_item", put):
        result = asyncio.run(main.persist_knowledge_entry(payload))

    assert result.id == "entry-9"
    assert datetime.fromisoformat(result.created_at) == datetime.fromisoformat(result.updated_at)
    put.assert_awaited_once_with({
        "app": "wiki",
        "id": "entry-9",
        "title": "Title",
        "content": "# Title\nBody",
        "body": "# Title\nBody",
        "tags": ["wiki"],
        "metadata": {"id": "entry-9", "title": "Title"},
        "files": [],
        "author": "athena",
        "created_at": result.created_at,
        "updated_at": result.updated_at,
    })
