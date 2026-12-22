import logging
from unittest.mock import AsyncMock, call, patch

import pytest
from athena_client import UpstreamError
from config import settings

from shared.profiles import profile_label

APPLY_PATH = "/api/v1/po/grooming/split/apply"
PO_ALIAS = "/po/grooming/split/apply"
INTERNAL_ALIAS = "/internal/grooming/split/apply"
PARENT = {
    "identifier": "COM-500",
    "title": "Big",
    "state": "Grooming",
    "priority": 2,
    "labels": ["profile:admin"],
}


@pytest.fixture
def issue_mocks():
    mocks = {
        "get_backlog": AsyncMock(return_value=[PARENT]),
        "get_allocations": AsyncMock(
            return_value={"admin": 20, "vimalmenon": 30, "completeautomate": 50}
        ),
        "create_issue": AsyncMock(),
        "update_state": AsyncMock(),
        "delete_issue": AsyncMock(),
    }
    with patch.multiple("src.main", **mocks):
        yield mocks


def test_apply_creates_only_accepted_items(client, admin_headers, issue_mocks):
    create_issue = issue_mocks["create_issue"]
    create_issue.side_effect = [{"identifier": "COM-501"}, {"identifier": "COM-502"}]

    response = client.post(
        APPLY_PATH,
        headers=admin_headers,
        json={
            "parent_identifier": "COM-500",
            "items": [
                {
                    "title": "First",
                    "description": "Scope A",
                    "acceptance_criteria": ["Check A"],
                    "size": "S",
                },
                {"title": "Second"},
            ],
        },
    )

    assert response.status_code == 200
    assert response.json() == {
        "parent": "COM-500",
        "created": ["COM-501", "COM-502"],
        "existing": [],
        "rolled_back": [],
        "skipped": [],
        "error": None,
    }
    assert create_issue.await_count == 2
    first, second = (entry.args for entry in create_issue.await_args_list)
    assert (first[0], *first[2:]) == ("First", 2, "COM-500", ["profile:admin"])
    assert "Scope A\n\n## Acceptance criteria\n- Check A" in first[1]
    assert (second[0], *second[2:]) == ("Second", 2, "COM-500", ["profile:admin"])
    assert "## Acceptance criteria\n- Implement the scoped change: Second." in second[1]
    assert "## Test Plan\n- " in second[1]
    assert issue_mocks["update_state"].await_args_list == [
        call("COM-501", "Todo"),
        call("COM-502", "Todo"),
    ]
    issue_mocks["delete_issue"].assert_not_awaited()


def test_apply_skips_existing_children_and_is_idempotent(
    client, admin_headers, issue_mocks
):
    get_backlog = issue_mocks["get_backlog"]
    create_issue = issue_mocks["create_issue"]
    first = {"identifier": "COM-501", "title": " FIRST ", "parent": "COM-500"}
    get_backlog.return_value = [PARENT, first]
    create_issue.return_value = {"identifier": "COM-502"}
    payload = {
        "parent_id": "COM-500",
        "accepted_items": [
            {"title": "First"},
            {"title": "Second"},
            {"title": " second "},
        ],
    }

    response = client.post(APPLY_PATH, headers=admin_headers, json=payload)
    assert response.status_code == 200
    assert response.json()["created"] == ["COM-502"]
    assert response.json()["existing"] == ["COM-501"]
    assert response.json()["skipped"] == [{"title": "second", "reason": "duplicate"}]

    get_backlog.return_value = [
        PARENT,
        first,
        {"identifier": "COM-502", "title": "Second", "parent_id": "COM-500"},
    ]
    response = client.post(APPLY_PATH, headers=admin_headers, json=payload)
    assert response.status_code == 200
    assert response.json()["created"] == []
    assert response.json()["existing"] == ["COM-501", "COM-502"]
    assert create_issue.await_count == 1
    assert create_issue.await_args.args[0] == "Second"
    issue_mocks["update_state"].assert_awaited_once_with("COM-502", "Todo")


def test_apply_rolls_back_created_children_on_partial_failure(
    client, admin_headers, issue_mocks, caplog
):
    issue_mocks["create_issue"].side_effect = [
        {"identifier": "COM-601"},
        UpstreamError("boom"),
    ]

    with caplog.at_level(logging.ERROR):
        response = client.post(
            APPLY_PATH,
            headers=admin_headers,
            json={
                "parent_identifier": "COM-500",
                "items": [{"title": "First"}, {"title": "Second"}],
            },
        )

    assert response.status_code == 502
    assert response.json() == {
        "detail": "boom",
        "error": "boom",
        "parent": "COM-500",
        "created": [],
        "existing": [],
        "rolled_back": ["COM-601"],
        "skipped": [],
    }
    issue_mocks["delete_issue"].assert_awaited_once_with("COM-601")
    issue_mocks["update_state"].assert_awaited_once_with("COM-601", "Todo")
    assert any(
        level == logging.ERROR
        and "grooming split apply failed for COM-500: boom" in msg
        for _, level, msg in caplog.record_tuples
    )


@pytest.mark.parametrize(
    ("failing_call", "error", "rolled_back"),
    [
        ("get_backlog", RuntimeError("db unavailable"), []),
        ("update_state", UpstreamError("state down"), ["COM-701"]),
    ],
)
def test_apply_catches_unexpected_failure_and_returns_error_response(
    client, admin_headers, issue_mocks, caplog, failing_call, error, rolled_back
):
    issue_mocks["create_issue"].return_value = {"identifier": "COM-701"}
    issue_mocks[failing_call].side_effect = error

    with caplog.at_level(logging.ERROR):
        response = client.post(
            APPLY_PATH,
            headers=admin_headers,
            json={"parent_identifier": "COM-500", "items": [{"title": "First"}]},
        )

    assert response.status_code == 502
    body = response.json()
    assert body["error"] == body["detail"] == str(error)
    assert body["created"] == []
    assert body["rolled_back"] == rolled_back
    if rolled_back:
        issue_mocks["update_state"].assert_awaited_once_with("COM-701", "Todo")
        issue_mocks["delete_issue"].assert_awaited_once_with("COM-701")
    else:
        issue_mocks["create_issue"].assert_not_awaited()
        issue_mocks["delete_issue"].assert_not_awaited()
    assert any(
        level == logging.ERROR
        and f"grooming split apply failed for COM-500: {error}" in msg
        for _, level, msg in caplog.record_tuples
    )


def test_apply_blank_parent_and_no_items(client, admin_headers, issue_mocks):
    response = client.post(
        APPLY_PATH, headers=admin_headers, json={"items": [{"title": "A"}]}
    )
    assert response.status_code == 422
    assert response.json() == {
        "detail": "parent_identifier is required",
        "error": "parent_identifier is required",
    }

    response = client.post(
        APPLY_PATH,
        headers=admin_headers,
        json={"parent_identifier": "COM-500", "items": []},
    )
    assert response.status_code == 200
    assert response.json()["parent"] == "COM-500"
    assert response.json()["created"] == []
    issue_mocks["get_backlog"].assert_not_awaited()


def test_apply_route_auth_aliases(
    app, client, admin_headers, issue_mocks, monkeypatch, request
):
    monkeypatch.setattr(settings, "api_key", "internal-secret")
    payload = {"parent_identifier": "COM-500", "items": [{"title": "First"}]}
    for path in (APPLY_PATH, PO_ALIAS):
        assert client.post(path, json=payload).status_code in (401, 403)

    for headers in ({}, {"X-API-Key": "wrong-key"}):
        response = client.post(INTERNAL_ALIAS, json=payload, headers=headers)
        assert response.status_code == 401
    for path, headers in (
        (INTERNAL_ALIAS, {"X-API-Key": "internal-secret"}),
        (PO_ALIAS, admin_headers),
    ):
        response = client.post(path, json={"parent": "COM-500"}, headers=headers)
        assert response.status_code == 200
        assert response.json()["parent"] == "COM-500"

    non_admin_headers = request.getfixturevalue("non_admin_headers")
    for path in (APPLY_PATH, PO_ALIAS):
        response = client.post(path, json=payload, headers=non_admin_headers)
        assert response.status_code == 403
    issue_mocks["create_issue"].assert_not_awaited()

    for path in (APPLY_PATH, PO_ALIAS, INTERNAL_ALIAS):
        methods = [route.methods for route in app.routes if route.path == path]
        assert methods == [{"POST"}]


def test_apply_title_and_description_normalisation(client, admin_headers, issue_mocks):
    issue_mocks["get_backlog"].return_value = [{**PARENT, "labels": ["feature:ui"]}]
    create_issue = issue_mocks["create_issue"]
    create_issue.return_value = {"identifier": "COM-501"}

    response = client.post(
        APPLY_PATH,
        headers=admin_headers,
        json={
            "items": [
                {"title": " \t "},
                {
                    "title": "  Add \t a   form ",
                    "description": "  Form scope  ",
                    "parent": " COM-500 ",
                    "priority": 3,
                },
            ]
        },
    )

    assert response.status_code == 200
    assert response.json()["parent"] == "COM-500"
    assert response.json()["created"] == ["COM-501"]
    assert response.json()["skipped"] == [{"title": " \t ", "reason": "untitled"}]
    assert create_issue.await_count == 1
    title, description, priority, parent, labels = create_issue.await_args.args
    assert (title, priority, parent, labels) == (
        "Add a form",
        3,
        "COM-500",
        [profile_label("completeautomate")],
    )
    assert description.startswith(
        "Form scope\n\n## Acceptance criteria\n- Implement the scoped change: Add a form."
    )
    assert "## Test Plan\n- " in description
