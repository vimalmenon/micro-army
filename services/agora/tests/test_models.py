import json
from pathlib import Path

import pytest
from pydantic import ValidationError
from shared.health import HealthResponse as SharedHealthResponse

import main
import models

_MODELS_SOURCE = (Path(__file__).resolve().parents[1] / "src" / "models.py").read_text(
    encoding="utf-8"
)


def test_health_response_is_imported_from_shared_health_not_redefined():
    assert models.HealthResponse is SharedHealthResponse
    assert "from shared.health import" in _MODELS_SOURCE
    assert "class HealthResponse" not in _MODELS_SOURCE


def test_agora_health_payload_sets_service_and_status():
    payload = models.agora_health_payload()

    assert isinstance(payload, SharedHealthResponse)
    assert payload.service == "agora"
    assert payload.service == models.AGORA_SERVICE_NAME
    dumped = payload.model_dump(mode="json")
    assert dumped["status"] == "ok"
    assert dumped["liveness"]["status"] == "ok"
    assert dumped["readiness"]["status"] == "ok"


def test_health_payload_serialization_round_trips_canonical_contract():
    payload = models.agora_health_payload()

    dumped = payload.model_dump(mode="json")
    assert set(dumped) >= {
        "service",
        "status",
        "version",
        "uptime_seconds",
        "liveness",
        "readiness",
    }
    assert dumped["service"] == "agora"
    assert dumped["status"] == "ok"
    assert dumped["version"] == ""
    assert dumped["uptime_seconds"] is None
    assert dumped["liveness"]["status"] == "ok"
    assert dumped["readiness"]["status"] == "ok"
    assert dumped["readiness"]["dependencies"] == []

    parsed_json = json.loads(payload.model_dump_json())
    assert parsed_json == dumped

    round_tripped = SharedHealthResponse.model_validate(dumped)
    assert round_tripped.service == "agora"
    assert round_tripped.model_dump(mode="json") == dumped


def test_main_build_health_response_uses_models_payload():
    payload = main.build_health_response()

    assert isinstance(payload, SharedHealthResponse)
    assert payload.model_dump(mode="json") == models.agora_health_payload().model_dump(
        mode="json"
    )


def test_error_response_serializes_detail():
    error = models.ErrorResponse(detail="unknown upstream 'nope'")

    assert error.model_dump() == {"detail": "unknown upstream 'nope'"}
    assert json.loads(error.model_dump_json()) == {"detail": "unknown upstream 'nope'"}

    with pytest.raises(ValidationError):
        models.ErrorResponse(detail="x", extra_field="nope")


def test_upstream_list_response_serializes_summaries():
    listing = models.UpstreamListResponse(
        upstreams=[
            {
                "name": "clio",
                "base_url": "http://clio:8000",
                "auth_mode": "none",
                "timeout": 10,
            }
        ]
    )

    dumped = listing.model_dump(mode="json")
    assert dumped == {
        "upstreams": [
            {
                "name": "clio",
                "base_url": "http://clio:8000",
                "auth_mode": "none",
                "timeout": 10.0,
            }
        ]
    }
    assert json.loads(listing.model_dump_json()) == dumped
    assert models.UpstreamListResponse.model_validate(dumped) == listing

    with pytest.raises(ValidationError):
        models.UpstreamSummary(name="", base_url="http://clio:8000")
    with pytest.raises(ValidationError):
        models.UpstreamSummary(name="clio", base_url="http://clio:8000", timeout=0)
