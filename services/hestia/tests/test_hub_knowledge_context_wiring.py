import asyncio
from unittest.mock import AsyncMock, patch

import main


def test_hub_browse_delegates_to_get_knowledge_context():
    context = AsyncMock(return_value="Recent Oracle knowledge")
    with patch.object(main, "get_knowledge_context", new=context):
        result = asyncio.run(main.hub_browse_knowledge())

    context.assert_awaited_once()
    assert result["context"] == "Recent Oracle knowledge"
    assert result["total"] == 1
    assert result["items"][0]["id"] == "oracle-knowledge"
    assert result["items"][0]["content"] == "Recent Oracle knowledge"


def test_hub_browse_works_with_empty_context():
    context = AsyncMock(return_value="")
    with patch.object(main, "get_knowledge_context", new=context):
        result = asyncio.run(main.hub_browse_knowledge())

    context.assert_awaited_once()
    assert result == {"items": [], "total": 0, "context": ""}


def test_hub_publish_delegates_to_get_knowledge_context():
    context = AsyncMock(return_value="Recent Oracle knowledge")
    body = main.HubKnowledgePublishRequest(
        id="K-1", title="Runbook", content="Steps", tags=["ops"]
    )
    with patch.object(main, "get_knowledge_context", new=context):
        result = asyncio.run(main.hub_publish_knowledge(body))

    context.assert_awaited_once()
    assert result.context_available is True
    assert result.item["id"] == "K-1"
    assert result.item["title"] == "Runbook"
    assert result.item["content"] == "Steps"
    assert result.item["tags"] == ["ops"]


def test_hub_publish_works_with_empty_context():
    context = AsyncMock(return_value="")
    body = main.HubKnowledgePublishRequest(title="Runbook")
    with patch.object(main, "get_knowledge_context", new=context):
        result = asyncio.run(main.hub_publish_knowledge(body))

    context.assert_awaited_once()
    assert result.context_available is False
    assert result.item["title"] == "Runbook"
    assert result.item["id"] == "hub-knowledge"


def test_hub_knowledge_routes_registered():
    paths = {getattr(route, "path", "") for route in main.app.routes}
    assert "/api/v1/hub/knowledge" in paths
    assert "/api/v1/hub/knowledge/publish" in paths
