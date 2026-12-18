import json
from datetime import datetime

import pytest

from pydantic import BaseModel

import sophia_models as models
from sophia_models import (
    IntegrationCreate,
    IntegrationListResponse,
    IntegrationRead,
    IntegrationUpdate,
)


def test_integration_models_are_pydantic_basemodels():
    names = [
        "Integration",
        "IntegrationCreateRequest",
        "IntegrationCreateResponse",
        "IntegrationUpdateRequest",
        "IntegrationUpdateResponse",
        "IntegrationTestRequest",
        "IntegrationTestResponse",
        "IntegrationDisconnectRequest",
        "IntegrationDisconnectResponse",
    ]
    for name in names:
        model = getattr(models, name)
        assert issubclass(model, BaseModel)


def test_integration_fields_are_snake_case():
    assert set(models.Integration.model_fields) == {
        "id",
        "app",
        "name",
        "config",
        "status",
        "created_at",
        "updated_at",
    }
    for name, field in models.Integration.model_fields.items():
        assert name == name.lower() and "-" not in name
    for model in (
        models.IntegrationCreateRequest,
        models.IntegrationUpdateRequest,
        models.IntegrationTestResponse,
        models.IntegrationDisconnectResponse,
    ):
        for name in model.model_fields:
            assert name == name.lower() and "-" not in name


def test_integration_instantiates_serializes_and_carries_iso_timestamps():
    integration = models.Integration(
        id="github",
        app="integrations",
        name="GitHub",
        config={"token_env": "GITHUB_TOKEN"},
        status="connected",
        created_at="2026-01-01T00:00:00+00:00",
        updated_at="2026-01-02T00:00:00+00:00",
    )

    payload = integration.model_dump()
    assert payload["created_at"] == "2026-01-01T00:00:00+00:00"
    assert payload["updated_at"] == "2026-01-02T00:00:00+00:00"
    encoded = json.loads(integration.model_dump_json())
    assert encoded["id"] == "github"
    assert encoded["config"] == {"token_env": "GITHUB_TOKEN"}
    assert encoded["status"] == "connected"


def test_integration_request_response_models_instantiate_and_serialize():
    create = models.IntegrationCreateRequest(
        name="Athena", config={"url": "http://athena"}
    )
    assert create.model_dump()["name"] == "Athena"
    assert create.id is None

    created = models.IntegrationCreateResponse(
        id="athena",
        name="Athena",
        created_at="2026-01-01T00:00:00+00:00",
        updated_at="2026-01-01T00:00:00+00:00",
    )
    assert (
        json.loads(created.model_dump_json())["created_at"]
        == "2026-01-01T00:00:00+00:00"
    )

    update = models.IntegrationUpdateRequest(status="connected")
    assert update.model_dump() == {"name": None, "config": None, "status": "connected"}

    tested = models.IntegrationTestResponse(
        id="athena", success=True, message="ok", tested_at="2026-01-02T00:00:00+00:00"
    )
    assert tested.success is True
    assert tested.model_dump()["tested_at"] == "2026-01-02T00:00:00+00:00"

    disconnect = models.IntegrationDisconnectRequest(id="athena", reason="manual")
    assert disconnect.reason == "manual"
    disconnected = models.IntegrationDisconnectResponse(
        id="athena", disconnected_at="2026-01-03T00:00:00+00:00"
    )
    assert disconnected.disconnected is True
    assert disconnected.status == "disconnected"


READ_FIELDS = {"id", "app", "name", "config", "status", "created_at", "updated_at"}


def test_all_models_subclass_base_model():
    assert issubclass(IntegrationCreate, BaseModel)
    assert issubclass(IntegrationUpdate, BaseModel)
    assert issubclass(IntegrationRead, BaseModel)
    assert issubclass(IntegrationListResponse, BaseModel)


def test_integration_read_has_expected_fields():
    assert set(IntegrationRead.model_fields) == READ_FIELDS


def test_models_serialize_snake_case_and_iso_timestamps():
    record = IntegrationRead(
        id="i1",
        app="integrations",
        name="Slack",
        config={"token": "x"},
        status="active",
        created_at="2026-01-01T00:00:00+00:00",
        updated_at="2026-01-02T03:04:05Z",
    )

    assert set(record.model_dump()) == READ_FIELDS
    payload = json.loads(record.model_dump_json())
    assert set(payload) == READ_FIELDS
    assert payload["created_at"] == "2026-01-01T00:00:00+00:00"
    assert payload["updated_at"] == "2026-01-02T03:04:05Z"
    for field in ("created_at", "updated_at"):
        datetime.fromisoformat(payload[field].replace("Z", "+00:00"))


def test_integration_list_response_items():
    record = IntegrationRead(id="i1", app="integrations", name="Slack")
    items = IntegrationListResponse(items=[record]).model_dump()["items"]

    assert len(items) == 1
    assert items[0]["id"] == "i1"


def test_create_and_update_models_serialize():
    create = IntegrationCreate(name="Slack", config={"a": 1})
    assert create.model_dump() == {
        "app": "integrations",
        "name": "Slack",
        "config": {"a": 1},
        "status": "active",
    }

    update = IntegrationUpdate(status="inactive", config={"a": 2})
    assert update.model_dump(exclude_none=True) == {"status": "inactive", "config": {"a": 2}}


def test_invalid_timestamp_rejected():
    with pytest.raises(ValueError, match="must be an ISO 8601 timestamp"):
        IntegrationRead(
            id="x",
            app="integrations",
            name="X",
            created_at="not-a-date",
            updated_at="2026-01-01T00:00:00Z",
        )
