import json
import sqlite3
from contextlib import closing
from unittest.mock import patch

import pytest
from test_qa_gate import ISSUE, issue

import service


def test_specs_identical_ignores_key_order_and_whitespace():
    left = {"acceptance": ["one", "two"], "meta": {"b": 2, "a": 1}}
    right = {"meta": {"a": 1, "b": 2}, "acceptance": ["one", "two"]}
    assert service.specs_are_identical(left, right) is True
    assert (
        service.specs_are_identical('{"a": 1, "b": {"c": 2}}', '{"b":{"c":2},"a":1}')
        is True
    )
    assert (
        service.specs_are_identical(
            {"text": "hello   world\n"}, {"text": "hello world"}
        )
        is True
    )
    assert service.specs_identical is service.specs_are_identical


@pytest.mark.parametrize(
    "left,right",
    [
        ({"a": 1}, {"a": 2}),
        ({"a": {"b": 1}}, {"a": {"b": 2}}),
        (["a"], ["a", "b"]),
        ({"a": 1}, {"b": 1}),
        ({"a": None}, {"a": ""}),
        (None, {"a": 1}),
    ],
)
def test_specs_not_identical_when_value_differs(left, right):
    assert service.specs_are_identical(left, right) is False


def test_update_issue_calls_specs_helper_before_write(sqlite_client, headers):
    created = sqlite_client.post(
        "/api/v1/issues", json={"title": "Specs helper", "labels": ["profile:admin"]}, headers=headers
    )
    assert created.status_code == 201
    identifier = created.json()["identifier"]
    with patch.object(
        service, "specs_are_identical", wraps=service.specs_are_identical
    ) as compare:
        response = sqlite_client.patch(
            f"/api/v1/issues/{identifier}",
            json={"description": "Updated description"},
            headers=headers,
        )
    assert response.status_code == 200
    compare.assert_called()
    assert compare.call_args.args[0] is None


def _publish_specs_and_enter_review(client, headers, url):
    for revision, expected in (("pending:rev-1", None), ("rev-1", "pending:rev-1")):
        response = client.patch(
            url,
            headers=headers,
            json={
                "qa_specs_revision": revision,
                "expected_qa_specs_revision": expected,
            },
        )
        assert response.status_code == 200

    review = client.post(f"{url}/state", headers=headers, json={"state": "In Review"})
    assert review.status_code == 200
    token = review.json()["qa_submission_token"]
    assert token
    return token


def test_identical_specs_publish_is_strict_noop_zero_updates_and_history(
    sqlite_client, headers, sqlite_db_path
):
    created = sqlite_client.post(
        "/api/v1/issues", json={"title": "Specs noop", "labels": ["profile:admin"]}, headers=headers
    )
    assert created.status_code == 201
    identifier = created.json()["identifier"]
    url = f"/api/v1/issues/{identifier}"
    token = _publish_specs_and_enter_review(sqlite_client, headers, url)
    review = sqlite_client.post(
        f"{url}/qa-review",
        headers={**headers, "X-QA-API-Key": "test-qa-key"},
        json={
            "verdict": "pass",
            "submission_token": token,
            "evidence": ["https://ci.example.com/run/1"],
        },
    )
    assert review.status_code == 200

    before = sqlite_client.get(url, headers=headers).json()
    assert before["state"] == "Done"
    assert before["qa_verdict"] == "pass"
    assert before["qa_submission_token"] == token
    assert before["qa_specs_revision"] == "rev-1"

    statements = []
    get_connection = service.get_connection

    def recording_connection():
        conn = get_connection()
        conn.set_trace_callback(statements.append)
        return conn

    history_count = "SELECT COUNT(*) FROM issue_history WHERE issue_id=?"
    with closing(sqlite3.connect(sqlite_db_path)) as history:
        history_before = history.execute(history_count, (identifier,)).fetchone()[0]
        with patch.object(service, "get_connection", side_effect=recording_connection):
            result = service.update_issue(identifier, qa_specs_revision="rev-1")
        assert (
            history.execute(history_count, (identifier,)).fetchone()[0]
            == history_before
        )

    assert result == {"identifier": identifier, "title": before["title"]}
    assert not any(
        sql.lstrip().upper().startswith(("UPDATE", "INSERT", "DELETE"))
        for sql in statements
    ), statements
    assert sqlite_client.get(url, headers=headers).json() == before


def test_identical_specs_publish_with_explicit_invalidate_qa_still_resets_review(
    client, headers, issue
):
    _publish_specs_and_enter_review(client, headers, ISSUE)

    response = client.patch(
        ISSUE,
        headers=headers,
        json={"qa_specs_revision": "rev-1", "invalidate_qa": True},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["state"] == "In Progress"
    assert body["qa_verdict"] is None
    assert body["qa_submission_token"] is None
    assert body["qa_specs_revision"] == "rev-1"
    assert body["completed_at"] is None
