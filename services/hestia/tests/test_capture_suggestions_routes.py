from unittest.mock import AsyncMock, patch

import pytest
from athena_client import UpstreamError
from config import settings

INTERNAL = "/api/v1/internal/capture-suggestions"
SCREENSHOT = "/api/v1/screenshots/s1"
DESIGN_RESULT = {
    "screenshot_id": "s1",
    "suggestions": [
        {
            "title": "Spacing",
            "description": "Use consistent spacing.",
            "severity": "medium",
            "component": "Card",
            "standard": "Consistency",
        }
    ],
    "standards_article": "design-standards",
    "warnings": [],
}
RESULT = {
    **DESIGN_RESULT,
    "status": "done",
    "error": None,
    "persisted": True,
    "persist_error": None,
}


@pytest.fixture
def internal_headers(headers, monkeypatch):
    monkeypatch.setattr(settings, "api_key", headers["X-API-Key"])
    return headers


def test_internal_generation(client, internal_headers):
    with patch(
        "src.main.generate_capture_suggestions", AsyncMock(return_value=RESULT)
    ) as generate:
        response = client.post(
            INTERNAL, headers=internal_headers, json={"screenshot_id": " s1 "}
        )
    assert response.status_code == 200
    assert response.json() == RESULT
    generate.assert_awaited_once_with("s1")


def test_internal_generation_requires_key(client, internal_headers):
    with patch("src.main.generate_capture_suggestions", AsyncMock()) as generate:
        response = client.post(INTERNAL, json={"screenshot_id": "s1"})
    assert response.status_code == 401
    generate.assert_not_awaited()


def test_internal_generation_rejects_blank_id(client, internal_headers):
    with patch("src.main.generate_capture_suggestions", AsyncMock()) as generate:
        response = client.post(
            INTERNAL, headers=internal_headers, json={"screenshot_id": " "}
        )
    assert response.status_code == 400
    assert response.json()["detail"] == "screenshot_id is required"
    generate.assert_not_awaited()


def test_internal_generation_unexpected_error(client, internal_headers):
    with patch(
        "src.main.generate_capture_suggestions",
        AsyncMock(side_effect=RuntimeError("boom")),
    ):
        response = client.post(
            INTERNAL, headers=internal_headers, json={"screenshot_id": "s1"}
        )
    assert response.status_code == 502


def test_admin_retrieves_persisted_suggestions(client, admin_headers):
    with patch(
        "src.main.get_capture_suggestions",
        AsyncMock(return_value={"id": "s1", **DESIGN_RESULT}),
    ) as get:
        response = client.get(f"{SCREENSHOT}/suggestions", headers=admin_headers)
    assert response.status_code == 200
    assert response.json() == RESULT
    get.assert_awaited_once_with("s1")


def test_admin_retrieves_persisted_vision_error(client, admin_headers):
    failed = {
        **RESULT,
        "status": "failed",
        "suggestions": [],
        "error": "vision analysis failed: offline",
        "warnings": ["vision analysis failed: offline"],
    }
    with patch("src.main.get_capture_suggestions", AsyncMock(return_value=failed)):
        response = client.get(f"{SCREENSHOT}/suggestions", headers=admin_headers)
    assert response.status_code == 200
    assert response.json() == failed


def test_retrieval_requires_admin(client, non_admin_headers):
    with patch("src.main.get_capture_suggestions", AsyncMock()) as get:
        response = client.get(f"{SCREENSHOT}/suggestions", headers=non_admin_headers)
    assert response.status_code == 403
    get.assert_not_awaited()


@pytest.mark.parametrize(
    ("item", "status"), [(None, 404), (UpstreamError("offline"), 502)]
)
def test_retrieval_errors(client, admin_headers, item, status):
    with patch("src.main.get_capture_suggestions", AsyncMock(side_effect=[item])):
        response = client.get(f"{SCREENSHOT}/suggestions", headers=admin_headers)
    assert response.status_code == status


def test_manual_suggest_persists_without_changing_response(client, admin_headers):
    with patch(
        "src.main.generate_capture_suggestions", AsyncMock(return_value=RESULT)
    ) as generate:
        response = client.post(f"{SCREENSHOT}/suggest", headers=admin_headers)
    assert response.status_code == 200
    assert response.json() == DESIGN_RESULT
    generate.assert_awaited_once_with("s1")
