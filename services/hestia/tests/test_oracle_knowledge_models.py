import pytest
from pydantic import ValidationError
from sophia_models import (
    OracleKnowledgeItem,
    OracleKnowledgeListResponse,
    OracleKnowledgePublishRequest,
)


def test_oracle_knowledge_item_serialization():
    item = OracleKnowledgeItem(id="item-1", title="Getting started")

    assert item.model_dump() == {
        "id": "item-1",
        "title": "Getting started",
        "content": "",
        "tags": [],
        "author": "",
        "metadata": {},
        "created_at": "",
        "updated_at": "",
    }


def test_oracle_knowledge_list_response_serialization():
    item = OracleKnowledgeItem(id="item-1", title="Getting started")

    assert OracleKnowledgeListResponse().model_dump() == {"items": [], "total": 0}
    assert OracleKnowledgeListResponse(items=[item], total=1).model_dump() == {
        "items": [item.model_dump()],
        "total": 1,
    }


def test_oracle_knowledge_publish_request_serialization():
    request = OracleKnowledgePublishRequest(title="Getting started")

    assert request.model_dump() == {
        "id": None,
        "title": "Getting started",
        "content": "",
        "tags": [],
        "metadata": {},
    }


def test_oracle_knowledge_publish_request_requires_nonempty_title():
    with pytest.raises(ValidationError):
        OracleKnowledgePublishRequest()

    with pytest.raises(ValidationError):
        OracleKnowledgePublishRequest(title="")


def test_oracle_knowledge_model_field_shapes():
    assert set(OracleKnowledgeItem.model_fields) == {
        "id",
        "title",
        "content",
        "tags",
        "author",
        "metadata",
        "created_at",
        "updated_at",
    }
    assert set(OracleKnowledgeListResponse.model_fields) == {"items", "total"}
    assert set(OracleKnowledgePublishRequest.model_fields) == {
        "id",
        "title",
        "content",
        "tags",
        "metadata",
    }
