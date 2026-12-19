from datetime import datetime

import pytest
from pydantic import BaseModel, ValidationError

from integration_models import (
    IntegrationItem,
    IntegrationListResponse,
    IntegrationStateUpdate,
    IntegrationStateUpdateResponse,
)


def test_integration_item_and_state_update_are_snake_case_basemodels():
    for model in (IntegrationItem, IntegrationStateUpdate, IntegrationListResponse):
        assert issubclass(model, BaseModel)
        for field_name in model.model_fields:
            assert field_name == field_name.lower() and "-" not in field_name
    assert set(IntegrationItem.model_fields) == {
        "id",
        "name",
        "enabled",
        "created_at",
        "updated_at",
    }
    assert set(IntegrationStateUpdate.model_fields) == {"id", "enabled", "updated_at"}


def test_integration_item_and_state_update_iso_timestamps_and_list_items():
    item = IntegrationItem(
        id="slack",
        name="Slack",
        enabled=True,
        created_at="2026-12-18T12:00:00Z",
        updated_at="2026-12-18T13:00:00+00:00",
    )
    state = IntegrationStateUpdateResponse(
        id="slack", enabled=False, updated_at="2026-12-18T14:00:00Z"
    )
    response = IntegrationListResponse(items=[item])
    assert response.model_dump()["items"][0]["id"] == "slack"
    assert state.enabled is False
    for value in (item.created_at, item.updated_at, state.updated_at):
        datetime.fromisoformat(value.replace("Z", "+00:00"))


@pytest.mark.parametrize("field_name", ["created_at", "updated_at"])
def test_integration_item_rejects_invalid_iso_timestamp(field_name):
    kwargs = {"id": "x", "name": "X"}
    kwargs[field_name] = "not-a-timestamp"
    with pytest.raises(ValidationError, match="ISO 8601"):
        IntegrationItem(**kwargs)


def test_integration_state_update_rejects_invalid_timestamp():
    with pytest.raises(ValidationError, match="ISO 8601"):
        IntegrationStateUpdate(id="x", enabled=True, updated_at="bad")
