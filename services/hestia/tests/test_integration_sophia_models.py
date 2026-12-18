import json

from pydantic import BaseModel

import sophia_models as models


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
