from contextlib import closing

from db import get_connection


def test_review_starts_issue_records_history_and_can_complete(
    sqlite_client, headers, sqlite_db_path
):
    issues = "/api/v1/issues"
    assert (
        sqlite_client.post(
            issues, json={"title": "Review me", "labels": ["profile:admin"]}, headers=headers
        ).status_code
        == 201
    )
    assert (
        sqlite_client.post(
            issues, json={"title": "Other issue", "labels": ["profile:admin"]}, headers=headers
        ).status_code
        == 201
    )

    url = f"{issues}/COM-1/state"
    response = sqlite_client.post(url, json={"state": "In Review"}, headers=headers)
    assert response.status_code == 200
    review = response.json()
    assert review["state"] == "In Review"
    assert review["started_at"]
    assert review["completed_at"] is None

    response = sqlite_client.post(url, json={"state": "Not a state"}, headers=headers)
    assert response.status_code == 400
    assert response.json()["detail"] == "invalid state 'Not a state'"

    response = sqlite_client.get(issues, params={"state": "In Review"}, headers=headers)
    assert response.status_code == 200
    assert response.json()["total"] == 1
    assert [item["identifier"] for item in response.json()["items"]] == ["COM-1"]

    response = sqlite_client.post(url, json={"state": "Done"}, headers=headers)
    assert response.status_code == 422
    assert response.json()["detail"] == "QA sign-off (pass) is required before Done"

    response = sqlite_client.post(
        f"{issues}/COM-1/qa-review",
        json={
            "verdict": "pass",
            "evidence": ["https://ci.example.com/42"],
            "submission_token": review["qa_submission_token"],
        },
        headers={**headers, "X-QA-API-Key": "test-qa-key"},
    )
    assert response.status_code == 200
    response = sqlite_client.post(url, json={"state": "Done"}, headers=headers)
    assert response.status_code == 200
    done = response.json()
    assert done["state"] == "Done"
    assert done["started_at"] == review["started_at"]
    assert done["completed_at"]

    with closing(get_connection(sqlite_db_path)) as conn:
        rows = conn.execute(
            "SELECT old_value, new_value, actor FROM issue_history "
            "WHERE issue_id='COM-1' AND field='state' ORDER BY rowid"
        ).fetchall()
    assert [tuple(row) for row in rows] == [
        ("Backlog", "In Review", "elara"),
        ("In Review", "Done", "elara"),
    ]
