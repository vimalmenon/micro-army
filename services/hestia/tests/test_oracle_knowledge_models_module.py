import pytest
from pydantic import ValidationError

import oracle_knowledge_models as models


def test_models_import_cleanly_without_circular_imports():
    for name in (
        "KnowledgeItem",
        "KnowledgeListResponse",
        "KnowledgePublishRequest",
        "KnowledgePublishResponse",
    ):
        assert hasattr(models, name)


def test_knowledge_item_has_snake_case_fields_and_iso_timestamps():
    item = models.KnowledgeItem(
        id="K-1",
        title="Runbook",
        content="Steps",
        tags=["ops"],
        author="oracle",
        metadata={"source": "hub"},
        created_at="2026-01-01T00:00:00+00:00",
        updated_at="2026-01-02T00:00:00+00:00",
    )

    payload = item.model_dump()
    assert payload == {
        "id": "K-1",
        "title": "Runbook",
        "content": "Steps",
        "tags": ["ops"],
        "author": "oracle",
        "metadata": {"source": "hub"},
        "created_at": "2026-01-01T00:00:00+00:00",
        "updated_at": "2026-01-02T00:00:00+00:00",
    }
    assert all(name == name.lower() and "-" not in name for name in payload)


def test_knowledge_list_response_exposes_items_list():
    item = models.KnowledgeItem(id="K-1", title="Runbook")

    assert models.KnowledgeListResponse().model_dump() == {"items": [], "total": 0}
    listed = models.KnowledgeListResponse(items=[item], total=1)
    assert listed.items == [item]
    assert listed.model_dump() == {"items": [item.model_dump()], "total": 1}


def test_publish_request_defaults_and_title_validation():
    request = models.KnowledgePublishRequest(title="Runbook")
    assert request.model_dump() == {
        "id": None,
        "title": "Runbook",
        "content": "",
        "tags": [],
        "author": "",
        "metadata": {},
    }
    with pytest.raises(ValidationError):
        models.KnowledgePublishRequest()
    with pytest.raises(ValidationError):
        models.KnowledgePublishRequest(title="")


def test_publish_response_has_iso_timestamps():
    response = models.KnowledgePublishResponse(
        id="K-1",
        title="Runbook",
        content="Steps",
        tags=["ops"],
        created_at="2026-01-01T00:00:00+00:00",
        updated_at="2026-01-02T00:00:00+00:00",
    )

    payload = response.model_dump()
    assert payload["created_at"] == "2026-01-01T00:00:00+00:00"
    assert payload["updated_at"] == "2026-01-02T00:00:00+00:00"
    assert set(payload) == {
        "id",
        "title",
        "content",
        "tags",
        "author",
        "metadata",
        "created_at",
        "updated_at",
    }
    assert all(name == name.lower() and "-" not in name for name in payload)
