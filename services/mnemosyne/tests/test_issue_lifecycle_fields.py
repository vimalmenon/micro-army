from datetime import datetime, timedelta, timezone

import pytest
from models import compact_issue, extract_acceptance_criteria


LIFECYCLE_DESCRIPTION = (
    "Scope summary.\n\n"
    "## Acceptance criteria\n"
    "- First check\n"
    "- Second check\n\n"
    "## Test Plan\n"
    "- Run focused tests"
)


@pytest.mark.parametrize(
    ("description", "expected"),
    [
        (
            LIFECYCLE_DESCRIPTION,
            "- First check\n- Second check",
        ),
        (
            "Intro\n\n## 2. Acceptance Criteria\n- Numbered heading\n\n# Next",
            "- Numbered heading",
        ),
        ("## acceptance criteria ##\r\n- Case insensitive\r\n", "- Case insensitive"),
        ("No criteria section", ""),
        ("## Acceptance criteria\n\n## Next", ""),
        (None, ""),
        (123, ""),
    ],
)
def test_extract_acceptance_criteria(description, expected):
    assert extract_acceptance_criteria(description) == expected


def test_compact_issue_keeps_populated_qa_fields_without_description():
    qa_fields = {
        "qa_verdict": "pass",
        "qa_reviewer": "elara",
        "qa_reviewed_at": "2026-12-19T01:00:54Z",
        "qa_evidence": ["https://github.com/vimalmenon/micro-army/pull/709"],
        "qa_findings": "Verified acceptance criteria.",
    }
    compact = compact_issue(
        {"identifier": "COM-2746", "description": "Details", **qa_fields}
    )

    assert compact == {"identifier": "COM-2746", **qa_fields}


@pytest.mark.parametrize("fixture_name", ["client", "sqlite_client"])
def test_story_detail_exposes_lifecycle_v2_fields(request, fixture_name, headers):
    api = request.getfixturevalue(fixture_name)
    parent_response = api.post(
        "/api/v1/issues",
        json={"title": "Main story", "labels": ["profile:admin"]},
        headers=headers,
    )
    assert parent_response.status_code == 201
    parent_id = parent_response.json()["identifier"]

    created = api.post(
        "/api/v1/issues",
        json={
            "title": "Lifecycle detail story",
            "description": LIFECYCLE_DESCRIPTION,
            "parent_id": parent_id,
            "labels": ["profile:admin"],
        },
        headers=headers,
    )
    assert created.status_code == 201
    identifier = created.json()["identifier"]

    transition = api.post(
        f"/api/v1/issues/{identifier}/state",
        json={"state": "In Progress"},
        headers=headers,
    )
    assert transition.status_code == 200

    detail_response = api.get(f"/api/v1/issues/{identifier}", headers=headers)
    assert detail_response.status_code == 200
    detail = detail_response.json()
    assert detail["acceptance_criteria"] == "- First check\n- Second check"
    assert detail["parent"] == parent_id
    assert detail["state"] == "In Progress"
    assert detail["created_by"] == "elara"
    assert detail["started_at"]
    assert detail["picked_at"] == detail["started_at"]
    assert detail["finished_at"] is None

    list_response = api.get("/api/v1/issues", headers=headers)
    assert list_response.status_code == 200
    listed = next(
        item
        for item in list_response.json()["items"]
        if item["identifier"] == identifier
    )
    for field in (
        "acceptance_criteria",
        "parent",
        "state",
        "created_by",
        "started_at",
        "completed_at",
        "picked_at",
        "finished_at",
    ):
        assert field in listed
    assert listed["acceptance_criteria"] == "- First check\n- Second check"
    assert listed["picked_at"] == listed["started_at"]
    assert listed["finished_at"] is None


@pytest.mark.parametrize("fixture_name", ["client", "sqlite_client"])
def test_story_detail_exposes_finish_timestamp(request, fixture_name, headers):
    api = request.getfixturevalue(fixture_name)
    started_at = "2026-12-20T23:00:00+00:00"
    completed_at = "2026-12-20T23:10:00+00:00"
    imported = api.post(
        "/api/v1/issues/import",
        json={
            "issues": [
                {
                    "identifier": "COM-700",
                    "title": "Finished story",
                    "description": "Scope\n\n## Acceptance criteria\n- Done check",
                    "state": "Done",
                    "parent_id": "COM-1784",
                    "created_by": "elara",
                    "started_at": started_at,
                    "completed_at": completed_at,
                    "labels": ["profile:admin"],
                }
            ]
        },
        headers=headers,
    )
    assert imported.status_code == 200

    response = api.get("/api/v1/issues/COM-700", headers=headers)
    assert response.status_code == 200
    detail = response.json()
    assert detail["acceptance_criteria"] == "- Done check"
    assert detail["parent"] == "COM-1784"
    assert detail["state"] == "Done"
    assert detail["created_by"] == "elara"
    assert detail["picked_at"] == started_at
    assert detail["finished_at"] == completed_at
    for field, value in (("started_at", started_at), ("completed_at", completed_at)):
        assert detail[field] == value
        assert datetime.fromisoformat(value).tzinfo == timezone.utc
    assert datetime.fromisoformat(detail["finished_at"]) - datetime.fromisoformat(
        detail["picked_at"]
    ) == timedelta(minutes=10)
