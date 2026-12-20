"""Profile label rules on Mnemosyne issue creation (COM-2213)."""

from fastapi.testclient import TestClient


def create(client: TestClient, headers, **extra):
    return client.post(
        "/api/v1/issues",
        json={"title": "Profile story", "description": "d", **extra},
        headers=headers,
    )


def test_create_stores_the_profile_label(client: TestClient, headers):
    response = create(client, headers, labels=["profile:admin", "Backend"])
    assert response.status_code == 201

    issue = client.get(f"/api/v1/issues/{response.json()['identifier']}", headers=headers).json()
    assert set(issue["labels"]) == {"profile:admin", "Backend"}


def test_create_without_profile_label_is_allowed_for_non_story_creates(client: TestClient, headers):
    response = create(client, headers, labels=["Backend"])
    assert response.status_code == 201


def test_create_with_two_profile_labels_is_rejected(client: TestClient, headers):
    response = create(client, headers, labels=["profile:admin", "profile:vimalmenon"])
    assert response.status_code == 422
    assert "multiple profile labels" in response.json()["detail"]


def test_create_with_an_unknown_profile_is_rejected(client: TestClient, headers):
    response = create(client, headers, labels=["profile:mobile"])
    assert response.status_code == 422
    assert "unknown profile 'mobile'" in response.json()["detail"]


def test_rejected_create_leaves_no_issue_behind(client: TestClient, headers):
    create(client, headers, labels=["profile:mobile"])
    listing = client.get("/api/v1/issues", headers=headers).json()
    assert listing["total"] == 0
