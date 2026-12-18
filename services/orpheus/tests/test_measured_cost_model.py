from datetime import datetime

import pytest
from pydantic import ValidationError

from models import CostMeasurement, MeasuredCost, MeasuredCostResponse, TtsMeasurement


@pytest.fixture
def payload():
    return {
        "character_count": 1234,
        "billed_cost": 0.0155,
        "audio_format": "mp3",
        "created_at": "2026-12-18T12:00:00+00:00",
        "updated_at": "2026-12-18T12:05:00+00:00",
    }


def test_measured_cost_round_trips_snake_case_fields(payload):
    model = MeasuredCost.model_validate(payload)

    assert set(MeasuredCost.model_fields) == {
        "character_count", "billed_cost", "audio_format", "created_at", "updated_at"
    }
    for field, value in payload.items():
        assert getattr(model, field) == value
    assert model.model_dump() == payload


@pytest.mark.parametrize("utc_suffix", ["+00:00", "Z"])
def test_measured_cost_preserves_iso_timestamps(payload, utc_suffix):
    timestamps = {
        field: payload[field].replace("+00:00", utc_suffix)
        for field in ("created_at", "updated_at")
    }
    model = MeasuredCost.model_validate({**payload, **timestamps})

    for field, value in timestamps.items():
        timestamp = getattr(model, field)
        assert timestamp == value
        assert datetime.fromisoformat(timestamp.replace("Z", "+00:00")) == (
            datetime.fromisoformat(payload[field])
        )


def test_measured_cost_aliases():
    assert TtsMeasurement is CostMeasurement is MeasuredCostResponse is MeasuredCost


@pytest.mark.parametrize("field", ["created_at", "updated_at"])
def test_measured_cost_rejects_invalid_timestamps(payload, field):
    with pytest.raises(ValidationError, match="must be an ISO 8601 timestamp") as exc:
        MeasuredCost.model_validate({**payload, field: "not-a-timestamp"})
    assert exc.value.errors()[0]["loc"] == (field,)


@pytest.mark.parametrize(
    ("field", "value"),
    [("character_count", -1), ("billed_cost", -0.01), ("audio_format", "")],
)
def test_measured_cost_rejects_out_of_range_fields(payload, field, value):
    with pytest.raises(ValidationError) as exc:
        MeasuredCost.model_validate({**payload, field: value})
    assert exc.value.errors()[0]["loc"] == (field,)
