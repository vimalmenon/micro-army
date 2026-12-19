from pydantic import BaseModel

from integration_models import (
    IntegrationDisableRequest,
    IntegrationDisableResponse,
    IntegrationEnableRequest,
    IntegrationEnableResponse,
    IntegrationListResponse,
    IntegrationResponse,
    IntegrationUpdateRequest,
)


def test_integration_models_are_basemodels_with_snake_case_fields():
    models = (
        IntegrationResponse,
        IntegrationListResponse,
        IntegrationUpdateRequest,
        IntegrationEnableRequest,
        IntegrationDisableRequest,
        IntegrationEnableResponse,
        IntegrationDisableResponse,
    )
    for model in models:
        assert issubclass(model, BaseModel)
        for name in model.model_fields:
            assert name == name.lower() and "-" not in name


def test_integration_state_has_iso_timestamp_string_fields():
    response = IntegrationResponse(
        id="slack",
        name="Slack",
        enabled=False,
        created_at="2026-12-18T12:00:00+00:00",
        updated_at="2026-12-18T13:00:00+00:00",
    )
    assert response.created_at == "2026-12-18T12:00:00+00:00"
    assert response.updated_at == "2026-12-18T13:00:00+00:00"
    assert isinstance(response.created_at, str)
    assert isinstance(response.updated_at, str)
    assert IntegrationResponse(id="x").created_at is None
    assert IntegrationResponse(id="x").updated_at is None


def test_enable_disable_payloads_instantiate():
    assert IntegrationEnableRequest(enabled=True).enabled is True
    assert IntegrationDisableRequest().enabled is False
    assert IntegrationUpdateRequest(enabled=True).enabled is True
    enabled_response = IntegrationEnableResponse(id="slack", enabled=True)
    disabled_response = IntegrationDisableResponse(id="slack", enabled=False)
    assert enabled_response.enabled is True
    assert disabled_response.enabled is False
    assert IntegrationEnableResponse(id="slack").model_dump()["created_at"] is None
