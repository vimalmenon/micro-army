from datetime import datetime, timezone

import models
import pytest

ISSUE_SUMMARY = {"identifier": "COM-1", "title": "Wrapper link"}
ISSUE_RESPONSE = {
    **ISSUE_SUMMARY,
    "description": "",
    "state": "Backlog",
    "priority": None,
    "parent": None,
    "url": None,
    "labels": [],
    "assignee": None,
    "created_at": None,
    "started_at": None,
    "completed_at": None,
}
WRAPPER_LINK = {
    "wrapper_id": "main-story:backfill",
    "linked_at": "2026-12-20T15:00:00+00:00",
    "updated_at": "2026-12-20T15:05:00+00:00",
}
NULL_WRAPPER_LINK = dict.fromkeys(WRAPPER_LINK)


@pytest.mark.parametrize(
    ("model", "issue_kwargs"),
    [(models.ImportIssue, ISSUE_SUMMARY), (models.IssueResponse, ISSUE_RESPONSE)],
)
def test_wrapper_link_fields_are_optional(model, issue_kwargs):
    for name in WRAPPER_LINK:
        assert name in model.model_fields
        field = model.model_fields[name]
        assert field.annotation == str | None
        assert field.default is None
        assert name.islower() and "-" not in name and "_" in name

    # Legacy payloads omit the wrapper link entirely.
    for link_kwargs in ({}, NULL_WRAPPER_LINK, WRAPPER_LINK):
        issue = model(**issue_kwargs, **link_kwargs)
        assert {name: getattr(issue, name) for name in WRAPPER_LINK} == (
            link_kwargs or NULL_WRAPPER_LINK
        )
        if link_kwargs == WRAPPER_LINK:
            assert datetime.fromisoformat(issue.linked_at).tzinfo == timezone.utc
            assert datetime.fromisoformat(issue.updated_at).tzinfo == timezone.utc


@pytest.mark.parametrize("link_kwargs", [{}, WRAPPER_LINK], ids=["omitted", "set"])
def test_issue_response_serializes_wrapper_link_fields(link_kwargs):
    dumped = models.IssueResponse(**ISSUE_RESPONSE, **link_kwargs).model_dump()
    assert {name: dumped[name] for name in WRAPPER_LINK} == (
        link_kwargs or NULL_WRAPPER_LINK
    )


def test_main_story_wrapper_exposes_link_identifier_and_utc_timestamps():
    wrapper_id = WRAPPER_LINK["wrapper_id"]
    item = models.build_main_story_wrapper("story", wrapper_id)

    assert item["id"] == item["identifier"] == wrapper_id
    for name in ("created_at", "updated_at"):
        assert isinstance(item[name], str)
        assert datetime.fromisoformat(item[name]).tzinfo == timezone.utc
    assert item["updated_at"] == item["created_at"]
