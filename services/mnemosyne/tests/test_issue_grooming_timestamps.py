from datetime import datetime

import pytest
import service
from fastapi.testclient import TestClient
from models import ImportIssue, IssueResponse

ISSUE_SUMMARY = {"identifier": "COM-1", "title": "Grooming timestamps"}
ISSUE_RESPONSE = {
    **ISSUE_SUMMARY,
    "description": "Check grooming timestamps",
    "state": "Backlog",
    "priority": 2,
    "parent": "COM-0",
    "url": "https://example.com/issues/COM-1",
    "labels": ["backend"],
    "assignee": "assignee@example.com",
    "created_at": "2026-12-17T09:00:00+00:00",
    "created_by": "elara",
    "started_at": "2026-12-18T10:00:00+00:00",
    "completed_at": "2026-12-18T11:00:00+00:00",
    "qa_verdict": "passed",
    "qa_findings": "No findings",
    "qa_evidence": ["pytest"],
    "qa_reviewed_at": "2026-12-18T12:00:00+00:00",
    "qa_reviewer": "reviewer",
    "qa_submission_token": "submission",
    "qa_specs_revision": "revision",
}
NULL_TIMESTAMPS = {"grooming_started_at": None, "grooming_completed_at": None}
ISO_TIMESTAMPS = {
    "grooming_started_at": "2026-12-18T09:00:00+00:00",
    "grooming_completed_at": "2026-12-18T09:30:00+00:00",
}


@pytest.mark.parametrize(
    ("model", "issue_kwargs"),
    [(ImportIssue, ISSUE_SUMMARY), (IssueResponse, ISSUE_RESPONSE)],
)
def test_grooming_timestamps_are_optional(model, issue_kwargs):
    for name in NULL_TIMESTAMPS:
        field = model.model_fields[name]
        assert field.annotation == str | None
        assert field.default is None

    for timestamp_kwargs in ({}, NULL_TIMESTAMPS, ISO_TIMESTAMPS):
        issue = model(**issue_kwargs, **timestamp_kwargs)
        assert {name: getattr(issue, name) for name in NULL_TIMESTAMPS} == (
            timestamp_kwargs or NULL_TIMESTAMPS
        )


@pytest.mark.parametrize("timestamps", [{}, ISO_TIMESTAMPS], ids=["omitted", "iso"])
def test_issue_response_serializes_grooming_timestamps(timestamps):
    dumped = IssueResponse(**ISSUE_RESPONSE, **timestamps).model_dump()
    expected = {
        **ISSUE_RESPONSE,
        **(timestamps or NULL_TIMESTAMPS),
        "wrapper_id": None,
        "linked_at": None,
        "updated_at": None,
        "acceptance_criteria": "",
        "test_notes": "",
        "ux_reviews": [],
        "picked_at": None,
        "finished_at": None,
        "children": [],
    }
    assert dumped == expected
    for name, value in expected.items():
        assert type(dumped[name]) is type(value)


def test_get_issue_returns_null_grooming_timestamps(client: TestClient, headers):
    response = client.post(
        "/api/v1/issues",
        json={"title": ISSUE_SUMMARY["title"], "labels": ["profile:admin"]},
        headers=headers,
    )
    assert response.status_code == 201

    response = client.get("/api/v1/issues/COM-1", headers=headers)
    assert response.status_code == 200
    issue = response.json()
    expected = {**ISSUE_SUMMARY, "state": "Backlog", **NULL_TIMESTAMPS}
    assert {name: issue[name] for name in expected} == expected


def _create_issue(client: TestClient, headers, title: str):
    response = client.post(
        "/api/v1/issues",
        json={"title": title, "labels": ["profile:admin"]},
        headers=headers,
    )
    assert response.status_code == 201


def _transition_through_grooming(client: TestClient, headers):
    for state in ("Grooming", "In Progress"):
        response = client.post(
            "/api/v1/issues/COM-1/state", json={"state": state}, headers=headers
        )
        assert response.status_code == 200


def _assert_grooming_timestamps(issue):
    started_at = issue["grooming_started_at"]
    completed_at = issue["grooming_completed_at"]
    assert isinstance(started_at, str) and started_at
    assert isinstance(completed_at, str) and completed_at
    assert datetime.fromisoformat(completed_at) >= datetime.fromisoformat(started_at)


def test_service_get_issue_preserves_fields_with_null_grooming_timestamps(
    sqlite_client: TestClient, headers
):
    _create_issue(sqlite_client, headers, ISSUE_SUMMARY["title"])

    issue = service.get_issue("COM-1")

    assert issue is not None
    assert "grooming_started_at" in issue
    assert "grooming_completed_at" in issue
    created_at = issue["created_at"]
    assert isinstance(created_at, str) and created_at
    expected = {
        "identifier": "COM-1",
        "title": ISSUE_SUMMARY["title"],
        "description": "",
        "created_at": created_at,
        "created_by": "elara",
        "started_at": None,
        "completed_at": None,
        "grooming_started_at": None,
        "grooming_completed_at": None,
        "state": "Backlog",
        "priority": None,
        "assignee": None,
        "parent": None,
        "children": [],
        "url": None,
        "labels": ["profile:admin"],
        "qa_verdict": None,
        "qa_findings": "",
        "qa_evidence": [],
        "qa_reviewed_at": None,
        "qa_reviewer": None,
        "qa_submission_token": None,
        "qa_specs_revision": None,
        "acceptance_criteria": "",
        "test_notes": "",
        "ux_reviews": [],
        "picked_at": None,
        "finished_at": None,
    }
    assert issue.keys() == expected.keys()
    assert issue == expected


def test_service_get_issue_returns_populated_grooming_timestamps(
    client: TestClient, headers
):
    _create_issue(client, headers, ISSUE_SUMMARY["title"])
    _transition_through_grooming(client, headers)

    issue = service.get_issue("COM-1")

    assert issue is not None
    _assert_grooming_timestamps(issue)
    assert {name: issue[name] for name in ISSUE_SUMMARY} == ISSUE_SUMMARY
    assert issue["state"] == "In Progress"
    assert issue["started_at"] is not None
    assert issue["completed_at"] is None


def test_list_issues_returns_populated_and_null_grooming_timestamps(
    client: TestClient, headers
):
    _create_issue(client, headers, ISSUE_SUMMARY["title"])
    _transition_through_grooming(client, headers)
    _create_issue(client, headers, "Untouched issue")

    response = client.get("/api/v1/issues", headers=headers)

    assert response.status_code == 200
    items = response.json()["items"]
    assert len(items) == 2
    for item in items:
        assert NULL_TIMESTAMPS.keys() <= item.keys()
    issues = {item["identifier"]: item for item in items}
    _assert_grooming_timestamps(issues["COM-1"])
    assert {name: issues["COM-2"][name] for name in NULL_TIMESTAMPS} == NULL_TIMESTAMPS
