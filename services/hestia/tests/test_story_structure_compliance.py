import asyncio
from unittest.mock import AsyncMock

import issue_client
import po
import pytest
from athena_client import UpstreamError
from story_structure import PLACEHOLDER_ACCEPTANCE_CRITERIA

CANONICAL_PATH = "/po/story-structure/compliance"
ALIAS_PATH = "/po/story-structure"


@pytest.fixture
def backlog_reads(monkeypatch):
    backlog = [
        {"identifier": " COM-100 ", "state": "Done", "labels": ["epic"]},
        {"identifier": "COM-101", "parent": " COM-100 "},
        {"identifier": "COM-102"},
        {"identifier": "COM-103", "parent": "COM-102"},
        {
            "identifier": "COM-104",
            "description": "## Acceptance Criteria\n- Legacy criteria",
        },
        {"identifier": "COM-105"},
    ]
    monkeypatch.setattr(po, "get_backlog", AsyncMock(return_value=backlog))
    monkeypatch.setattr(
        po,
        "list_story_specs",
        AsyncMock(
            return_value=[
                {
                    "identifier": "COM-100",
                    "acceptance_criteria": ["Structured criteria"],
                }
            ]
        ),
    )
    return {
        "total": len(backlog),
        "missing_acceptance_criteria": 2,
        "placeholder_acceptance_criteria": 0,
        "blocked_placeholder_acceptance_criteria": 0,
        "unparented": 2,
    }


@pytest.fixture
def no_story_writes(monkeypatch):
    mutations = []
    for name in (
        "put_item",
        "update_item_fields",
        "create_issue",
        "update_state",
        "delete_issue",
        "add_comment",
    ):
        mock = AsyncMock(name=name)
        monkeypatch.setattr(po, name, mock, raising=name != "add_comment")
        mutations.append(mock)
    monkeypatch.setattr(issue_client, "add_comment", mutations[-1])
    yield
    for mock in mutations:
        mock.assert_not_called()
        mock.assert_not_awaited()


@pytest.fixture(params=[CANONICAL_PATH, ALIAS_PATH])
def path(request):
    return request.param


def test_compliance_counts_entire_backlog(backlog_reads):
    assert asyncio.run(po.story_structure_compliance()) == backlog_reads
    po.get_backlog.assert_awaited_once_with()
    po.list_story_specs.assert_awaited_once_with(strict=True)


def test_violations_include_the_original_backlog_items(backlog_reads):
    result = asyncio.run(po.story_structure_violations())
    backlog = po.get_backlog.return_value
    assert result == {
        "total": len(backlog),
        "items": backlog,
        "missing_acceptance_criteria": [backlog[2], backlog[5]],
        "placeholder_acceptance_criteria": [],
        "blocked_placeholder_acceptance_criteria": [],
        "unparented": [backlog[4], backlog[5]],
    }


def test_compliance_reports_placeholder_only_specs(backlog_reads):
    backlog = po.get_backlog.return_value
    main, blocked = backlog[2], backlog[4]
    blocked["state"] = " blocked "
    po.list_story_specs.return_value.extend(
        {
            "identifier": item["identifier"],
            "acceptance_criteria": PLACEHOLDER_ACCEPTANCE_CRITERIA,
        }
        for item in (main, blocked)
    )
    violations = asyncio.run(po.story_structure_violations())
    assert violations["missing_acceptance_criteria"] == [main, blocked, backlog[5]]
    assert violations["placeholder_acceptance_criteria"] == [main, blocked]
    assert violations["blocked_placeholder_acceptance_criteria"] == [blocked]
    assert asyncio.run(po.story_structure_compliance()) == {
        **backlog_reads,
        "missing_acceptance_criteria": 3,
        "placeholder_acceptance_criteria": 2,
        "blocked_placeholder_acceptance_criteria": 1,
    }


def test_compliance_is_read_only(backlog_reads, no_story_writes):
    asyncio.run(po.story_structure_compliance())


def test_compliance_requires_auth(client, path, _cognito_configured):
    assert client.get(path).status_code == 401


def test_compliance_requires_admin(client, path, non_admin_headers):
    assert client.get(path, headers=non_admin_headers).status_code == 403


def test_admin_gets_read_only_counts(
    client, path, admin_headers, backlog_reads, no_story_writes
):
    response = client.get(path, headers=admin_headers)
    assert response.status_code == 200
    assert response.json() == backlog_reads


def test_compatibility_alias_is_hidden(app):
    paths = app.openapi()["paths"]
    assert CANONICAL_PATH in paths
    assert ALIAS_PATH not in paths


def test_compliance_returns_502_when_specs_are_unavailable(
    client, admin_headers, backlog_reads
):
    po.list_story_specs.side_effect = UpstreamError("specs unavailable")
    response = client.get(CANONICAL_PATH, headers=admin_headers)
    assert response.status_code == 502
    assert response.json() == {"detail": "specs unavailable"}
