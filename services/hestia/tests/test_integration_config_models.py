from datetime import datetime

import integration_config_models as models
import pytest
from pydantic import BaseModel


def test_integration_config_model_fields() -> None:
    assert issubclass(models.IntegrationConfig, BaseModel)
    fields = set(models.IntegrationConfig.model_fields)
    assert fields == {
        "id",
        "app",
        "name",
        "enabled",
        "config",
        "created_at",
        "updated_at",
        "actor",
        "updated_by",
    }
    assert all(name == name.lower() and "-" not in name for name in fields)


def test_integration_config_serialization_and_defaults() -> None:
    record = models.IntegrationConfig(
        id="webhook",
        app="custom",
        name="Webhook",
        enabled=False,
        config={"event": "created"},
        created_at="2026-01-01T00:00:00Z",
        updated_at="2026-01-02T00:00:00+00:00",
        actor="creator",
        updated_by="editor",
    )

    assert record.model_dump() == {
        "id": "webhook",
        "app": "custom",
        "name": "Webhook",
        "enabled": False,
        "config": {"event": "created"},
        "created_at": "2026-01-01T00:00:00Z",
        "updated_at": "2026-01-02T00:00:00+00:00",
        "actor": "creator",
        "updated_by": "editor",
    }

    defaults = models.IntegrationConfig(id="x", name="name")
    assert defaults.enabled is True
    assert defaults.config == {}


def test_build_integration_config_stamps_missing_timestamps() -> None:
    record = models.build_integration_config("x", "name")

    assert isinstance(record, models.IntegrationConfig)
    assert record.config == {}
    for value in (record.created_at, record.updated_at):
        assert value
        datetime.fromisoformat(value.replace("Z", "+00:00"))


def test_build_integration_config_preserves_explicit_values() -> None:
    created_at = "2026-01-01T00:00:00Z"
    updated_at = "2026-01-02T00:00:00+00:00"
    config = {"event": "created"}

    record = models.build_integration_config(
        "x", "name", created_at=created_at, updated_at=updated_at, config=config
    )

    assert record.created_at == created_at
    assert record.updated_at == updated_at
    assert record.config == config


@pytest.mark.parametrize("field", ["created_at", "updated_at"])
def test_integration_config_rejects_invalid_timestamp(field: str) -> None:
    with pytest.raises(ValueError, match="must be an ISO 8601 timestamp"):
        models.IntegrationConfig.model_validate(
            {"id": "x", "name": "name", field: "not-a-date"}
        )


def test_integration_config_list_response_serializes_items() -> None:
    record = models.IntegrationConfig(id="x", name="name")

    items = models.IntegrationConfigListResponse(items=[record]).model_dump()["items"]

    assert len(items) == 1
    assert items[0]["id"] == record.id
