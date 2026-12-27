"""Tests for the UX visual review API endpoint (COM-5).

Covers:
- Endpoint accepts correct payload
- Authentication required
- Rate limiting (max 10 reviews/hour per story)
- Async processing (returns review_id immediately with status='processing')
- Error handling (missing images, API failures, invalid inputs)
- Storage in story.ux_reviews field
- Structured prompt to vision model
"""

import time
from unittest.mock import MagicMock, patch

import pytest


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _create_story(api, headers):
    """Create a story and return its identifier."""
    response = api.post(
        "/api/v1/issues",
        json={"title": "UX review test story", "labels": ["profile:admin"]},
        headers=headers,
    )
    assert response.status_code == 201
    return response.json()["identifier"]


def _mock_s3_images(image_keys):
    """Return a mock for utils.s3_images.get_image_base64."""
    def _get_base64(key, bucket):
        if key not in image_keys:
            raise KeyError(f"S3 key not found: {key}")
        # Return a small valid PNG-like base64
        return "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwADhQGAWjR9awAAAABJRU5ErkJggg=="
    return _get_base64


def _mock_vision_response():
    """Return a mock vision API response."""
    return {
        "design_pattern_consistency": "Patterns are consistent across screens",
        "color_palette": "Primary color usage is appropriate",
        "typography": "Font sizes are readable",
        "spacing": "Spacing is uniform",
        "accessibility": "Contrast ratios meet WCAG AA",
        "overall_score": 82,
        "recommendations": ["Consider adding more whitespace", "Improve button contrast"],
    }


# ---------------------------------------------------------------------------
# Authentication tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("fixture_name", ["client", "sqlite_client"])
def test_ux_review_requires_authentication(request, fixture_name):
    """Unauthenticated requests should fail with 401."""
    api = request.getfixturevalue(fixture_name)
    identifier = _create_story(api, {"X-API-Key": "test-api-key"})

    # No auth header
    response = api.post(
        f"/api/v1/stories/{identifier}/ux-review",
        json={"image_keys": ["img1.png"]},
    )
    assert response.status_code == 401


@pytest.mark.parametrize("fixture_name", ["client", "sqlite_client"])
def test_ux_review_rejects_invalid_api_key(request, fixture_name):
    """Invalid API key should fail with 401."""
    api = request.getfixturevalue(fixture_name)
    identifier = _create_story(api, {"X-API-Key": "test-api-key"})

    response = api.post(
        f"/api/v1/stories/{identifier}/ux-review",
        json={"image_keys": ["img1.png"]},
        headers={"X-API-Key": "wrong-key"},
    )
    assert response.status_code == 401


# ---------------------------------------------------------------------------
# Input validation tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("fixture_name", ["client", "sqlite_client"])
def test_ux_review_accepts_valid_payload(request, fixture_name, headers):
    """Endpoint should accept image_keys, review_type, context."""
    api = request.getfixturevalue(fixture_name)
    identifier = _create_story(api, headers)

    with patch("utils.s3_images.get_image_base64", side_effect=_mock_s3_images(["img1.png"])):
        with patch("utils.vision.call_vision_model", return_value=_mock_vision_response()):
            response = api.post(
                f"/api/v1/stories/{identifier}/ux-review",
                json={
                    "image_keys": ["img1.png"],
                    "review_type": "visual",
                    "context": "Homepage redesign",
                },
                headers=headers,
            )

    assert response.status_code == 202
    data = response.json()
    assert "review_id" in data
    assert data["status"] == "processing"


@pytest.mark.parametrize("fixture_name", ["client", "sqlite_client"])
def test_ux_review_requires_image_keys(request, fixture_name, headers):
    """Missing image_keys should return 422."""
    api = request.getfixturevalue(fixture_name)
    identifier = _create_story(api, headers)

    response = api.post(
        f"/api/v1/stories/{identifier}/ux-review",
        json={"review_type": "visual"},
        headers=headers,
    )
    assert response.status_code == 422


@pytest.mark.parametrize("fixture_name", ["client", "sqlite_client"])
def test_ux_review_rejects_empty_image_keys(request, fixture_name, headers):
    """Empty image_keys list should return 422."""
    api = request.getfixturevalue(fixture_name)
    identifier = _create_story(api, headers)

    response = api.post(
        f"/api/v1/stories/{identifier}/ux-review",
        json={"image_keys": []},
        headers=headers,
    )
    assert response.status_code == 422


@pytest.mark.parametrize("fixture_name", ["client", "sqlite_client"])
def test_ux_review_rejects_unsupported_format(request, fixture_name, headers):
    """Unsupported image format should return 400."""
    api = request.getfixturevalue(fixture_name)
    identifier = _create_story(api, headers)

    response = api.post(
        f"/api/v1/stories/{identifier}/ux-review",
        json={"image_keys": ["document.pdf"]},
        headers=headers,
    )
    assert response.status_code == 400


@pytest.mark.parametrize("fixture_name", ["client", "sqlite_client"])
def test_ux_review_returns_404_for_missing_story(request, fixture_name, headers):
    """Non-existent story should return 404."""
    api = request.getfixturevalue(fixture_name)

    response = api.post(
        "/api/v1/stories/COM-99999/ux-review",
        json={"image_keys": ["img1.png"]},
        headers=headers,
    )
    assert response.status_code == 404


# ---------------------------------------------------------------------------
# Async processing tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("fixture_name", ["client", "sqlite_client"])
def test_ux_review_returns_review_id_immediately(request, fixture_name, headers):
    """Endpoint should return review_id and status='processing' immediately."""
    api = request.getfixturevalue(fixture_name)
    identifier = _create_story(api, headers)

    with patch("utils.s3_images.get_image_base64", side_effect=_mock_s3_images(["img1.png"])):
        with patch("utils.vision.call_vision_model", return_value=_mock_vision_response()):
            response = api.post(
                f"/api/v1/stories/{identifier}/ux-review",
                json={"image_keys": ["img1.png"]},
                headers=headers,
            )

    assert response.status_code == 202
    data = response.json()
    assert "review_id" in data
    assert data["status"] == "processing"
    assert data["review_id"].startswith("uxr-")


@pytest.mark.parametrize("fixture_name", ["client", "sqlite_client"])
def test_ux_review_poll_for_results(request, fixture_name, headers):
    """After processing, polling should return completed status with results."""
    api = request.getfixturevalue(fixture_name)
    identifier = _create_story(api, headers)

    with patch("utils.s3_images.get_image_base64", side_effect=_mock_s3_images(["img1.png"])):
        with patch("utils.vision.call_vision_model", return_value=_mock_vision_response()):
            submit = api.post(
                f"/api/v1/stories/{identifier}/ux-review",
                json={"image_keys": ["img1.png"]},
                headers=headers,
            )

    assert submit.status_code == 202
    review_id = submit.json()["review_id"]

    # Give background task time to complete
    time.sleep(0.2)

    # Poll for results
    poll = api.get(
        f"/api/v1/stories/{identifier}/ux-review/{review_id}",
        headers=headers,
    )
    assert poll.status_code == 200
    data = poll.json()
    assert data["status"] == "completed"
    assert "results" in data
    assert data["results"]["overall_score"] == 82


# ---------------------------------------------------------------------------
# Storage tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("fixture_name", ["client", "sqlite_client"])
def test_ux_review_stored_in_story(request, fixture_name, headers):
    """Completed review should be stored in story.ux_reviews."""
    api = request.getfixturevalue(fixture_name)
    identifier = _create_story(api, headers)

    with patch("utils.s3_images.get_image_base64", side_effect=_mock_s3_images(["img1.png"])):
        with patch("utils.vision.call_vision_model", return_value=_mock_vision_response()):
            submit = api.post(
                f"/api/v1/stories/{identifier}/ux-review",
                json={"image_keys": ["img1.png"]},
                headers=headers,
            )

    review_id = submit.json()["review_id"]
    time.sleep(0.2)

    # Check story has the review
    detail = api.get(f"/api/v1/issues/{identifier}", headers=headers)
    assert detail.status_code == 200
    ux_reviews = detail.json()["ux_reviews"]
    assert len(ux_reviews) >= 1
    stored = next(r for r in ux_reviews if r["review_id"] == review_id)
    assert stored["status"] == "completed"
    assert stored["results"]["overall_score"] == 82


# ---------------------------------------------------------------------------
# Rate limiting tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("fixture_name", ["client", "sqlite_client"])
def test_ux_review_rate_limit(request, fixture_name, headers):
    """11th request within an hour should fail with 429."""
    api = request.getfixturevalue(fixture_name)
    identifier = _create_story(api, headers)

    with patch("utils.s3_images.get_image_base64", side_effect=_mock_s3_images(["img1.png"])):
        with patch("utils.vision.call_vision_model", return_value=_mock_vision_response()):
            # Submit 10 reviews (should all succeed)
            for i in range(10):
                response = api.post(
                    f"/api/v1/stories/{identifier}/ux-review",
                    json={"image_keys": ["img1.png"]},
                    headers=headers,
                )
                assert response.status_code == 202, f"Request {i+1} failed"

            # 11th should be rate-limited
            response = api.post(
                f"/api/v1/stories/{identifier}/ux-review",
                json={"image_keys": ["img1.png"]},
                headers=headers,
            )
            assert response.status_code == 429


@pytest.mark.parametrize("fixture_name", ["client", "sqlite_client"])
def test_ux_review_rate_limit_per_story(request, fixture_name, headers):
    """Rate limit is per-story, not global."""
    api = request.getfixturevalue(fixture_name)
    id1 = _create_story(api, headers)
    id2 = _create_story(api, headers)

    with patch("utils.s3_images.get_image_base64", side_effect=_mock_s3_images(["img1.png"])):
        with patch("utils.vision.call_vision_model", return_value=_mock_vision_response()):
            # 10 reviews for story 1
            for _ in range(10):
                api.post(
                    f"/api/v1/stories/{id1}/ux-review",
                    json={"image_keys": ["img1.png"]},
                    headers=headers,
                )

            # Story 2 should still accept requests
            response = api.post(
                f"/api/v1/stories/{id2}/ux-review",
                json={"image_keys": ["img1.png"]},
                headers=headers,
            )
            assert response.status_code == 202


# ---------------------------------------------------------------------------
# Error handling tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("fixture_name", ["client", "sqlite_client"])
def test_ux_review_handles_missing_s3_image(request, fixture_name, headers):
    """Missing S3 image should return 400."""
    api = request.getfixturevalue(fixture_name)
    identifier = _create_story(api, headers)

    def _raise_key_error(key, bucket):
        raise KeyError(f"S3 key not found: {key}")

    with patch("utils.s3_images.get_image_base64", side_effect=_raise_key_error):
        response = api.post(
            f"/api/v1/stories/{identifier}/ux-review",
            json={"image_keys": ["missing.png"]},
            headers=headers,
        )

    assert response.status_code == 400
    assert "not found" in response.json()["detail"].lower()


@pytest.mark.parametrize("fixture_name", ["client", "sqlite_client"])
def test_ux_review_handles_vision_api_failure(request, fixture_name, headers):
    """Vision API failure should mark review as failed, not crash."""
    api = request.getfixturevalue(fixture_name)
    identifier = _create_story(api, headers)

    with patch("utils.s3_images.get_image_base64", side_effect=_mock_s3_images(["img1.png"])):
        with patch("utils.vision.call_vision_model", side_effect=RuntimeError("API timeout")):
            response = api.post(
                f"/api/v1/stories/{identifier}/ux-review",
                json={"image_keys": ["img1.png"]},
                headers=headers,
            )

    assert response.status_code == 202
    review_id = response.json()["review_id"]
    time.sleep(0.2)

    # Poll should show failed status
    poll = api.get(
        f"/api/v1/stories/{identifier}/ux-review/{review_id}",
        headers=headers,
    )
    assert poll.status_code == 200
    assert poll.json()["status"] == "failed"


# ---------------------------------------------------------------------------
# Structured prompt tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("fixture_name", ["client", "sqlite_client"])
def test_ux_review_structured_prompt(request, fixture_name, headers):
    """Vision model should receive structured prompt with expected fields."""
    api = request.getfixturevalue(fixture_name)
    identifier = _create_story(api, headers)

    captured_calls = []

    def _capture_call(images, prompt):
        captured_calls.append({"images": images, "prompt": prompt})
        return _mock_vision_response()

    with patch("utils.s3_images.get_image_base64", side_effect=_mock_s3_images(["img1.png"])):
        with patch("utils.vision.call_vision_model", side_effect=_capture_call):
            api.post(
                f"/api/v1/stories/{identifier}/ux-review",
                json={"image_keys": ["img1.png"], "context": "Test context"},
                headers=headers,
            )

    time.sleep(0.2)
    assert len(captured_calls) == 1
    prompt = captured_calls[0]["prompt"]
    # Verify prompt asks for expected fields
    assert "design_pattern_consistency" in prompt
    assert "color_palette" in prompt
    assert "typography" in prompt
    assert "spacing" in prompt
    assert "accessibility" in prompt
    assert "overall_score" in prompt
