import pytest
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
    expected = {**ISSUE_RESPONSE, **(timestamps or NULL_TIMESTAMPS)}
    assert dumped == expected
    for name, value in expected.items():
        assert type(dumped[name]) is type(value)


def test_get_issue_returns_null_grooming_timestamps(client: TestClient, headers):
    response = client.post(
        "/api/v1/issues", json={"title": ISSUE_SUMMARY["title"]}, headers=headers
    )
    assert response.status_code == 201

    response = client.get("/api/v1/issues/COM-1", headers=headers)
    assert response.status_code == 200
    issue = response.json()
    expected = {**ISSUE_SUMMARY, "state": "Backlog", **NULL_TIMESTAMPS}
    assert {name: issue[name] for name in expected} == expected
