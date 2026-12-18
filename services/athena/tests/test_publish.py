import asyncio
import hashlib
import logging
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pydantic
import pytest
from fastapi import HTTPException

import main
from auth import dependencies
from config import settings
from models import PublishRequest, PublishResponse


def test_publish_helper_success_returns_id_and_iso_timestamps(caplog):
    put_item = AsyncMock(return_value={"item": {}})
    body = PublishRequest(
        body="# Entry\nBody text",
        tags=["Wiki", " K8S "],
        metadata={"title": "Entry title", "author": "oracle"},
    )
    expected_id = hashlib.sha256(body.body.encode("utf-8")).hexdigest()[:16]

    with (
        patch.object(main, "_put_item", new=put_item),
        caplog.at_level(logging.INFO, logger=main.__name__),
    ):
        result = asyncio.run(main.persist_knowledge_entry(body))

    assert isinstance(result, PublishResponse)
    assert result.id == expected_id
    assert result.created_at
    assert result.created_at == result.updated_at
    assert datetime.fromisoformat(result.created_at).utcoffset() is not None
    put_item.assert_awaited_once()
    item = put_item.await_args.args[0]
    assert item["app"] == "wiki"
    assert item["id"] == expected_id
    assert item["title"] == "Entry title"
    assert item["body"] == "# Entry\nBody text"
    assert item["content"] == "# Entry\nBody text"
    assert item["tags"] == ["wiki", "k8s"]
    assert item["author"] == "oracle"
    assert any(r.levelno == logging.INFO for r in caplog.records)


def test_publish_handler_success_returns_response_from_helper():
    expected = PublishResponse(
        id="entry-1",
        created_at="2026-01-01T00:00:00+00:00",
        updated_at="2026-01-01T00:00:00+00:00",
    )
    helper = AsyncMock(return_value=expected)
    body = PublishRequest(body="# Entry", tags=["wiki"])

    with patch.object(main, "persist_knowledge_entry", new=helper):
        result = asyncio.run(main.publish_knowledge(body))

    helper.assert_awaited_once_with(body)
    assert result == expected


def test_publish_route_registered_with_201_status():
    routes = {route.path: route for route in main.app.routes if "POST" in route.methods}
    for path in ("/wiki/publish", "/publish"):
        assert path in routes
        assert routes[path].status_code == 201
        assert routes[path].endpoint is main.publish_knowledge


def test_publish_route_returns_201_with_id_and_timestamps(client, monkeypatch):
    helper = AsyncMock(
        return_value=PublishResponse(
            id="entry-1",
            created_at="2026-01-01T00:00:00+00:00",
            updated_at="2026-01-01T00:00:00+00:00",
        )
    )
    main.app.dependency_overrides[dependencies.require_user] = lambda: None
    try:
        with patch.object(main, "persist_knowledge_entry", new=helper):
            resp = client.post(
                "/wiki/publish",
                json={
                    "body": "# Entry",
                    "tags": ["wiki"],
                    "metadata": {"title": "Entry"},
                },
            )
    finally:
        main.app.dependency_overrides.clear()

    assert resp.status_code == 201
    assert resp.json() == {
        "id": "entry-1",
        "created_at": "2026-01-01T00:00:00+00:00",
        "updated_at": "2026-01-01T00:00:00+00:00",
    }
    helper.assert_awaited_once()


def test_publish_validation_errors_raise():
    with pytest.raises(pydantic.ValidationError):
        PublishRequest(body="")
    with pytest.raises(pydantic.ValidationError):
        PublishRequest()


def test_publish_route_rejects_invalid_body(client):
    resp = client.post("/wiki/publish", json={"body": ""})
    assert resp.status_code == 422


def test_publish_auth_failure_missing_credentials_raises_401(monkeypatch):
    monkeypatch.setattr(settings, "cognito_user_pool_id", "us-east-1_TESTPOOL")
    monkeypatch.setattr(settings, "cognito_app_client_id", "test-client")

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(dependencies.require_user(None))

    assert exc_info.value.status_code == 401


def test_publish_auth_failure_invalid_token_raises_401(monkeypatch):
    monkeypatch.setattr(settings, "cognito_user_pool_id", "us-east-1_TESTPOOL")
    monkeypatch.setattr(settings, "cognito_app_client_id", "test-client")
    credentials = SimpleNamespace(credentials="invalid-token")

    with patch.object(
        dependencies.verifier,
        "verify",
        new=AsyncMock(side_effect=ValueError("bad token")),
    ):
        with pytest.raises(HTTPException) as exc_info:
            asyncio.run(dependencies.require_user(credentials))

    assert exc_info.value.status_code == 401
    assert "bad token" in exc_info.value.detail


def test_publish_route_requires_auth_when_cognito_configured(client, monkeypatch):
    monkeypatch.setattr(settings, "cognito_user_pool_id", "us-east-1_TESTPOOL")
    monkeypatch.setattr(settings, "cognito_app_client_id", "test-client")
    helper = AsyncMock()

    with patch.object(main, "persist_knowledge_entry", new=helper):
        resp = client.post("/wiki/publish", json={"body": "# Entry"})

    assert resp.status_code == 401
    helper.assert_not_awaited()
