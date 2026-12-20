"""Profile label rules on Mnemosyne issue creation."""

import logging

import pytest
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


@pytest.mark.parametrize(
    ("labels", "message"),
    [
        (["Backend"], "story needs exactly one profile label"),
        (["profile:admin", "profile:vimalmenon"], "multiple profile labels"),
        (["profile:mobile"], "unknown profile 'mobile'"),
    ],
    ids=["missing-profile", "multiple-profiles", "unknown-profile"],
)
def test_create_rejects_invalid_profile_labels(client: TestClient, headers, caplog, labels, message):
    with caplog.at_level(logging.ERROR, logger="main"):
        response = create(client, headers, labels=labels)
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert message in detail
    assert ("main", logging.ERROR, f"create_issue profile label validation failed: {detail}") in (
        caplog.record_tuples
    )


def test_rejected_create_leaves_no_issue_behind(client: TestClient, headers):
    create(client, headers, labels=["profile:mobile"])
    listing = client.get("/api/v1/issues", headers=headers).json()
    assert listing["total"] == 0
