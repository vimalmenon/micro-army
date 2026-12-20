from contextlib import closing

import service
from config import settings
from db import get_connection, init_db
from fastapi.testclient import TestClient


def test_write_history_dedupes_identical_transitions(sqlite_db_path):
    init_db(sqlite_db_path)
    with closing(get_connection(sqlite_db_path)) as conn:
        conn.execute("INSERT INTO issues (id, title) VALUES ('COM-1', 'First')")
        for old_value, new_value in [
            ("Backlog", "In Progress"),
            ("Backlog", "In Progress"),
            ("In Progress", "Done"),
            (None, "Backlog"),
            (None, "Backlog"),
        ]:
            service._write_history(conn, "COM-1", "state", old_value, new_value, "elara")
        conn.commit()
        rows = conn.execute(
            "SELECT old_value, new_value FROM issue_history "
            "WHERE issue_id='COM-1' AND field='state' ORDER BY rowid"
        ).fetchall()

    assert [tuple(row) for row in rows] == [
        ("Backlog", "In Progress"),
        ("In Progress", "Done"),
        (None, "Backlog"),
    ]


def test_state_history_dedupes_repeated_transitions(sqlite_client: TestClient, headers):
    response = sqlite_client.post(
        "/api/v1/issues", json={"title": "First", "labels": ["profile:admin"]}, headers=headers
    )
    assert response.status_code == 201

    for state in ("In Progress", "Backlog", "In Progress"):
        response = sqlite_client.post(
            "/api/v1/issues/COM-1/state", json={"state": state}, headers=headers
        )
        assert response.status_code == 200
        assert response.json()["state"] == state

    query = (
        "SELECT old_value, new_value FROM issue_history "
        "WHERE issue_id='COM-1' AND field='state' ORDER BY rowid"
    )
    with closing(get_connection(settings.db_path)) as conn:
        before = conn.execute(query).fetchall()
        assert [tuple(row) for row in before] == [
            ("Backlog", "In Progress"),
            ("In Progress", "Backlog"),
        ]

        assert service.update_state("COM-1", "In Progress")["state"] == "In Progress"
        assert conn.execute(query).fetchall() == before
