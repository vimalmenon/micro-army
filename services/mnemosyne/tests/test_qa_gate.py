from contextlib import closing
from datetime import datetime

import pytest
from db import get_connection, init_schema

ISSUES = "/api/v1/issues"
ISSUE = f"{ISSUES}/COM-1"
QA_URL = f"{ISSUE}/qa-review"
STATE_URL = f"{ISSUE}/state"
ACTIVITY_URL = f"{ISSUE}/activity"
EVIDENCE = "https://ci.example.com/runs/42"
EMPTY_REVIEW = {
    "qa_verdict": None,
    "qa_findings": "",
    "qa_evidence": [],
    "qa_reviewed_at": None,
    "qa_reviewer": None,
}


@pytest.fixture
def issue(client, headers):
    _create_issue(client, headers)


@pytest.fixture
def sqlite_issue(sqlite_client, headers):
    _create_issue(sqlite_client, headers)


def _create_issue(client, headers):
    assert (
        client.post(
            ISSUES, json={"title": "QA gate", "labels": ["profile:admin"]}, headers=headers
        ).status_code
        == 201
    )


def _move(client, headers, state):
    return client.post(STATE_URL, json={"state": state}, headers=headers)


def _review(client, headers, verdict="pass", **fields):
    if "submission_token" not in fields:
        story = client.get(ISSUE, headers=headers).json()
        fields["submission_token"] = story.get("qa_submission_token") or "missing"
    return client.post(
        QA_URL,
        json={"verdict": verdict, **fields},
        headers={**headers, "X-QA-API-Key": "test-qa-key"},
    )


def _history(sqlite_db_path):
    with closing(get_connection(sqlite_db_path)) as conn:
        rows = conn.execute(
            "SELECT field, old_value, new_value, actor FROM issue_history "
            "WHERE issue_id='COM-1' ORDER BY rowid"
        ).fetchall()
    return [tuple(row) for row in rows]


@pytest.mark.parametrize("state", ["Backlog", "In Progress", "In Review"])
def test_direct_done_requires_qa(sqlite_client, headers, sqlite_issue, sqlite_db_path, state):
    assert _move(sqlite_client, headers, state).status_code == 200
    before = sqlite_client.get(ISSUE, headers=headers).json()
    history = _history(sqlite_db_path)

    response = _move(sqlite_client, headers, "Done")
    assert response.status_code == 422
    assert response.json()["detail"] == (
        "QA sign-off (pass) is required before Done"
        if state == "In Review"
        else "story must be In Review with QA sign-off before Done"
    )
    assert before["state"] == state
    assert before["completed_at"] is None
    assert sqlite_client.get(ISSUE, headers=headers).json() == before
    assert _history(sqlite_db_path) == history


def test_stale_expected_state_preserves_issue_qa_and_history(
    sqlite_client, headers, sqlite_issue, sqlite_db_path
):
    assert _move(sqlite_client, headers, "In Review").status_code == 200
    assert _review(sqlite_client, headers, evidence=[EVIDENCE]).status_code == 200
    before = sqlite_client.get(ISSUE, headers=headers).json()
    history = _history(sqlite_db_path)
    assert before["state"] == "Done"
    assert before["qa_verdict"] == "pass"

    response = sqlite_client.post(
        STATE_URL, json={"state": "Todo", "expected_state": "Blocked"}, headers=headers
    )
    assert response.status_code == 409
    assert response.json() == {
        "detail": "issue COM-1 is in state 'Done', expected 'Blocked'"
    }
    assert sqlite_client.get(ISSUE, headers=headers).json() == before
    assert _history(sqlite_db_path) == history


def test_matching_activity_revision_allows_state_update(client, headers, issue):
    assert _move(client, headers, "Blocked").status_code == 200
    activity = client.get(ACTIVITY_URL, headers=headers).json()

    response = client.post(
        STATE_URL,
        json={
            "state": "Todo",
            "expected_state": "Blocked",
            "expected_revision": activity["revision"],
        },
        headers=headers,
    )

    assert response.status_code == 200
    assert response.json()["state"] == "Todo"
    updated = client.get(ACTIVITY_URL, headers=headers).json()
    assert updated["revision"] != activity["revision"]
    assert updated["history"][-1]["new_value"] == "Todo"


@pytest.mark.parametrize("change", ["comment", "reblock", "import_reblock"])
def test_stale_activity_revision_preserves_issue_qa_and_activity(
    client, headers, issue, change
):
    assert _move(client, headers, "In Review").status_code == 200
    assert (
        _review(client, headers, verdict="fail", findings="Fix feedback").status_code
        == 200
    )
    assert _move(client, headers, "Blocked").status_code == 200
    revision = client.get(ACTIVITY_URL, headers=headers).json()["revision"]
    if change == "comment":
        assert (
            client.post(
                f"{ISSUE}/comments", json={"body": "New blocker"}, headers=headers
            ).status_code
            == 200
        )
    elif change == "import_reblock":
        for state in ("Todo", "Blocked"):
            assert (
                client.post(
                    f"{ISSUES}/import",
                    json={
                        "issues": [
                            {"identifier": "COM-1", "title": "QA gate", "state": state}
                        ]
                    },
                    headers=headers,
                ).status_code
                == 200
            )
    else:
        assert _move(client, headers, "Todo").status_code == 200
        assert _move(client, headers, "Blocked").status_code == 200

    before = client.get(ISSUE, headers=headers).json()
    activity = client.get(ACTIVITY_URL, headers=headers).json()
    assert before["state"] == "Blocked"
    assert before["qa_findings"] == "Fix feedback"
    assert activity["revision"] != revision
    response = client.post(
        STATE_URL,
        json={
            "state": "Todo",
            "expected_state": "Blocked",
            "expected_revision": revision,
        },
        headers=headers,
    )
    assert response.status_code == 409
    assert response.json()["detail"] == "issue COM-1 activity revision changed"
    assert client.get(ISSUE, headers=headers).json() == before
    assert client.get(ACTIVITY_URL, headers=headers).json() == activity


def test_qa_review_requires_key_and_existing_issue(client, headers):
    assert _review(client, {}).status_code == 401
    response = client.post(
        QA_URL,
        headers=headers,
        json={"verdict": "pass", "submission_token": "missing", "evidence": [EVIDENCE]},
    )
    assert response.status_code == 401
    response = _review(client, headers, evidence=[EVIDENCE])
    assert response.status_code == 404
    assert response.json()["detail"] == "issue COM-1 not found"


@pytest.mark.parametrize(
    "state, payload, detail",
    [
        (
            "In Progress",
            {"evidence": [EVIDENCE]},
            "QA submission has changed; reload the issue",
        ),
        ("In Review", {"verdict": "maybe"}, "verdict must be 'pass' or 'fail'"),
        ("In Review", {"evidence": " , \n "}, "evidence is required for QA pass"),
        ("In Review", {"evidence": ["ftp://ci.example.com/42"]}, "bad URL"),
        ("In Review", {"evidence": ["/runs/42"]}, "bad URL"),
        ("In Review", {"evidence": ["looks good"]}, "bad URL"),
        ("In Review", {"evidence": ["http://[bad"]}, "bad URL"),
        ("In Review", {"evidence": ["https://:443"]}, "bad URL"),
        ("In Review", {"evidence": ["https://ci.example.com:bad/run"]}, "bad URL"),
        ("In Review", {"evidence": ["https://ci.example.com/a b"]}, "bad URL"),
        (
            "In Review",
            {"verdict": "fail", "findings": " "},
            "findings are required for QA fail",
        ),
        (
            "In Review",
            {"verdict": "fail", "findings": "Fix it", "evidence": ["bad"]},
            "bad URL",
        ),
    ],
)
def test_invalid_qa_review_leaves_issue_untouched(
    sqlite_client, headers, sqlite_issue, sqlite_db_path, state, payload, detail
):
    before = _move(sqlite_client, headers, state).json()
    history = _history(sqlite_db_path)
    response = _review(sqlite_client, headers, **payload)
    assert response.status_code == 422
    assert response.json()["detail"] == (
        "QA evidence must be absolute http(s) URLs" if detail == "bad URL" else detail
    )
    assert sqlite_client.get(ISSUE, headers=headers).json() == before
    assert _history(sqlite_db_path) == history


def test_pass_persists_review_and_completes_atomically(
    sqlite_client, headers, sqlite_issue, sqlite_db_path
):
    second_link = "http://example.com/verify"
    review_state = _move(sqlite_client, headers, "In Review").json()
    response = _review(
        sqlite_client,
        headers,
        verdict=" PASS ",
        findings=" All criteria verified ",
        evidence=f" {EVIDENCE},\n {second_link}, ",
        reviewer=" analyst ",
    )
    assert response.status_code == 200
    result = response.json()
    assert result == {
        "identifier": "COM-1",
        "state": "Done",
        "verdict": "pass",
        "findings": "All criteria verified",
        "evidence": [EVIDENCE, second_link],
        "reviewed_at": result["reviewed_at"],
        "reviewer": "analyst",
    }
    assert datetime.fromisoformat(result["reviewed_at"]).tzinfo is not None
    done = sqlite_client.get(ISSUE, headers=headers).json()
    assert done["state"] == "Done"
    assert done["started_at"] == review_state["started_at"]
    assert done["completed_at"] == result["reviewed_at"]
    assert all(
        done[f"qa_{field}"] == result[field]
        for field in ("verdict", "findings", "evidence", "reviewed_at", "reviewer")
    )
    history = _history(sqlite_db_path)
    assert history[-2:] == [
        ("state", "In Review", "Done", "analyst"),
        ("qa_verdict", None, "pass", "analyst"),
    ]
    response = _move(sqlite_client, headers, "Done")
    assert response.status_code == 200
    assert response.json() == done
    assert _history(sqlite_db_path) == history
    assert (
        _review(
            sqlite_client,
            headers,
            findings="All criteria verified",
            evidence=[EVIDENCE, second_link],
            reviewer="analyst",
            submission_token=review_state["qa_submission_token"],
        ).json()
        == result
    )
    assert _history(sqlite_db_path) == history


def test_fail_persists_feedback_until_resubmission(
    sqlite_client, headers, sqlite_issue, sqlite_db_path
):
    assert _move(sqlite_client, headers, "In Review").status_code == 200
    response = _review(
        sqlite_client, {**headers, "X-Actor": "qa-agent"}, "fail", findings=" Fix retries "
    )
    assert response.status_code == 200
    assert response.json()["state"] == "In Progress"
    failed = sqlite_client.get(ISSUE, headers=headers).json()
    assert (
        failed.items()
        >= {
            "state": "In Progress",
            "completed_at": None,
            "qa_verdict": "fail",
            "qa_findings": "Fix retries",
            "qa_evidence": [],
            "qa_reviewer": "qa-agent",
            "qa_reviewed_at": response.json()["reviewed_at"],
        }.items()
    )
    history = _history(sqlite_db_path)
    assert history[-2:] == [
        ("state", "In Review", "In Progress", "qa-agent"),
        ("qa_verdict", None, "fail", "qa-agent"),
    ]
    assert _move(sqlite_client, headers, "Done").status_code == 422
    assert _move(sqlite_client, headers, "In Progress").json() == failed
    assert _history(sqlite_db_path) == history
    assert _move(sqlite_client, headers, "In Review").json().items() >= EMPTY_REVIEW.items()
    assert _move(sqlite_client, headers, "Done").status_code == 422


def test_reopening_done_requires_fresh_sign_off(client, headers, issue):
    first_submission = _move(client, headers, "In Review").json()["qa_submission_token"]
    first = _review(client, headers, evidence=[EVIDENCE])
    assert first.status_code == 200
    assert _move(client, headers, "In Progress").json().items() >= EMPTY_REVIEW.items()
    assert (
        _move(client, headers, "In Review").json()["qa_submission_token"]
        != first_submission
    )
    assert _move(client, headers, "Done").status_code == 422
    assert (
        _review(
            client, headers, evidence=[EVIDENCE], submission_token=first_submission
        ).status_code
        == 422
    )
    failed = _review(client, headers, "fail", findings="Fix regression")
    assert failed.status_code == 200
    assert client.get(ISSUE, headers=headers).json()["completed_at"] is None
    _move(client, headers, "In Review")
    fresh_link = "https://ci.example.com/runs/43"
    fresh = _review(client, headers, evidence=[fresh_link])
    assert fresh.status_code == 200
    assert fresh.json()["state"] == "Done"
    story = client.get(ISSUE, headers=headers).json()
    assert story["qa_evidence"] == [fresh_link]
    assert (
        story["completed_at"]
        == fresh.json()["reviewed_at"]
        != first.json()["reviewed_at"]
    )


def test_reopening_through_another_terminal_state_clears_completion(
    client, headers, issue
):
    _move(client, headers, "In Review")
    assert _review(client, headers, evidence=[EVIDENCE]).status_code == 200
    assert _move(client, headers, "Canceled").json()["completed_at"] is not None
    assert _move(client, headers, "In Progress").json()["completed_at"] is None


def test_create_cannot_use_its_allocated_identifier_as_parent(client, headers):
    response = client.post(
        ISSUES,
        json={"title": "Child", "parent_id": "COM-1", "labels": ["profile:admin"]},
        headers=headers,
    )
    assert response.status_code == 422
    assert client.get(ISSUE, headers=headers).status_code == 404


def test_specs_publication_blocks_resubmission_including_import(client, headers, issue):
    token = _move(client, headers, "In Review").json()["qa_submission_token"]
    assert _review(client, headers, evidence=[EVIDENCE]).status_code == 200
    # Reopening a Done+pass story requires explicit QA invalidation.
    begin = {"qa_specs_revision": "pending:new", "invalidate_qa": True}
    opened = client.patch(ISSUE, headers=headers, json=begin)
    assert opened.status_code == 200
    assert opened.json()["state"] == "In Progress"
    assert opened.json()["completed_at"] is None
    assert _move(client, headers, "In Review").status_code == 422
    payload = {"identifier": "COM-1", "title": "QA gate", "state": "In Review"}
    assert (
        client.post(
            f"{ISSUES}/import", json={"issues": [payload]}, headers=headers
        ).status_code
        == 422
    )
    assert (
        _review(
            client, headers, evidence=[EVIDENCE], submission_token=token
        ).status_code
        == 422
    )

    finish = {"qa_specs_revision": "new", "expected_qa_specs_revision": "pending:new"}
    assert client.patch(ISSUE, headers=headers, json=finish).status_code == 200
    assert _move(client, headers, "In Review").json()["qa_submission_token"] != token
    assert client.patch(ISSUE, headers=headers, json=begin).status_code == 422
    assert _review(client, headers, evidence=[EVIDENCE]).status_code == 200


def test_pending_revision_patch_preserves_done_pass_without_invalidate_qa(
    client, headers, issue
):
    token = _move(client, headers, "In Review").json()["qa_submission_token"]
    assert _review(client, headers, evidence=[EVIDENCE]).status_code == 200
    before = client.get(ISSUE, headers=headers).json()
    assert before["state"] == "Done"
    assert before["qa_verdict"] == "pass"
    assert before["qa_submission_token"] == token
    saved_completed_at = before["completed_at"]

    response = client.patch(
        ISSUE, headers=headers, json={"qa_specs_revision": "pending:new"}
    )
    assert response.status_code == 200
    after = response.json()
    assert after["state"] == "Done"
    assert after["completed_at"] == saved_completed_at
    assert after["qa_verdict"] == "pass"
    assert after["qa_submission_token"] == token
    assert after["qa_specs_revision"] == before["qa_specs_revision"]
    assert after["qa_evidence"] == before["qa_evidence"]
    assert after["qa_reviewed_at"] == before["qa_reviewed_at"]
    assert client.get(ISSUE, headers=headers).json() == after


@pytest.mark.parametrize("signed_off", [False, True])
def test_specs_edit_revokes_authoritative_submission(
    client, headers, issue, signed_off
):
    token = _move(client, headers, "In Review").json()["qa_submission_token"]
    if signed_off:
        assert _review(client, headers, evidence=[EVIDENCE]).status_code == 200
    response = client.patch(ISSUE, headers=headers, json={"invalidate_qa": True})
    assert response.status_code == 200
    assert response.json().items() >= EMPTY_REVIEW.items()
    assert response.json()["state"] == ("Done" if signed_off else "In Progress")
    assert response.json()["qa_submission_token"] is None
    assert (
        _review(
            client, headers, evidence=[EVIDENCE], submission_token=token
        ).status_code
        == 422
    )


@pytest.mark.parametrize("completed_at", ["2025-01-03T10:00:00Z", None])
def test_imported_done_is_untouched(sqlite_client, headers, sqlite_db_path, completed_at):
    payload = {
        "identifier": "COM-1",
        "title": "Historical issue",
        "state": "Done",
        "completed_at": completed_at,
    }
    response = sqlite_client.post(
        f"{ISSUES}/import", json={"issues": [payload]}, headers=headers
    )
    assert response.status_code == 200
    before = sqlite_client.get(ISSUE, headers=headers).json()
    assert (
        before.items()
        >= {"state": "Done", "completed_at": completed_at, **EMPTY_REVIEW}.items()
    )
    response = _move(sqlite_client, headers, "Done")
    assert response.status_code == 200
    assert response.json() == before
    assert _history(sqlite_db_path) == []


@pytest.mark.parametrize("state", ["Done", "done", " Done "])
def test_import_cannot_close_existing_issue_without_review(
    client, headers, issue, state
):
    payload = {"identifier": "COM-1", "title": "QA gate", "state": state}
    response = client.post(
        f"{ISSUES}/import", json={"issues": [payload]}, headers=headers
    )
    assert response.status_code == 422
    assert client.get(ISSUE, headers=headers).json()["state"] == "Backlog"


def test_import_changing_review_description_revokes_submission(client, headers, issue):
    token = _move(client, headers, "In Review").json()["qa_submission_token"]
    payload = {
        "identifier": "COM-1",
        "title": "QA gate",
        "state": "In Review",
        "description": "New acceptance criteria",
    }
    assert (
        client.post(
            f"{ISSUES}/import", json={"issues": [payload]}, headers=headers
        ).status_code
        == 200
    )
    story = client.get(ISSUE, headers=headers).json()
    assert story["state"] == "In Progress"
    assert story["qa_submission_token"] is None
    assert (
        _review(
            client, headers, evidence=[EVIDENCE], submission_token=token
        ).status_code
        == 422
    )


@pytest.mark.parametrize(
    "evidence", ["not JSON", '{"url":"https://example.com"}', "[42]"]
)
def test_unreadable_saved_evidence_defaults_to_empty(
    sqlite_client, headers, sqlite_issue, sqlite_db_path, evidence
):
    with closing(get_connection(sqlite_db_path)) as conn, conn:
        conn.execute("UPDATE issues SET qa_evidence=? WHERE id='COM-1'", (evidence,))
    assert sqlite_client.get(ISSUE, headers=headers).json()["qa_evidence"] == []


def test_init_schema_migrates_done_story_without_qa_columns(sqlite_db_path):
    with closing(get_connection(sqlite_db_path)) as conn, conn:
        conn.execute(
            """
            CREATE TABLE issues (
                id TEXT PRIMARY KEY, title TEXT NOT NULL, state TEXT NOT NULL,
                parent_id TEXT, created_by TEXT, completed_at TEXT
            )
            """
        )
        conn.execute(
            "INSERT INTO issues VALUES ('COM-1', 'Historical issue', 'Done', "
            "NULL, 'elara', '2025-01-03T10:00:00Z')"
        )
        init_schema(conn)
        init_schema(conn)
        row = conn.execute(
            "SELECT state, completed_at, qa_verdict, qa_findings, qa_evidence, "
            "qa_reviewed_at, qa_reviewer FROM issues WHERE id='COM-1'"
        ).fetchone()
        assert tuple(row) == (
            "Done",
            "2025-01-03T10:00:00Z",
            None,
            "",
            "[]",
            None,
            None,
        )


def test_update_issue_explicit_invalidate_qa_resets_in_review_to_in_progress(
    sqlite_client, headers, sqlite_issue, sqlite_db_path
):
    review = _move(sqlite_client, headers, "In Review")
    assert review.status_code == 200
    token = review.json()["qa_submission_token"]
    assert token

    response = sqlite_client.patch(ISSUE, headers=headers, json={"invalidate_qa": True})

    assert response.status_code == 200
    body = response.json()
    assert body["state"] == "In Progress"
    assert body["completed_at"] is None
    assert body["qa_submission_token"] is None
    assert body.items() >= EMPTY_REVIEW.items()
    assert (
        _review(
            sqlite_client, headers, evidence=[EVIDENCE], submission_token=token
        ).status_code
        == 422
    )
    current = sqlite_client.get(ISSUE, headers=headers).json()
    assert current["state"] == "In Progress"
    assert current["qa_verdict"] is None
    assert ("state", "In Review", "In Progress", "elara") in _history(sqlite_db_path)
