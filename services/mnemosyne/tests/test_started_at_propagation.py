from contextlib import closing

from db import get_connection


def _create_parent_and_child(client, headers):
    response = client.post("/api/v1/issues", json={"title": "Parent"}, headers=headers)
    assert response.status_code == 201
    response = client.post(
        "/api/v1/issues",
        json={"title": "Child", "parent_id": "COM-1"},
        headers=headers,
    )
    assert response.status_code == 201


def test_child_in_progress_sets_parent_started_at(client, headers):
    _create_parent_and_child(client, headers)

    response = client.post(
        "/api/v1/issues/COM-2/state", json={"state": "In Progress"}, headers=headers
    )
    assert response.status_code == 200

    parent = client.get("/api/v1/issues/COM-1", headers=headers)
    child = client.get("/api/v1/issues/COM-2", headers=headers)
    assert parent.status_code == child.status_code == 200
    assert parent.json()["started_at"] is not None
    assert parent.json()["started_at"] == child.json()["started_at"]


def test_parent_started_at_not_overwritten(client, headers):
    _create_parent_and_child(client, headers)

    response = client.post(
        "/api/v1/issues/COM-1/state", json={"state": "In Progress"}, headers=headers
    )
    assert response.status_code == 200
    parent = client.get("/api/v1/issues/COM-1", headers=headers)
    assert parent.status_code == 200
    started_at = parent.json()["started_at"]
    assert started_at is not None

    response = client.post(
        "/api/v1/issues/COM-2/state", json={"state": "In Progress"}, headers=headers
    )
    assert response.status_code == 200

    parent = client.get("/api/v1/issues/COM-1", headers=headers)
    assert parent.status_code == 200
    assert parent.json()["started_at"] == started_at


def test_terminal_transition_derives_own_started_at_from_children(client, headers):
    issues = [
        {
            "identifier": "COM-100",
            "title": "Parent",
            "state": "Backlog",
            "started_at": None,
        },
        {
            "identifier": "COM-102",
            "title": "Later child",
            "state": "In Progress",
            "started_at": "2025-01-03T10:00:00Z",
            "parent_id": "COM-100",
        },
        {
            "identifier": "COM-101",
            "title": "Earlier child",
            "state": "In Progress",
            "started_at": "2025-01-02T10:00:00Z",
            "parent_id": "COM-100",
        },
    ]
    response = client.post(
        "/api/v1/issues/import", json={"issues": issues}, headers=headers
    )
    assert response.status_code == 200

    response = client.post(
        "/api/v1/issues/COM-100/state", json={"state": "Canceled"}, headers=headers
    )
    assert response.status_code == 200

    parent = client.get("/api/v1/issues/COM-100", headers=headers)
    assert parent.status_code == 200
    assert parent.json()["started_at"] == "2025-01-02T10:00:00Z"


def test_propagation_does_not_write_duplicate_history(client, headers, db_path):
    _create_parent_and_child(client, headers)

    response = client.post(
        "/api/v1/issues/COM-2/state", json={"state": "In Progress"}, headers=headers
    )
    assert response.status_code == 200

    with closing(get_connection(db_path)) as conn:
        rows = conn.execute(
            "SELECT 1 FROM issue_history WHERE issue_id=? AND field='started_at'",
            ("COM-1",),
        ).fetchall()
    assert len(rows) == 0


def test_child_in_review_sets_parent_started_at(client, headers):
    _create_parent_and_child(client, headers)

    child = client.post(
        "/api/v1/issues/COM-2/state", json={"state": "In Review"}, headers=headers
    )
    assert child.status_code == 200

    parent = client.get("/api/v1/issues/COM-1", headers=headers)
    assert parent.status_code == 200
    assert parent.json()["started_at"] is not None
    assert parent.json()["started_at"] == child.json()["started_at"]


def test_child_without_parent_transition_does_not_raise(client, headers):
    response = client.post("/api/v1/issues", json={"title": "Orphan"}, headers=headers)
    assert response.status_code == 201

    response = client.post(
        "/api/v1/issues/COM-1/state", json={"state": "In Progress"}, headers=headers
    )
    assert response.status_code == 200
    assert response.json()["started_at"] is not None
