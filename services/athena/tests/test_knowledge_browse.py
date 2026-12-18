import asyncio
import inspect
import logging
from typing import get_type_hints
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi.testclient import TestClient

import main
from models import KnowledgeEntry, KnowledgeListResponse

TIMESTAMP = "2026-01-01T00:00:00+00:00"


def test_knowledge_handlers_async_documented_typed():
    for handler, response_model, paths in (
        (main.browse_knowledge, KnowledgeListResponse, ("/knowledge", "/wiki/knowledge")),
        (
            main.get_knowledge_entry,
            KnowledgeEntry,
            ("/knowledge/{entry_id}", "/wiki/knowledge/{entry_id}"),
        ),
    ):
        assert inspect.iscoroutinefunction(handler)
        assert get_type_hints(handler)["return"] is response_model
        assert inspect.getdoc(handler)
        for path in paths:
            route = next(
                route
                for route in main.app.routes
                if route.path == path and "GET" in route.methods
            )
            assert route.endpoint is handler
            assert route.response_model is response_model

    assert inspect.iscoroutinefunction(main.list_knowledge_entries)
    assert main.list_knowledge_entries is main.browse_knowledge


def test_list_knowledge_returns_items_envelope_and_logs_info(client: TestClient, caplog):
    items = [
        {
            "id": "e1",
            "title": "Entry one",
            "body": "Body one",
            "tags": ["wiki"],
            "metadata": {"source": "test"},
            "created_at": TIMESTAMP,
            "updated_at": TIMESTAMP,
        },
        {
            "id": "e2",
            "title": "Entry two",
            "body": "Body two",
            "tags": [],
            "metadata": {},
            "created_at": TIMESTAMP,
            "updated_at": TIMESTAMP,
        },
    ]
    with patch.object(main, "_fetch_all_items", AsyncMock(return_value=items)):
        with caplog.at_level(logging.INFO, logger=main.logger.name):
            response = client.get("/knowledge")
        assert client.get("/wiki/knowledge").status_code == 200

    assert response.status_code == 200
    entries = response.json()["items"]
    assert isinstance(entries, list)
    assert [entry["id"] for entry in entries] == ["e1", "e2"]
    assert entries[0]["body"] == "Body one"
    assert entries[0]["metadata"] == {"source": "test"}
    assert entries[0]["created_at"] == TIMESTAMP
    assert "Knowledge entries browsed: count=2" in caplog.text


def test_get_knowledge_returns_entry_and_logs_info(client: TestClient, caplog):
    item = {
        "id": "e1",
        "title": "Entry",
        "body": "Body",
        "tags": ["wiki"],
        "created_at": TIMESTAMP,
        "updated_at": TIMESTAMP,
    }
    with patch.object(main, "_fetch_item", AsyncMock(return_value=item)):
        with caplog.at_level(logging.INFO, logger=main.logger.name):
            response = client.get("/knowledge/e1")
        assert client.get("/wiki/knowledge/e1").status_code == 200

    assert response.status_code == 200
    assert response.json()["id"] == "e1"
    assert response.json()["body"] == "Body"
    assert "Fetched knowledge entry: id=e1" in caplog.text


def test_missing(client: TestClient):
    with patch.object(main, "_fetch_item", AsyncMock(return_value=None)):
        response = client.get("/knowledge/missing")

    assert response.status_code == 404


def test_get_degrades_when_s3_body_fetch_fails(client: TestClient, caplog):
    item = {
        "id": "e1",
        "title": "Entry",
        "body": "",
        "s3_key": "entries/e1.md",
        "tags": ["wiki"],
    }
    with (
        patch.object(main, "_fetch_item", AsyncMock(return_value=item)),
        patch.object(main, "_call_s3", AsyncMock(side_effect=RuntimeError("s3 down"))),
        caplog.at_level(logging.ERROR, logger=main.logger.name),
    ):
        response = client.get("/knowledge/e1")

    assert response.status_code == 200
    assert response.json()["id"] == "e1"
    assert response.json()["body"] == ""
    assert "knowledge S3 body fetch failed for e1: s3 down" in caplog.text


def test_fetch_knowledge_body_reads_s3_success():
    call = AsyncMock(return_value=MagicMock(content=b"# S3 Body"))
    with patch.object(main, "_call_s3", call):
        body = asyncio.run(
            main.fetch_knowledge_body({"id": "e1", "s3_key": "entries/e1.md"})
        )

    assert body == "# S3 Body"
    call.assert_awaited_once_with("GET", "/bytes", name="e1", key="entries/e1.md")
