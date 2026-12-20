import asyncio
import inspect
import logging
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException
from starlette.requests import Request

import main
import models
import service


def make_request(actor: str = "elara") -> Request:
    return Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/v1/issues",
            "headers": [(b"x-actor", actor.encode())],
            "query_string": b"",
            "state": {},
        }
    )


def invoke(body: models.IssueCreateRequest, request: Request) -> models.CreateIssueResponse:
    handler = AsyncMock(side_effect=main.create_issue)
    return asyncio.run(handler(body, request))


def test_create_issue_is_async():
    assert inspect.iscoroutinefunction(main.create_issue)


@pytest.mark.parametrize("profile", ["admin", "completeautomate", "vimalmenon"])
def test_create_issue_accepts_allowlisted_profile(profile):
    labels = [f"profile:{profile}", "Backend"]
    body = models.IssueCreateRequest(title="Story", labels=labels)
    with patch.object(
        service,
        "create_issue",
        return_value={"identifier": "COM-1", "url": None, "created_by": "elara"},
    ) as create_mock:
        response = invoke(body, make_request())

    assert isinstance(response, models.CreateIssueResponse)
    assert response.identifier == "COM-1"
    create_mock.assert_called_once_with("Story", "", None, None, actor="elara", labels=labels)


@pytest.mark.parametrize(
    ("labels", "message"),
    [
        ([], "exactly one profile label"),
        (["profile:admin", "profile:vimalmenon"], "multiple profile labels"),
        (["profile:mobile"], "unknown profile 'mobile'"),
    ],
    ids=["missing-profile", "multiple-profiles", "unknown-profile"],
)
def test_create_issue_rejects_invalid_profile_labels(labels, message, caplog):
    body = models.IssueCreateRequest(title="Story", labels=labels)
    with (
        patch.object(service, "create_issue") as create_mock,
        caplog.at_level(logging.ERROR, logger="main"),
        pytest.raises(HTTPException) as excinfo,
    ):
        invoke(body, make_request())

    assert excinfo.value.status_code == 422
    detail = excinfo.value.detail
    assert message in detail
    create_mock.assert_not_called()
    assert ("main", logging.ERROR, f"create_issue profile label validation failed: {detail}") in (
        caplog.record_tuples
    )
