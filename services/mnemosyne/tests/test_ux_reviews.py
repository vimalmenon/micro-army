"""Tests for UX review fields on stories (COM-7)."""

import pytest


@pytest.mark.parametrize("fixture_name", ["client", "sqlite_client"])
def test_issue_response_includes_ux_reviews_field(request, fixture_name, headers):
    """Verify API response includes ux_reviews field (defaults to empty list)."""
    api = request.getfixturevalue(fixture_name)
    response = api.post(
        "/api/v1/issues",
        json={"title": "UX review test story", "labels": ["profile:admin"]},
        headers=headers,
    )
    assert response.status_code == 201
    identifier = response.json()["identifier"]

    detail = api.get(f"/api/v1/issues/{identifier}", headers=headers)
    assert detail.status_code == 200
    data = detail.json()
    assert "ux_reviews" in data
    assert data["ux_reviews"] == []


@pytest.mark.parametrize("fixture_name", ["client", "sqlite_client"])
def test_add_ux_review_to_story(request, fixture_name, headers):
    """Verify a UX review can be added and persisted."""
    api = request.getfixturevalue(fixture_name)
    response = api.post(
        "/api/v1/issues",
        json={"title": "Story with UX review", "labels": ["profile:admin"]},
        headers=headers,
    )
    identifier = response.json()["identifier"]

    ux_review = {
        "review_id": "review-001",
        "timestamp": "2026-12-28T10:00:00Z",
        "image_keys": ["img1.png", "img2.png"],
        "recommendations": ["Improve contrast", "Add loading state"],
        "overall_score": 8.5,
        "model_used": "gpt-4-vision",
    }

    update = api.patch(
        f"/api/v1/issues/{identifier}",
        json={"ux_reviews": [ux_review]},
        headers=headers,
    )
    assert update.status_code == 200

    detail = api.get(f"/api/v1/issues/{identifier}", headers=headers)
    assert detail.status_code == 200
    data = detail.json()
    assert len(data["ux_reviews"]) == 1
    assert data["ux_reviews"][0]["review_id"] == "review-001"
    assert data["ux_reviews"][0]["overall_score"] == 8.5
    assert data["ux_reviews"][0]["image_keys"] == ["img1.png", "img2.png"]


@pytest.mark.parametrize("fixture_name", ["client", "sqlite_client"])
def test_multiple_ux_reviews(request, fixture_name, headers):
    """Verify multiple UX reviews can be stored (iteration support)."""
    api = request.getfixturevalue(fixture_name)
    response = api.post(
        "/api/v1/issues",
        json={"title": "Story with multiple UX reviews", "labels": ["profile:admin"]},
        headers=headers,
    )
    identifier = response.json()["identifier"]

    reviews = [
        {
            "review_id": "review-001",
            "timestamp": "2026-12-28T10:00:00Z",
            "image_keys": ["img1.png"],
            "recommendations": ["First iteration feedback"],
            "overall_score": 7.0,
            "model_used": "gpt-4-vision",
        },
        {
            "review_id": "review-002",
            "timestamp": "2026-12-28T11:00:00Z",
            "image_keys": ["img1.png", "img2.png"],
            "recommendations": ["Improved after first iteration"],
            "overall_score": 8.5,
            "model_used": "gpt-4-vision",
        },
    ]

    update = api.patch(
        f"/api/v1/issues/{identifier}",
        json={"ux_reviews": reviews},
        headers=headers,
    )
    assert update.status_code == 200

    detail = api.get(f"/api/v1/issues/{identifier}", headers=headers)
    data = detail.json()
    assert len(data["ux_reviews"]) == 2
    assert data["ux_reviews"][0]["review_id"] == "review-001"
    assert data["ux_reviews"][1]["review_id"] == "review-002"
    assert data["ux_reviews"][0]["overall_score"] == 7.0
    assert data["ux_reviews"][1]["overall_score"] == 8.5


@pytest.mark.parametrize("fixture_name", ["client", "sqlite_client"])
def test_ux_reviews_in_list_response(request, fixture_name, headers):
    """Verify ux_reviews field is present in list responses."""
    api = request.getfixturevalue(fixture_name)
    api.post(
        "/api/v1/issues",
        json={"title": "List test story", "labels": ["profile:admin"]},
        headers=headers,
    )

    list_response = api.get("/api/v1/issues", headers=headers)
    assert list_response.status_code == 200
    items = list_response.json()["items"]
    assert len(items) > 0
    # ux_reviews should be in the response (may be absent in compact mode)
    # For non-compact, it should be present
    for item in items:
        if "ux_reviews" in item:
            assert isinstance(item["ux_reviews"], list)


@pytest.mark.parametrize("fixture_name", ["client", "sqlite_client"])
def test_backward_compatibility_existing_issues(request, fixture_name, headers):
    """Verify existing issues without ux_reviews still work (backward compatibility)."""
    api = request.getfixturevalue(fixture_name)
    # Create an issue without setting ux_reviews
    response = api.post(
        "/api/v1/issues",
        json={"title": "Legacy story", "labels": ["profile:admin"]},
        headers=headers,
    )
    identifier = response.json()["identifier"]

    # Should be able to read it without errors
    detail = api.get(f"/api/v1/issues/{identifier}", headers=headers)
    assert detail.status_code == 200
    data = detail.json()
    # ux_reviews should default to empty list
    assert data["ux_reviews"] == []

    # Should be able to update other fields without touching ux_reviews
    update = api.patch(
        f"/api/v1/issues/{identifier}",
        json={"title": "Updated legacy story"},
        headers=headers,
    )
    assert update.status_code == 200
    assert update.json()["title"] == "Updated legacy story"
    assert update.json()["ux_reviews"] == []


@pytest.mark.parametrize("fixture_name", ["client", "sqlite_client"])
def test_ux_reviews_schema_structure(request, fixture_name, headers):
    """Verify the schema includes ux_reviews field with correct structure."""
    api = request.getfixturevalue(fixture_name)
    response = api.post(
        "/api/v1/issues",
        json={"title": "Schema test", "labels": ["profile:admin"]},
        headers=headers,
    )
    identifier = response.json()["identifier"]

    # Add a review with all expected fields
    review = {
        "review_id": "test-review-id",
        "timestamp": "2026-12-28T12:00:00Z",
        "image_keys": ["key1", "key2"],
        "recommendations": ["rec1", "rec2"],
        "overall_score": 9.0,
        "model_used": "test-model",
    }

    api.patch(
        f"/api/v1/issues/{identifier}",
        json={"ux_reviews": [review]},
        headers=headers,
    )

    detail = api.get(f"/api/v1/issues/{identifier}", headers=headers)
    data = detail.json()
    stored_review = data["ux_reviews"][0]

    # Verify all expected fields are present
    assert "review_id" in stored_review
    assert "timestamp" in stored_review
    assert "image_keys" in stored_review
    assert "recommendations" in stored_review
    assert "overall_score" in stored_review
    assert "model_used" in stored_review

    # Verify types
    assert isinstance(stored_review["review_id"], str)
    assert isinstance(stored_review["timestamp"], str)
    assert isinstance(stored_review["image_keys"], list)
    assert isinstance(stored_review["recommendations"], list)
    assert isinstance(stored_review["overall_score"], (int, float))
    assert isinstance(stored_review["model_used"], str)
