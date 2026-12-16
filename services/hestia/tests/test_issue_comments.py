import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import issue_client
import linear_client
import mnemosyne_client
import pytest
from athena_client import UpstreamError
from config import settings

ISSUE = "COM-997"
BODY = "hello"
ISSUE_FOUND = {"data": {"issues": {"nodes": [{"id": "uuid-1"}]}}}


@pytest.fixture
def mock_post(monkeypatch):
    monkeypatch.setattr(settings, "mnemosyne_api_key", "k")
    monkeypatch.setattr(settings, "linear_api_key", "k")
    with patch.object(httpx, "AsyncClient") as client:
        post = AsyncMock()
        client.return_value.__aenter__.return_value.post = post
        yield post


def test_mnemosyne_add_comment(mock_post):
    record = {"id": "c1", "body": BODY}
    mock_post.return_value = httpx.Response(201, json=record)

    assert asyncio.run(mnemosyne_client.add_comment(ISSUE, BODY)) == record
    mock_post.assert_awaited_once()
    args, kwargs = mock_post.await_args
    assert args[0].endswith(f"/api/v1/issues/{ISSUE}/comments")
    assert kwargs["json"] == {"body": BODY}
    assert kwargs["headers"]["X-API-Key"] == "k"


def test_mnemosyne_comment_http_error(mock_post):
    mock_post.return_value = httpx.Response(500)
    with pytest.raises(UpstreamError, match="mnemosyne returned 500"):
        asyncio.run(mnemosyne_client.add_comment(ISSUE, BODY))


def test_linear_add_comment(mock_post):
    mock_post.side_effect = [
        httpx.Response(200, json=ISSUE_FOUND),
        httpx.Response(
            200, json={"data": {"commentCreate": {"comment": {"id": "c1"}}}}
        ),
    ]
    assert asyncio.run(linear_client.add_comment(ISSUE, BODY)) == {
        "identifier": ISSUE,
        "comment_id": "c1",
        "body": BODY,
    }
    lookup, mutation = mock_post.await_args_list
    assert 'key: { eq: "COM" }' in lookup.kwargs["json"]["query"]
    assert "number: { eq: 997 }" in lookup.kwargs["json"]["query"]
    assert "commentCreate" in mutation.kwargs["json"]["query"]
    assert mutation.kwargs["json"]["variables"] == {"issueId": "uuid-1", "body": BODY}
    for request in (lookup, mutation):
        assert request.args == ("https://api.linear.app/graphql",)
        assert request.kwargs["headers"] == {
            "Authorization": "k",
            "Content-Type": "application/json",
        }


@pytest.mark.parametrize(
    ("backend", "key", "message"),
    [
        (linear_client, "linear_api_key", "LINEAR_API_KEY not set"),
        (mnemosyne_client, "mnemosyne_api_key", "MNEMOSYNE_API_KEY not set"),
    ],
)
def test_missing_comment_api_key(backend, key, message, monkeypatch, mock_post):
    monkeypatch.setattr(settings, key, "")
    with pytest.raises(UpstreamError, match=message):
        asyncio.run(backend.add_comment(ISSUE, BODY))
    mock_post.assert_not_awaited()


def test_linear_comment_invalid_identifier(mock_post):
    with pytest.raises(UpstreamError, match="invalid linear identifier"):
        asyncio.run(linear_client.add_comment("COM-no-number", BODY))
    mock_post.assert_not_awaited()


def test_linear_comment_missing_issue(mock_post):
    mock_post.return_value = httpx.Response(
        200, json={"data": {"issues": {"nodes": []}}}
    )
    with pytest.raises(UpstreamError, match=f"issue {ISSUE} not found"):
        asyncio.run(linear_client.add_comment(ISSUE, BODY))
    mock_post.assert_awaited_once()


@pytest.mark.parametrize("stage", [0, 1], ids=["lookup", "mutation"])
@pytest.mark.parametrize(
    ("status", "data", "message"),
    [
        (503, None, "linear returned 503"),
        (200, {"errors": [{"message": "failed"}]}, "linear graphql returned errors"),
    ],
)
def test_linear_comment_http_and_graphql_errors(
    mock_post, stage, status, data, message
):
    mock_post.side_effect = [httpx.Response(200, json=ISSUE_FOUND)] * stage + [
        httpx.Response(status, json=data)
    ]
    with pytest.raises(UpstreamError, match=message):
        asyncio.run(linear_client.add_comment(ISSUE, BODY))
    assert mock_post.await_count == stage + 1


def test_linear_comment_rejected_by_mutation(mock_post):
    mock_post.side_effect = [
        httpx.Response(200, json=ISSUE_FOUND),
        httpx.Response(200, json={"data": {"commentCreate": {"success": False}}}),
    ]
    with pytest.raises(UpstreamError, match="linear comment creation failed"):
        asyncio.run(linear_client.add_comment(ISSUE, BODY))


def test_issue_comment_delegates_to_selected_store():
    record = {"id": "c1", "body": BODY}
    store = MagicMock(add_comment=AsyncMock(return_value=record))
    with patch.object(issue_client, "_selected", return_value=store):
        assert asyncio.run(issue_client.add_comment(ISSUE, BODY)) == record
    store.add_comment.assert_awaited_once_with(ISSUE, BODY)
