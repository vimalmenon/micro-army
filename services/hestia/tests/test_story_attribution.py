from unittest.mock import AsyncMock, patch

import pytest
from athena_client import UpstreamError
from config import settings

PATH = "/api/v1/internal/story-attribution"
TIMESTAMP = "2026-12-16T08:00:00Z"
BODY = {
    "identifier": "COM-1",
    "state": "In Progress",
    "agent": "macbook",
    "timestamp": TIMESTAMP,
}


@pytest.fixture
def internal_headers(monkeypatch):
    monkeypatch.setattr(settings, "api_key", "test-story-attribution-key")
    return {"X-API-Key": settings.api_key}


def test_internal_story_attribution_requires_api_key(
    client, internal_headers, admin_headers
):
    with patch("src.main.record_state_attribution", new=AsyncMock()) as record:
        for headers in ({}, {"X-API-Key": "wrong"}, admin_headers):
            assert client.post(PATH, json=BODY, headers=headers).status_code == 401
    record.assert_not_awaited()


def test_finisher_tick_can_record_story_attribution(client, internal_headers):
    result = {
        "identifier": "COM-1",
        "state": "In Progress",
        "fields": {"picked_by_agent": "macbook", "picked_at": TIMESTAMP},
    }
    with patch(
        "src.main.record_state_attribution", new=AsyncMock(return_value=result)
    ) as record:
        response = client.post(PATH, json=BODY, headers=internal_headers)

    assert response.status_code == 200
    assert response.json() == result
    record.assert_awaited_once_with("COM-1", "In Progress", "macbook", TIMESTAMP)


@pytest.mark.parametrize("error", [UpstreamError("offline"), RuntimeError("offline")])
def test_internal_story_attribution_error_returns_502(client, internal_headers, error):
    with patch("src.main.record_state_attribution", new=AsyncMock(side_effect=error)):
        response = client.post(PATH, json=BODY, headers=internal_headers)

    assert response.status_code == 502
    assert response.json() == {"detail": "offline"}


def test_internal_story_attribution_validates_required_identifier(
    client, internal_headers
):
    with patch("src.main.record_state_attribution", new=AsyncMock()) as record:
        response = client.post(
            PATH, json={"state": "In Progress"}, headers=internal_headers
        )

    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", "identifier"]
    record.assert_not_awaited()
