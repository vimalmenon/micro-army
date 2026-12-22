import asyncio
from unittest.mock import AsyncMock, call

import pytest
import scope_change_stories as conversion
from athena_client import UpstreamError


@pytest.fixture
def upstream(monkeypatch):
    request = {
        "id": "scr-1",
        "app": conversion.CHANGE_REQUESTS_APP,
        "status": "Approved",
        "proposed_scope_text": "Expanded scope",
        "note": "Reason for the change",
    }
    read = AsyncMock(return_value=request)
    create = AsyncMock(return_value={"identifier": "COM-101"})
    write = AsyncMock(return_value={})
    monkeypatch.setattr(conversion, "get_change_request", read)
    monkeypatch.setattr(conversion.issue_client, "create_issue", create)
    monkeypatch.setattr(conversion, "put_item", write)
    monkeypatch.setattr(
        conversion,
        "get_allocations",
        AsyncMock(return_value={"admin": 20, "vimalmenon": 30, "completeautomate": 50}),
    )
    monkeypatch.setattr(
        conversion.issue_client, "get_backlog", AsyncMock(return_value=[])
    )
    return request, read, create, write


def test_create_stories_approved_request_creates_backlog_stories_with_backrefs(
    upstream,
):
    request, read, create, write = upstream
    create.side_effect = [
        {"identifier": " COM-101 ", "url": "https://x/COM-101"},
        {"identifier": "COM-102", "url": None},
    ]
    result = asyncio.run(
        conversion.create_stories_for_change_request(
            " scr-1 ",
            [
                {
                    "title": " First change ",
                    "description": "Desc one",
                    "priority": 2,
                    "acceptance_criteria": "AC one",
                },
                {"title": "Second", "description": "Desc two", "parent": " COM-1 "},
            ],
        )
    )
    read.assert_awaited_once_with("scr-1")
    assert create.await_args_list == [
        call(
            "First change",
            "Desc one\n\n## Acceptance criteria\nAC one\n\n"
            "Originating scope change request: scr-1",
            2,
            labels=["scope-change:scr-1", "profile:completeautomate"],
        ),
        call(
            "Second",
            "Desc two\n\nOriginating scope change request: scr-1",
            3,
            parent_id="COM-1",
            labels=["scope-change:scr-1", "profile:vimalmenon"],
        ),
    ]
    updated = result["request"]
    now = updated["updated_at"]
    assert now.endswith("+00:00")
    links = result["created"]
    assert links == updated["linked_stories"]
    assert [link["identifier"] for link in links] == ["COM-101", "COM-102"]
    assert [link["profile"] for link in links] == [
        "completeautomate",
        "vimalmenon",
    ]
    assert links[0]["profile_choice"]["source"] == "quota_deficit"
    assert links[1]["profile_choice"]["source"] == "quota_deficit"
    fields = {k: v for k, v in request.items() if k not in {"app", "id"}}
    fields.update(updated_at=now, linked_stories=links)
    write.assert_awaited_once_with(conversion.CHANGE_REQUESTS_APP, "scr-1", **fields)
    assert updated == {"id": "scr-1", **fields}


def test_create_stories_appends_existing_links_and_preserves_fields(upstream):
    request, _, create, write = upstream
    old_link = {"identifier": "COM-9", "title": "Old"}
    request.update(status="approved", linked_stories=[old_link])
    result = asyncio.run(
        conversion.create_stories_for_change_request(
            "scr-1", [{"title": "New", "parent_id": "COM-1", "priority": None}]
        )
    )
    create.assert_awaited_once_with(
        "New",
        "Originating scope change request: scr-1",
        3,
        parent_id="COM-1",
        labels=["scope-change:scr-1", "profile:completeautomate"],
    )
    fields = write.await_args.kwargs
    assert (
        result["request"]["linked_stories"]
        == fields["linked_stories"]
        == [
            old_link,
            *result["created"],
        ]
    )
    assert request["linked_stories"] == [old_link]
    assert fields["note"] == request["note"]
    assert fields["proposed_scope_text"] == request["proposed_scope_text"]


@pytest.mark.parametrize(
    "status", ["Draft", "Submitted", "Under Review", "Rejected", "Withdrawn", ""]
)
def test_create_stories_requires_approved_request(upstream, status):
    request, _, create, write = upstream
    request["status"] = status
    with pytest.raises(
        conversion.ScopeChangeNotApprovedError, match=f"current: {status or 'Unknown'}"
    ):
        asyncio.run(
            conversion.create_stories_for_change_request("scr-1", [{"title": "New"}])
        )
    create.assert_not_awaited()
    write.assert_not_awaited()


def test_create_stories_rejects_missing_request(upstream):
    _, read, create, write = upstream
    read.return_value = None
    with pytest.raises(UpstreamError, match="change request not found"):
        asyncio.run(
            conversion.create_stories_for_change_request("missing", [{"title": "New"}])
        )
    create.assert_not_awaited()
    write.assert_not_awaited()


def test_create_stories_rejects_blank_request_id(upstream):
    _, read, create, write = upstream
    with pytest.raises(ValueError, match="request_id is required"):
        asyncio.run(
            conversion.create_stories_for_change_request("  ", [{"title": "New"}])
        )
    read.assert_not_awaited()
    create.assert_not_awaited()
    write.assert_not_awaited()


@pytest.mark.parametrize(
    ("stories", "message"),
    [
        ([], "at least one story is required"),
        ({}, "at least one story is required"),
        ([{"title": "Valid"}, None], "story 2 must be an object"),
        ([{"title": "Valid"}, {"title": "  "}], "story 2 title is required"),
        *[
            (
                [
                    {"title": "Valid"},
                    {"title": "Invalid priority", "priority": priority},
                ],
                "story priority must be between 1 and 4",
            )
            for priority in (0, 5, "2", True)
        ],
    ],
)
def test_create_stories_validates_entire_batch_before_creating(
    upstream, stories, message
):
    _, _, create, write = upstream
    with pytest.raises(ValueError, match=message):
        asyncio.run(conversion.create_stories_for_change_request("scr-1", stories))
    create.assert_not_awaited()
    write.assert_not_awaited()


@pytest.mark.parametrize(
    ("failure", "message"),
    [
        (
            RuntimeError("issue store down"),
            "failed to create story 2: issue store down",
        ),
        ({"identifier": " "}, "story 2 creation returned no identifier"),
        (None, "story 2 creation returned no identifier"),
    ],
)
def test_create_stories_persists_partial_links(upstream, failure, message):
    request, _, create, write = upstream
    old_link = {"identifier": "COM-9", "title": "Old"}
    request["linked_stories"] = [old_link]
    create.side_effect = [{"identifier": "COM-101"}, failure]
    with pytest.raises(UpstreamError, match=message):
        asyncio.run(
            conversion.create_stories_for_change_request(
                "scr-1", [{"title": "First"}, {"title": "Second"}, {"title": "Third"}]
            )
        )
    assert create.await_count == 2
    assert write.await_count == 1
    assert write.await_args.args == (conversion.CHANGE_REQUESTS_APP, "scr-1")
    assert [
        link["identifier"] for link in write.await_args.kwargs["linked_stories"]
    ] == ["COM-9", "COM-101"]


def test_create_stories_preserves_creation_error_if_partial_write_fails(
    upstream, caplog
):
    _, _, create, write = upstream
    create.side_effect = [{"identifier": "COM-101"}, RuntimeError("issue store down")]
    write.side_effect = RuntimeError("clio down")
    with pytest.raises(
        UpstreamError, match="failed to create story 2: issue store down"
    ):
        asyncio.run(
            conversion.create_stories_for_change_request(
                "scr-1", [{"title": "First"}, {"title": "Second"}]
            )
        )
    assert "failed to persist partial story links" in caplog.text


def test_create_stories_does_not_write_if_first_creation_fails(upstream):
    _, _, create, write = upstream
    create.side_effect = RuntimeError("issue store down")
    with pytest.raises(
        UpstreamError, match="failed to create story 1: issue store down"
    ):
        asyncio.run(
            conversion.create_stories_for_change_request("scr-1", [{"title": "New"}])
        )
    write.assert_not_awaited()


def test_create_stories_reports_final_write_failure(upstream):
    _, _, _, write = upstream
    write.side_effect = RuntimeError("clio down")
    with pytest.raises(UpstreamError, match="failed to persist linked stories"):
        asyncio.run(
            conversion.create_stories_for_change_request("scr-1", [{"title": "New"}])
        )


def test_story_origin_helpers():
    assert conversion.origin_label(" scr-1 ") == "scope-change:scr-1"
    assert conversion.story_description_with_origin(
        "  Description  ", "scr-1", "  Acceptance  "
    ) == (
        "Description\n\n## Acceptance criteria\nAcceptance\n\n"
        "Originating scope change request: scr-1"
    )
    assert (
        conversion.story_description_with_origin(" ", "scr-1", " ")
        == "Originating scope change request: scr-1"
    )
