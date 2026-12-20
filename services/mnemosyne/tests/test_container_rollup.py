from contextlib import closing

import pytest
from db import get_connection

ISSUES = "/api/v1/issues"


def _create(client, headers, title, parent_id=None):
    response = client.post(
        ISSUES,
        json={"title": title, "parent_id": parent_id, "labels": ["profile:admin"]},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()["identifier"]


def _move(client, headers, identifier, state):
    response = client.post(
        f"{ISSUES}/{identifier}/state", json={"state": state}, headers=headers
    )
    assert response.status_code == 200, response.text
    assert response.json()["state"] == state
    return response.json()


def _move_done(client, headers, db_path, identifier):
    _move(client, headers, identifier, "In Review")
    # The QA endpoint completes the issue itself; seed sign-off to exercise /state.
    with closing(get_connection(db_path)) as conn, conn:
        conn.execute("UPDATE issues SET qa_verdict='pass' WHERE id=?", (identifier,))
    return _move(client, headers, identifier, "Done")


def _get(client, headers, identifier):
    response = client.get(f"{ISSUES}/{identifier}", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def _rollup_history(db_path, identifier):
    with closing(get_connection(db_path)) as conn:
        rows = conn.execute(
            "SELECT field, old_value, new_value FROM issue_history "
            "WHERE issue_id=? AND actor='epic-rollup'",
            (identifier,),
        ).fetchall()
    return [tuple(row) for row in rows]


def _assert_rolled_up(client, headers, db_path, identifier, old_state="Backlog"):
    issue = _get(client, headers, identifier)
    assert issue["state"] == "Done"
    assert issue["completed_at"] is not None
    assert issue["qa_verdict"] is None
    assert _rollup_history(db_path, identifier) == [("state", old_state, "Done")]
    return issue


@pytest.mark.parametrize("last_state", ["Done", "Canceled"])
def test_rollup_waits_for_last_child(client, headers, db_path, last_state):
    parent = _create(client, headers, "Parent")
    first = _create(client, headers, "First child", parent)
    last = _create(client, headers, "Last child", parent)

    _move_done(client, headers, db_path, first)

    issue = _get(client, headers, parent)
    assert issue["state"] == "Backlog"
    assert issue["completed_at"] is None
    assert _rollup_history(db_path, parent) == []

    if last_state == "Done":
        _move_done(client, headers, db_path, last)
    else:
        _move(client, headers, last, last_state)

    _assert_rolled_up(client, headers, db_path, parent)


@pytest.mark.parametrize("open_sibling", [False, True])
def test_rollup_cascades_only_through_eligible_ancestors(
    client, headers, db_path, open_sibling
):
    grandparent = _create(client, headers, "Grandparent")
    parent = _create(client, headers, "Parent", grandparent)
    child = _create(client, headers, "Child", parent)
    if open_sibling:
        _create(client, headers, "Parent's sibling", grandparent)

    _move_done(client, headers, db_path, child)

    _assert_rolled_up(client, headers, db_path, parent)
    if open_sibling:
        issue = _get(client, headers, grandparent)
        assert issue["state"] == "Backlog"
        assert issue["completed_at"] is None
        assert _rollup_history(db_path, grandparent) == []
    else:
        _assert_rolled_up(client, headers, db_path, grandparent)


def test_rollup_bypasses_parent_qa_without_changing_review_fields(
    client, headers, db_path
):
    parent = _create(client, headers, "Parent")
    child = _create(client, headers, "Child", parent)
    _move(client, headers, parent, "Grooming")
    before = _move(client, headers, parent, "In Review")
    assert before["qa_verdict"] is None
    assert before["qa_submission_token"]
    assert before["grooming_completed_at"] is not None

    _move_done(client, headers, db_path, child)

    after = _assert_rolled_up(client, headers, db_path, parent, "In Review")
    assert {key: value for key, value in after.items() if key.startswith("qa_")} == {
        key: value for key, value in before.items() if key.startswith("qa_")
    }
    assert after["grooming_completed_at"] == before["grooming_completed_at"]


def test_non_terminal_child_transitions_do_not_close_or_reopen_parent(
    client, headers, db_path
):
    parent = _create(client, headers, "Parent")
    child = _create(client, headers, "Child", parent)

    for state in ("In Progress", "In Review"):
        _move(client, headers, child, state)
        issue = _get(client, headers, parent)
        assert issue["state"] == "Backlog"
        assert issue["completed_at"] is None
    assert _rollup_history(db_path, parent) == []

    _move_done(client, headers, db_path, child)
    closed = _assert_rolled_up(client, headers, db_path, parent)

    for state in ("In Progress", "In Review"):
        _move(client, headers, child, state)
        assert _get(client, headers, parent) == closed
    _move(client, headers, child, "Canceled")
    assert _get(client, headers, parent) == closed
    assert _rollup_history(db_path, parent) == [("state", "Backlog", "Done")]


def test_rollup_completes_parent_grooming(client, headers, db_path):
    parent = _create(client, headers, "Parent")
    child = _create(client, headers, "Child", parent)
    _move(client, headers, parent, "Grooming")

    _move_done(client, headers, db_path, child)

    issue = _assert_rolled_up(client, headers, db_path, parent, "Grooming")
    assert issue["grooming_completed_at"] == issue["completed_at"]


def test_missing_parent_does_not_affect_unrelated_childless_issue(client, headers):
    unrelated = _create(client, headers, "Unrelated childless issue")
    child = _create(client, headers, "Orphan", "COM-900")
    before = _get(client, headers, unrelated)

    _move(client, headers, child, "Canceled")

    assert _get(client, headers, unrelated) == before
    assert client.get(f"{ISSUES}/COM-900", headers=headers).status_code == 404


def test_rollup_failure_rolls_back_ancestors_but_keeps_child_committed(
    client, headers, db_path, caplog
):
    grandparent = _create(client, headers, "Grandparent")
    parent = _create(client, headers, "Parent", grandparent)
    child = _create(client, headers, "Child", parent)
    with closing(get_connection(db_path)) as conn, conn:
        conn.execute("""
            CREATE TRIGGER fail_grandparent_rollup BEFORE UPDATE OF state ON issues
            WHEN OLD.id = 'COM-1' AND NEW.state = 'Done'
            BEGIN
                SELECT RAISE(ABORT, 'grandparent update failed');
            END
            """)

    _move(client, headers, child, "Canceled")

    assert _get(client, headers, child)["state"] == "Canceled"
    for identifier in (parent, grandparent):
        issue = _get(client, headers, identifier)
        assert issue["state"] == "Backlog"
        assert issue["completed_at"] is None
        assert _rollup_history(db_path, identifier) == []
    assert "container rollup failed" in caplog.text


def _qa_review(client, headers, identifier, verdict="pass", **fields):
    if "submission_token" not in fields:
        fields["submission_token"] = _get(client, headers, identifier)[
            "qa_submission_token"
        ]
    return client.post(
        f"{ISSUES}/{identifier}/qa-review",
        json={"verdict": verdict, **fields},
        headers={**headers, "X-QA-API-Key": "test-qa-key"},
    )


def test_qa_pass_rolls_up_parent_container(client, headers, db_path):
    parent = _create(client, headers, "Parent")
    child = _create(client, headers, "Child", parent)
    _move(client, headers, parent, "Grooming")
    _move(client, headers, child, "In Review")

    response = _qa_review(
        client,
        headers,
        child,
        evidence=["https://github.com/vimalmenon/micro-army/pull/745"],
    )
    assert response.status_code == 200, response.text
    assert _get(client, headers, child)["state"] == "Done"

    rolled = _assert_rolled_up(client, headers, db_path, parent, "Grooming")
    assert rolled["qa_verdict"] is None


def test_qa_fail_leaves_parent_container_open(client, headers, db_path):
    parent = _create(client, headers, "Parent")
    child = _create(client, headers, "Child", parent)
    _move(client, headers, child, "In Review")

    response = _qa_review(client, headers, child, verdict="fail", findings="nope")
    assert response.status_code == 200, response.text
    assert _get(client, headers, parent)["state"] == "Backlog"
    assert _get(client, headers, parent)["completed_at"] is None
    assert _rollup_history(db_path, parent) == []
