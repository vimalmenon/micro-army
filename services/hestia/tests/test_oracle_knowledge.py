import asyncio
import logging
from datetime import datetime
from unittest.mock import AsyncMock, patch

import pytest
from pydantic import ValidationError

import main
import oracle
import oracle_knowledge_models as knowledge_models


def test_browse_route_returns_items_and_context():
    context = AsyncMock(return_value="Recent Oracle knowledge")

    with patch.object(main, "get_knowledge_context", new=context):
        result = asyncio.run(main.hub_browse_knowledge())

    context.assert_awaited_once()
    assert result["total"] == 1
    assert result["context"] == "Recent Oracle knowledge"
    assert result["items"][0]["content"] == "Recent Oracle knowledge"


def test_publish_route_persists_and_returns_item():
    context = AsyncMock(return_value="Recent Oracle knowledge")
    body = main.HubKnowledgePublishRequest(
        id="K-1", title="Runbook", content="Steps", tags=["ops"]
    )

    with patch.object(main, "get_knowledge_context", new=context):
        result = asyncio.run(main.hub_publish_knowledge(body))

    context.assert_awaited_once()
    assert result.context_available is True
    assert result.item == {
        "id": "K-1",
        "title": "Runbook",
        "content": "Steps",
        "tags": ["ops"],
        "metadata": {},
    }


def test_publish_request_validation_error_requires_title():
    with pytest.raises(ValidationError):
        main.HubKnowledgePublishRequest()
    with pytest.raises(ValidationError):
        knowledge_models.KnowledgePublishRequest()
    with pytest.raises(ValidationError):
        knowledge_models.KnowledgePublishRequest(title="")


def test_browse_and_publish_fail_soft_when_clio_context_fails(caplog):
    context = AsyncMock(side_effect=RuntimeError("clio unavailable"))
    body = main.HubKnowledgePublishRequest(title="Runbook")

    with (
        patch.object(main, "get_knowledge_context", new=context),
        caplog.at_level(logging.ERROR, logger=main.__name__),
    ):
        browse_result = asyncio.run(main.hub_browse_knowledge())
        publish_result = asyncio.run(main.hub_publish_knowledge(body))

    assert browse_result == {"items": [], "total": 0, "context": ""}
    assert publish_result.context_available is False
    assert publish_result.item["title"] == "Runbook"
    assert context.await_count == 2
    assert any("clio unavailable" in message for message in caplog.messages)


def test_oracle_knowledge_publish_success_builds_item_with_iso_timestamps(caplog):
    get_item = AsyncMock(return_value=None)
    put_item = AsyncMock(return_value={"ok": True})

    with (
        patch.object(oracle, "get_item", new=get_item),
        patch.object(oracle, "put_item", new=put_item),
        caplog.at_level(logging.INFO, logger=oracle.__name__),
    ):
        item = asyncio.run(
            oracle.build_knowledge_item(
                {"id": "K-2", "title": "Guide", "content": "Body", "tags": ["docs"]}
            )
        )

    get_item.assert_awaited_once_with("oracle-knowledge", "K-2")
    put_item.assert_awaited_once()
    assert put_item.await_args.args[:2] == ("oracle-knowledge", "K-2")
    assert item["id"] == "K-2"
    assert datetime.fromisoformat(item["created_at"])
    assert datetime.fromisoformat(item["updated_at"])
    assert any(r.levelno == logging.INFO for r in caplog.records)


def test_oracle_knowledge_browse_lists_items_and_fails_soft_on_clio_error(caplog):
    query_items = AsyncMock(
        return_value=[
            {"app": "oracle-knowledge", "id": "K-1", "title": "Runbook"},
        ]
    )
    with patch.object(oracle, "query_items", new=query_items):
        items = asyncio.run(oracle.list_knowledge_items())

    assert [item["id"] for item in items] == ["K-1"]

    failing_query = AsyncMock(side_effect=RuntimeError("clio down"))
    with (
        patch.object(oracle, "query_items", new=failing_query),
        caplog.at_level(logging.ERROR, logger=oracle.__name__),
    ):
        assert asyncio.run(oracle.list_knowledge_items()) == []
    assert any("clio down" in message for message in caplog.messages)


def test_oracle_knowledge_publish_fails_soft_on_clio_error(caplog):
    put_item = AsyncMock(side_effect=RuntimeError("clio write down"))

    with (
        patch.object(oracle, "get_item", new=AsyncMock(return_value=None)),
        patch.object(oracle, "put_item", new=put_item),
        caplog.at_level(logging.ERROR, logger=oracle.__name__),
    ):
        result = asyncio.run(
            oracle.build_knowledge_item({"id": "K-3", "title": "Broken"})
        )

    assert result == {}
    assert any("clio write down" in message for message in caplog.messages)


def test_oracle_get_knowledge_route_returns_content_and_raises_on_upstream_error():
    with patch.object(
        main,
        "get_knowledge",
        new=AsyncMock(return_value={"content": "notes", "updated_at": None}),
    ):
        response = asyncio.run(main.oracle_get_knowledge())
    assert response.content == "notes"

    with patch.object(
        main,
        "get_knowledge",
        new=AsyncMock(side_effect=main.UpstreamError("clio down")),
    ):
        with pytest.raises(main.HTTPException) as exc_info:
            asyncio.run(main.oracle_get_knowledge())
    assert exc_info.value.status_code == 502
