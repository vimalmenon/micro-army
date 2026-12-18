import json

from pydantic import BaseModel

import sophia_models as models


SECRET_MODELS = (
    models.SecretItem,
    models.SecretResponse,
    models.SecretsListResponse,
)


def test_secret_response_models_are_pydantic_basemodels():
    for model in SECRET_MODELS:
        assert issubclass(model, BaseModel)


def test_secret_models_have_no_secret_material_fields():
    forbidden = {
        "value",
        "secret",
        "secret_string",
        "secretstring",
        "plaintext",
        "value_str",
    }
    for model in SECRET_MODELS:
        assert forbidden.isdisjoint(set(model.model_fields))
        for name in model.model_fields:
            assert name == name.lower() and "-" not in name


def test_secret_models_use_snake_case_and_iso_timestamp_fields():
    for model in (models.SecretItem, models.SecretResponse):
        fields = model.model_fields
        assert set(fields) == {"name", "version", "created_at", "updated_at"}
        assert fields["created_at"].annotation is str
        assert fields["updated_at"].annotation is str


def test_secret_models_never_serialize_secret_material():
    secret_value = "super-secret-plaintext-value"
    entry = models.SecretItem(
        name="db-password",
        version=3,
        created_at="2026-01-01T00:00:00+00:00",
        updated_at="2026-01-02T00:00:00+00:00",
        value=secret_value,
        secret_string=secret_value,
    )

    encoded = entry.model_dump_json()
    assert secret_value not in encoded
    parsed = json.loads(encoded)
    assert parsed["name"] == "db-password"
    assert parsed["created_at"] == "2026-01-01T00:00:00+00:00"
    assert parsed["updated_at"] == "2026-01-02T00:00:00+00:00"
    assert parsed["version"] == 3
    assert set(parsed) == {"name", "version", "created_at", "updated_at"}
    assert "value" not in parsed and "secret_string" not in parsed

    response = models.SecretResponse(**entry.model_dump())
    assert secret_value not in response.model_dump_json()

    listing = models.SecretsListResponse(secrets=[entry], count=1, by_path={"prod": 1})
    listing_json = listing.model_dump_json()
    assert secret_value not in listing_json
    list_body = json.loads(listing_json)
    assert list_body["secrets"][0] == {
        "name": "db-password",
        "version": 3,
        "created_at": "2026-01-01T00:00:00+00:00",
        "updated_at": "2026-01-02T00:00:00+00:00",
    }
    assert listing.secrets[0].created_at == "2026-01-01T00:00:00+00:00"
