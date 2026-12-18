import logging
import sqlite3
from contextlib import closing

import pytest
import service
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


def _import_parent_with_child_timestamps(client, headers, parent_start, child_starts):
    issues = [
        {
            "identifier": "COM-100",
            "title": "Parent",
            "state": "Backlog",
            "started_at": parent_start,
        },
        *(
            {
                "identifier": f"COM-{number}",
                "title": f"Child {number}",
                "state": "Backlog" if started_at is None else "In Progress",
                "started_at": started_at,
                "parent_id": "COM-100",
            }
            for number, started_at in enumerate(child_starts, start=101)
        ),
    ]
    response = client.post(
        "/api/v1/issues/import", json={"issues": issues}, headers=headers
    )
    assert response.status_code == 200


@pytest.mark.parametrize(
    ("parent_start", "child_starts", "expected_start"),
    [
        (
            "2025-01-01T09:00:00Z",
            ["2024-12-31T09:00:00Z"],
            "2025-01-01T09:00:00Z",
        ),
        (None, [None, None], None),
        (
            None,
            [None, "2025-02-02T00:00:00Z", "2025-01-01T00:00:00Z"],
            "2025-01-01T00:00:00Z",
        ),
    ],
    ids=["preserves-existing-start", "all-null-children", "mixed-child-starts"],
)
def test_terminal_transition_with_children(
    client, headers, parent_start, child_starts, expected_start
):
    _import_parent_with_child_timestamps(client, headers, parent_start, child_starts)

    response = client.post(
        "/api/v1/issues/COM-100/state", json={"state": "Canceled"}, headers=headers
    )
    assert response.status_code == 200
    parent = client.get("/api/v1/issues/COM-100", headers=headers)
    assert parent.status_code == 200
    assert parent.json()["state"] == "Canceled"
    assert parent.json()["started_at"] == expected_start


def test_terminal_transition_without_children_leaves_started_at_null(client, headers):
    response = client.post("/api/v1/issues", json={"title": "Issue"}, headers=headers)
    assert response.status_code == 201

    response = client.post(
        "/api/v1/issues/COM-1/state", json={"state": "Canceled"}, headers=headers
    )
    assert response.status_code == 200
    issue = client.get("/api/v1/issues/COM-1", headers=headers)
    assert issue.status_code == 200
    assert issue.json()["state"] == "Canceled"
    assert issue.json()["started_at"] is None


def test_terminal_transition_logs_child_started_at_store_failure(
    client, headers, monkeypatch, caplog
):
    child_start = "2025-01-02T10:00:00Z"
    _import_parent_with_child_timestamps(client, headers, None, [child_start])
    writes = []

    def fail_write(conn, identifier, value):
        state = conn.execute(
            "SELECT state FROM issues WHERE id=?", (identifier,)
        ).fetchone()["state"]
        writes.append((identifier, value, state))
        raise RuntimeError("simulated store failure")

    monkeypatch.setattr(service, "_set_started_at_if_null", fail_write)
    with caplog.at_level(logging.ERROR, logger=service.__name__):
        response = client.post(
            "/api/v1/issues/COM-100/state", json={"state": "Canceled"}, headers=headers
        )

    assert response.status_code == 200
    assert writes == [("COM-100", child_start, "Canceled")]
    parent = client.get("/api/v1/issues/COM-100", headers=headers)
    assert parent.status_code == 200
    assert parent.json()["state"] == "Canceled"
    assert parent.json()["started_at"] is None
    assert any(
        record.levelno == logging.ERROR
        and "Failed to derive terminal started_at for COM-100" in record.getMessage()
        for record in caplog.records
    )
    assert "simulated store failure" in caplog.text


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

    response = client.post(
        "/api/v1/issues/COM-2/state", json={"state": "In Review"}, headers=headers
    )
    assert response.status_code == 200, response.text

    parent = client.get("/api/v1/issues/COM-1", headers=headers)
    child = client.get("/api/v1/issues/COM-2", headers=headers)
    assert parent.status_code == child.status_code == 200
    assert parent.json()["started_at"] is not None
    assert parent.json()["started_at"] == child.json()["started_at"]


def test_helper_writes_parent_started_at_only_when_null(client, headers, db_path):
    _create_parent_and_child(client, headers)

    import service

    service._propagate_parent_started_at(
        {"identifier": "COM-2", "parent_id": "COM-1"}, "2025-02-01T00:00:00Z"
    )

    with closing(get_connection(db_path)) as conn:
        row = conn.execute("SELECT started_at FROM issues WHERE id='COM-1'").fetchone()
    assert row["started_at"] == "2025-02-01T00:00:00Z"


def test_helper_never_overwrites_non_null_parent_started_at(client, headers, db_path):
    issues = [
        {
            "identifier": "COM-100",
            "title": "Parent",
            "state": "Backlog",
            "started_at": "2025-01-01T00:00:00Z",
        },
        {
            "identifier": "COM-101",
            "title": "Child",
            "state": "Backlog",
            "started_at": None,
            "parent_id": "COM-100",
        },
    ]
    response = client.post(
        "/api/v1/issues/import", json={"issues": issues}, headers=headers
    )
    assert response.status_code == 200

    import service

    service._propagate_parent_started_at(
        {"identifier": "COM-101", "parent_id": "COM-100"}, "2025-02-01T00:00:00Z"
    )

    with closing(get_connection(db_path)) as conn:
        row = conn.execute(
            "SELECT started_at FROM issues WHERE id='COM-100'"
        ).fetchone()
    assert row["started_at"] == "2025-01-01T00:00:00Z"


def test_helper_does_not_call_update_state_recursively(client, headers, monkeypatch):
    _create_parent_and_child(client, headers)

    import service

    def fail_update_state(*args, **kwargs):
        raise AssertionError("update_state must not be re-entered")

    monkeypatch.setattr(service, "update_state", fail_update_state)
    service._propagate_parent_started_at(
        {"identifier": "COM-2", "parent_id": "COM-1"}, "2025-02-01T00:00:00Z"
    )

    parent = client.get("/api/v1/issues/COM-1", headers=headers).json()
    assert parent["started_at"] == "2025-02-01T00:00:00Z"


def test_helper_logs_missing_parent_and_does_not_raise(client, caplog):
    import service

    with caplog.at_level(logging.INFO, logger="service"):
        service._propagate_parent_started_at(
            {"identifier": "COM-9", "parent_id": "COM-404"}, "2025-02-01T00:00:00Z"
        )

    assert any("COM-404" in record.getMessage() for record in caplog.records)


def test_helper_logs_no_parent_and_does_not_raise(client, caplog):
    import service

    with caplog.at_level(logging.INFO, logger="service"):
        service._propagate_parent_started_at(
            {"identifier": "COM-9", "parent_id": None}, "2025-02-01T00:00:00Z"
        )

    assert any("COM-9" in record.getMessage() for record in caplog.records)


def test_helper_store_failure_logs_error_and_does_not_raise(
    client, caplog, monkeypatch
):
    import service

    def boom(*args, **kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(service, "get_connection", boom)
    with caplog.at_level(logging.ERROR, logger="service"):
        service._propagate_parent_started_at(
            {"identifier": "COM-2", "parent_id": "COM-1"}, "2025-02-01T00:00:00Z"
        )

    assert any(record.levelno >= logging.ERROR for record in caplog.records)


def test_update_state_persists_child_when_parent_propagation_fails_soft(
    client, headers, db_path, caplog
):
    _create_parent_and_child(client, headers)
    with closing(get_connection(db_path)) as conn:
        conn.execute("""
            CREATE TRIGGER fail_parent_started_at
            BEFORE UPDATE OF started_at ON issues
            WHEN NEW.id = 'COM-1'
            BEGIN
                SELECT RAISE(ABORT, 'forced parent started_at failure');
            END
            """)
        conn.commit()

    with caplog.at_level(logging.ERROR, logger="service"):
        response = client.post(
            "/api/v1/issues/COM-2/state", json={"state": "In Progress"}, headers=headers
        )

    assert response.status_code == 200
    child = client.get("/api/v1/issues/COM-2", headers=headers).json()
    parent = client.get("/api/v1/issues/COM-1", headers=headers).json()
    assert child["state"] == "In Progress"
    assert child["started_at"] is not None
    assert parent["started_at"] is None
    assert any(record.levelno >= logging.ERROR for record in caplog.records)
