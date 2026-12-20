import asyncio
import inspect
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import issue_client
import linear_client
import mnemosyne_client
import pytest
from athena_client import UpstreamError
from config import settings
from sophia_models import BacklogItem


@pytest.mark.parametrize(
    "name",
    [
        "get_backlog",
        "create_issue",
        "update_state",
        "delete_issue",
        "get_issue",
        "update_issue",
        "update_priority",
        "find_user_by_email",
        "update_assignee",
    ],
)
def test_function_signatures_match(name):
    linear = inspect.signature(getattr(linear_client, name))
    mnemosyne = inspect.signature(getattr(mnemosyne_client, name))
    extras = {
        "get_backlog": {"strict", "state", "label", "compact"},
        "update_issue": {
            "parent_id",
            "invalidate_qa",
            "qa_specs_revision",
            "expected_qa_specs_revision",
        },
    }.get(name, set())
    assert set(mnemosyne.parameters) - set(linear.parameters) == extras
    for key in extras:
        param = mnemosyne.parameters[key]
        assert param.kind == inspect.Parameter.KEYWORD_ONLY
        assert param.default is not inspect.Parameter.empty
    assert linear == mnemosyne.replace(
        parameters=[p for p in mnemosyne.parameters.values() if p.name not in extras]
    )


def test_get_backlog_shape_parity(monkeypatch):
    monkeypatch.setattr(mnemosyne_client.settings, "mnemosyne_api_key", "test-key")
    monkeypatch.setattr(mnemosyne_client.settings, "groom_scope_label", "")
    response = MagicMock(
        status_code=200,
        json=MagicMock(
            return_value={
                "items": [
                    {
                        "identifier": "COM-1",
                        "title": "T",
                        "description": "",
                        "created_at": "2026-12-16T00:00:00+00:00",
                        "created_by": "elara",
                        "started_at": None,
                        "completed_at": None,
                        "state": "Backlog",
                        "priority": 2,
                        "assignee": None,
                        "parent": None,
                        "url": None,
                        "labels": [],
                    }
                ],
                "total": 1,
                "next_cursor": None,
            }
        ),
    )

    with patch("mnemosyne_client.httpx.AsyncClient") as mock_client:
        get = AsyncMock(return_value=response)
        mock_client.return_value.__aenter__.return_value.get = get
        items = asyncio.run(mnemosyne_client.get_backlog())

    assert get.await_args.kwargs["params"] == {"limit": 10000}
    assert len(items) == 1
    assert set(items[0].keys()) == {
        "identifier",
        "title",
        "description",
        "created_at",
        "created_by",
        "started_at",
        "completed_at",
        "state",
        "priority",
        "assignee",
        "parent",
        "url",
        "labels",
    }
    assert items[0]["created_by"] == "elara"
    assert BacklogItem(**items[0]).model_dump()["created_by"] == "elara"


def test_get_backlog_paginates(monkeypatch):
    monkeypatch.setattr(mnemosyne_client.settings, "mnemosyne_api_key", "test-key")
    monkeypatch.setattr(mnemosyne_client.settings, "groom_scope_label", "")
    page1 = MagicMock(
        status_code=200,
        json=MagicMock(
            return_value={
                "items": [{"identifier": "COM-1", "title": "T"}],
                "total": 600,
                "next_cursor": "opaque-cursor",
            }
        ),
    )
    page2 = MagicMock(
        status_code=200,
        json=MagicMock(
            return_value={
                "items": [{"identifier": "COM-2", "title": "U"}],
                "total": 2,
                "next_cursor": None,
            }
        ),
    )

    with patch("mnemosyne_client.httpx.AsyncClient") as mock_client:
        get = AsyncMock(side_effect=[page1, page2])
        mock_client.return_value.__aenter__.return_value.get = get
        items = asyncio.run(mnemosyne_client.get_backlog(state="In Progress"))

    assert len(items) == 2
    assert [item["identifier"] for item in items] == ["COM-1", "COM-2"]
    assert [call.kwargs["params"] for call in get.await_args_list] == [
        {"limit": 10000, "state": "In Progress"},
        {"limit": 10000, "state": "In Progress", "cursor": "opaque-cursor"},
    ]


def test_get_backlog_compact_requests_lean_pages_and_returns_one_large_page(
    monkeypatch,
):
    monkeypatch.setattr(settings, "mnemosyne_api_key", "test-key")
    monkeypatch.setattr(settings, "groom_scope_label", "")
    epic = {
        "identifier": "COM-6682",
        "title": "Epic",
        "state": "Grooming",
        "parent": None,
        "created_at": "2026-12-16T00:00:00+00:00",
        "labels": ["profile:admin"],
    }
    page = httpx.Response(
        200, json={"items": [epic], "total": 5860, "next_cursor": None}
    )
    with patch("mnemosyne_client.httpx.AsyncClient") as mock_client:
        get = AsyncMock(return_value=page)
        mock_client.return_value.__aenter__.return_value.get = get
        items = asyncio.run(mnemosyne_client.get_backlog(compact=True))

    assert items == [epic]
    get.assert_awaited_once()
    assert get.await_args.kwargs["params"] == {"limit": 10000, "compact": "true"}


def test_get_backlog_compact_keeps_cursor_fallback_for_multi_page(monkeypatch):
    monkeypatch.setattr(settings, "mnemosyne_api_key", "test-key")
    monkeypatch.setattr(settings, "groom_scope_label", "")
    issues = [{"identifier": f"COM-{i}", "title": f"Issue {i}"} for i in range(1, 4)]
    pages = [
        httpx.Response(200, json={"items": [issue], "next_cursor": cursor})
        for issue, cursor in zip(issues, ("cursor1", "cursor2", None))
    ]
    with patch("mnemosyne_client.httpx.AsyncClient") as mock_client:
        get = AsyncMock(side_effect=pages)
        mock_client.return_value.__aenter__.return_value.get = get
        items = asyncio.run(mnemosyne_client.get_backlog(compact=True))

    assert items == issues
    assert [call.kwargs["params"] for call in get.await_args_list] == [
        {"limit": 10000, "compact": "true"},
        {"limit": 10000, "compact": "true", "cursor": "cursor1"},
        {"limit": 10000, "compact": "true", "cursor": "cursor2"},
    ]


def test_get_backlog_scopes_to_groom_scope_label(monkeypatch):
    """GROOM_SCOPE_LABEL narrows the board read so a sweep stays short."""
    monkeypatch.setattr(mnemosyne_client.settings, "mnemosyne_api_key", "test-key")
    monkeypatch.setattr(
        mnemosyne_client.settings, "groom_scope_label", "dynamo-migration"
    )
    page = MagicMock(
        status_code=200,
        json=MagicMock(
            return_value={
                "items": [{"identifier": "COM-5326", "title": "T"}],
                "total": 1,
                "next_cursor": None,
            }
        ),
    )

    with patch("mnemosyne_client.httpx.AsyncClient") as mock_client:
        get = AsyncMock(side_effect=[page])
        mock_client.return_value.__aenter__.return_value.get = get
        items = asyncio.run(mnemosyne_client.get_backlog())

    assert [item["identifier"] for item in items] == ["COM-5326"]
    assert get.await_args_list[0].kwargs["params"] == {
        "limit": 10000,
        "label": "dynamo-migration",
    }


def test_get_backlog_retries_a_page_that_times_out(monkeypatch):
    """A single slow Mnemosyne page must not abort the backlog read."""
    monkeypatch.setattr(mnemosyne_client.settings, "mnemosyne_api_key", "test-key")
    page = MagicMock(
        status_code=200,
        json=MagicMock(
            return_value={
                "items": [{"identifier": "COM-1", "title": "T"}],
                "total": 1,
                "next_cursor": None,
            }
        ),
    )
    with (
        patch("mnemosyne_client.httpx.AsyncClient") as mock_client,
        patch("mnemosyne_client.asyncio.sleep", new=AsyncMock()) as slept,
    ):
        mock_client.return_value.__aenter__.return_value.get = AsyncMock(
            side_effect=[httpx.ReadTimeout(""), page]
        )
        items = asyncio.run(mnemosyne_client.get_backlog())

    assert [item["identifier"] for item in items] == ["COM-1"]
    assert slept.await_count == 1


def test_get_backlog_names_the_failure_when_pages_keep_timing_out(monkeypatch):
    """Persistent timeouts raise UpstreamError with a message, not an empty one."""
    monkeypatch.setattr(mnemosyne_client.settings, "mnemosyne_api_key", "test-key")
    with (
        patch("mnemosyne_client.httpx.AsyncClient") as mock_client,
        patch("mnemosyne_client.asyncio.sleep", new=AsyncMock()),
    ):
        mock_client.return_value.__aenter__.return_value.get = AsyncMock(
            side_effect=httpx.ReadTimeout("")
        )
        with pytest.raises(UpstreamError) as excinfo:
            asyncio.run(mnemosyne_client.get_backlog())

    message = str(excinfo.value)
    assert "cursor None" in message
    assert "3 attempts" in message
    assert "ReadTimeout" in message


def test_linear_backlog_includes_children_from_later_pages(monkeypatch):
    monkeypatch.setattr(linear_client.settings, "linear_api_key", "test-key")
    post = AsyncMock(
        side_effect=[
            MagicMock(
                status_code=200,
                json=lambda: {
                    "data": {
                        "issues": {
                            "nodes": [{"identifier": "COM-1"}],
                            "pageInfo": {"hasNextPage": True, "endCursor": "next"},
                        }
                    }
                },
            ),
            MagicMock(
                status_code=200,
                json=lambda: {
                    "data": {
                        "issues": {
                            "nodes": [
                                {
                                    "identifier": "COM-2",
                                    "parent": {"identifier": "COM-1"},
                                }
                            ],
                            "pageInfo": {"hasNextPage": False},
                        }
                    }
                },
            ),
        ]
    )
    with patch("linear_client.httpx.AsyncClient") as mock_client:
        mock_client.return_value.__aenter__.return_value.post = post
        items = asyncio.run(linear_client.get_backlog())

    assert post.call_args.kwargs["json"]["variables"] == {"cursor": "next"}
    assert [(item["identifier"], item["parent"]) for item in items] == [
        ("COM-1", None),
        ("COM-2", "COM-1"),
    ]


def test_get_issue_shape_parity(monkeypatch):
    monkeypatch.setattr(mnemosyne_client.settings, "mnemosyne_api_key", "test-key")
    response = MagicMock(
        status_code=200,
        json=MagicMock(
            return_value={
                "identifier": "COM-1",
                "title": "T",
                "description": "D",
                "created_at": "c",
                "created_by": "elara",
                "state": "Todo",
                "assignee": "Alice",
                "parent": "COM-10",
                "started_at": "2026-12-20T23:00:00Z",
                "completed_at": None,
                "picked_at": "2026-12-20T23:00:00Z",
                "finished_at": None,
                "acceptance_criteria": "- criterion",
            }
        ),
    )

    with patch("mnemosyne_client.httpx.AsyncClient") as mock_client:
        mock_client.return_value.__aenter__.return_value.get = AsyncMock(
            return_value=response
        )
        result = asyncio.run(mnemosyne_client.get_issue("COM-1"))

    assert set(result.keys()) == {
        "identifier",
        "title",
        "description",
        "created_at",
        "created_by",
        "completed_at",
        "state",
        "assignee_id",
        "assignee",
        "parent",
        "started_at",
        "picked_at",
        "finished_at",
        "acceptance_criteria",
    }
    assert result["assignee_id"] is None
    assert result["created_by"] == "elara"
    assert result["parent"] == "COM-10"
    assert result["started_at"] == "2026-12-20T23:00:00Z"
    assert result["picked_at"] == "2026-12-20T23:00:00Z"
    assert result["finished_at"] is None
    assert result["acceptance_criteria"] == "- criterion"


def test_issue_store_flag_selects_client(monkeypatch):
    monkeypatch.setattr(settings, "issue_store", "mnemosyne")
    assert issue_client._selected() is mnemosyne_client

    monkeypatch.setattr(settings, "issue_store", "linear")
    assert issue_client._selected() is linear_client


def test_missing_key_fail_soft(monkeypatch):
    monkeypatch.setattr(mnemosyne_client.settings, "mnemosyne_api_key", "")
    assert asyncio.run(mnemosyne_client.get_backlog()) == []


def test_create_issue(monkeypatch):
    monkeypatch.setattr(mnemosyne_client.settings, "mnemosyne_api_key", "test-key")
    response = MagicMock(
        status_code=201,
        json=MagicMock(return_value={"identifier": "COM-1", "url": None}),
    )

    with patch("mnemosyne_client.httpx.AsyncClient") as mock_client:
        mock_client.return_value.__aenter__.return_value.post = AsyncMock(
            return_value=response
        )
        result = asyncio.run(mnemosyne_client.create_issue("T", "d", 2, "COM-146"))

    assert result == {"identifier": "COM-1", "url": None}


def test_update_state(monkeypatch):
    monkeypatch.setattr(mnemosyne_client.settings, "mnemosyne_api_key", "test-key")
    response = MagicMock(
        status_code=200,
        json=MagicMock(return_value={"identifier": "COM-1", "state": "In Progress"}),
    )

    with patch("mnemosyne_client.httpx.AsyncClient") as mock_client:
        mock_client.return_value.__aenter__.return_value.post = AsyncMock(
            return_value=response
        )
        result = asyncio.run(mnemosyne_client.update_state("COM-1", "In Progress"))

    assert result == {"identifier": "COM-1", "state": "In Progress"}


@pytest.mark.parametrize(
    "evidence", [None, "https://ci.example.com/42", ["https://ci.example.com/42"]]
)
def test_record_qa_review_posts_payload_and_returns_response(monkeypatch, evidence):
    monkeypatch.setattr(settings, "mnemosyne_api_key", "test-key")
    monkeypatch.setattr(settings, "mnemosyne_qa_api_key", "qa-key")
    monkeypatch.setattr(settings, "mnemosyne_svc_url", "http://mnemosyne.test/")
    data = {"identifier": "COM-1", "verdict": "fail", "state": "In Progress"}
    post = AsyncMock(return_value=httpx.Response(200, json=data))
    with patch("mnemosyne_client.httpx.AsyncClient") as client:
        client.return_value.__aenter__.return_value.post = post
        result = asyncio.run(
            mnemosyne_client.record_qa_review(
                "COM-1", "fail", "Fix retries", evidence, submission_token="version"
            )
        )
    assert result == data
    post.assert_awaited_once_with(
        "http://mnemosyne.test/api/v1/issues/COM-1/qa-review",
        json={
            "verdict": "fail",
            "findings": "Fix retries",
            "evidence": evidence or [],
            "reviewer": "quality-analyst",
            "submission_token": "version",
        },
        headers={
            "X-API-Key": "test-key",
            "Content-Type": "application/json",
            "X-QA-API-Key": "qa-key",
        },
    )


@pytest.mark.parametrize(
    "response, error",
    [
        (
            httpx.Response(422, json={"detail": "issue must be In Review"}),
            "422.*In Review",
        ),
        (httpx.Response(503), "mnemosyne returned 503$"),
        (httpx.ConnectError("unavailable"), "QA review request failed: unavailable"),
    ],
)
def test_record_qa_review_raises_upstream_error(monkeypatch, response, error):
    monkeypatch.setattr(settings, "mnemosyne_api_key", "test-key")
    monkeypatch.setattr(settings, "mnemosyne_qa_api_key", "qa-key")
    with patch("mnemosyne_client.httpx.AsyncClient") as client:
        client.return_value.__aenter__.return_value.post = (
            AsyncMock(side_effect=response)
            if isinstance(response, Exception)
            else AsyncMock(return_value=response)
        )
        with pytest.raises(UpstreamError, match=error):
            asyncio.run(
                mnemosyne_client.record_qa_review(
                    "COM-1", "pass", submission_token="version"
                )
            )


def test_record_qa_review_requires_api_key(monkeypatch):
    monkeypatch.setattr(settings, "mnemosyne_api_key", "")
    with pytest.raises(UpstreamError, match="MNEMOSYNE_API_KEY not set"):
        asyncio.run(mnemosyne_client.record_qa_review("COM-1", "pass"))


@pytest.mark.parametrize("store", ["mnemosyne", "linear"])
def test_record_qa_review_dispatches_to_selected_store(monkeypatch, store):
    monkeypatch.setattr(settings, "issue_store", store)
    backend = mnemosyne_client if store == "mnemosyne" else linear_client
    result = {"identifier": "COM-1", "verdict": "fail"}
    mock = AsyncMock(return_value=result)
    monkeypatch.setattr(backend, "record_qa_review", mock)
    args = ("COM-1", "fail", "Fix retries", ["https://ci.example.com/42"], "qa-agent")
    assert (
        asyncio.run(issue_client.record_qa_review(*args, submission_token="version"))
        == result
    )
    kwargs = {"submission_token": "version"} if store == "mnemosyne" else {}
    mock.assert_awaited_once_with(*args, **kwargs)


def test_linear_qa_review_fallback_needs_no_api_key_or_network(monkeypatch):
    monkeypatch.setattr(settings, "linear_api_key", "")
    with patch("linear_client.httpx.AsyncClient") as client:
        assert asyncio.run(linear_client.record_qa_review("COM-1", "pass")) == {
            "identifier": "COM-1",
            "verdict": "pass",
        }
    client.assert_not_called()


def test_delete_issue(monkeypatch):
    monkeypatch.setattr(mnemosyne_client.settings, "mnemosyne_api_key", "test-key")
    response = MagicMock(
        status_code=200,
        json=MagicMock(return_value={"identifier": "COM-1", "deleted": True}),
    )

    with patch("mnemosyne_client.httpx.AsyncClient") as mock_client:
        mock_client.return_value.__aenter__.return_value.delete = AsyncMock(
            return_value=response
        )
        result = asyncio.run(mnemosyne_client.delete_issue("COM-1"))

    assert result == {"identifier": "COM-1", "deleted": True}


def test_update_issue(monkeypatch):
    monkeypatch.setattr(mnemosyne_client.settings, "mnemosyne_api_key", "test-key")
    response = MagicMock(
        status_code=200,
        json=MagicMock(return_value={"identifier": "COM-1", "title": "New"}),
    )

    with patch("mnemosyne_client.httpx.AsyncClient") as mock_client:
        mock_client.return_value.__aenter__.return_value.patch = AsyncMock(
            return_value=response
        )
        result = asyncio.run(mnemosyne_client.update_issue("COM-1", "New", "New desc"))

    assert result == {"identifier": "COM-1", "title": "New"}


def test_update_issue_noop(monkeypatch):
    monkeypatch.setattr(mnemosyne_client.settings, "mnemosyne_api_key", "test-key")
    assert asyncio.run(mnemosyne_client.update_issue("COM-1")) == {
        "identifier": "COM-1"
    }


def test_update_issue_routes_parent_only_patch_to_mnemosyne(monkeypatch):
    monkeypatch.setattr(issue_client.settings, "issue_store", "mnemosyne")
    monkeypatch.setattr(mnemosyne_client.settings, "mnemosyne_api_key", "test-key")
    result = {"identifier": "COM-1", "title": "Keep"}
    patch_issue = AsyncMock(
        return_value=MagicMock(status_code=200, json=lambda: result)
    )
    with patch("mnemosyne_client.httpx.AsyncClient") as mock_client:
        mock_client.return_value.__aenter__.return_value.patch = patch_issue
        assert (
            asyncio.run(issue_client.update_issue("COM-1", parent_id="COM-2")) == result
        )

    patch_issue.assert_awaited_once()
    assert patch_issue.await_args.args[0].endswith("/api/v1/issues/COM-1")
    assert patch_issue.await_args.kwargs["json"] == {"parent_id": "COM-2"}


def test_update_issue_rejects_parent_change_on_linear(monkeypatch):
    monkeypatch.setattr(issue_client.settings, "issue_store", "linear")
    with pytest.raises(ValueError, match="require the Mnemosyne issue backend"):
        asyncio.run(issue_client.update_issue("COM-1", parent_id="COM-2"))


def test_update_priority(monkeypatch):
    monkeypatch.setattr(mnemosyne_client.settings, "mnemosyne_api_key", "test-key")
    response = MagicMock(
        status_code=200,
        json=MagicMock(return_value={"identifier": "COM-1", "priority": 4}),
    )

    with patch("mnemosyne_client.httpx.AsyncClient") as mock_client:
        mock_client.return_value.__aenter__.return_value.post = AsyncMock(
            return_value=response
        )
        result = asyncio.run(mnemosyne_client.update_priority("COM-1", 4))

    assert result == {"identifier": "COM-1", "priority": 4}


def test_find_user_by_email_found(monkeypatch):
    monkeypatch.setattr(mnemosyne_client.settings, "mnemosyne_api_key", "test-key")
    response = MagicMock(
        status_code=200,
        json=MagicMock(
            return_value={"id": "a@x.com", "name": "Alice", "email": "a@x.com"}
        ),
    )

    with patch("mnemosyne_client.httpx.AsyncClient") as mock_client:
        mock_client.return_value.__aenter__.return_value.get = AsyncMock(
            return_value=response
        )
        result = asyncio.run(mnemosyne_client.find_user_by_email("a@x.com"))

    assert result == {"id": "a@x.com", "name": "Alice", "email": "a@x.com"}


def test_find_user_by_email_not_found(monkeypatch):
    monkeypatch.setattr(mnemosyne_client.settings, "mnemosyne_api_key", "test-key")
    response = MagicMock(status_code=404, json=MagicMock(return_value={}))

    with patch("mnemosyne_client.httpx.AsyncClient") as mock_client:
        mock_client.return_value.__aenter__.return_value.get = AsyncMock(
            return_value=response
        )
        result = asyncio.run(mnemosyne_client.find_user_by_email("a@x.com"))

    assert result == {}


def test_update_assignee(monkeypatch):
    monkeypatch.setattr(mnemosyne_client.settings, "mnemosyne_api_key", "test-key")
    response = MagicMock(
        status_code=200,
        json=MagicMock(return_value={"identifier": "COM-1", "assignee": "Alice"}),
    )

    with patch("mnemosyne_client.httpx.AsyncClient") as mock_client:
        mock_client.return_value.__aenter__.return_value.post = AsyncMock(
            return_value=response
        )
        result = asyncio.run(mnemosyne_client.update_assignee("COM-1", "a@x.com"))

    assert result == {"identifier": "COM-1", "assignee": "Alice"}


def test_mutation_missing_key_raises(monkeypatch):
    monkeypatch.setattr(mnemosyne_client.settings, "mnemosyne_api_key", "")

    with pytest.raises(UpstreamError):
        asyncio.run(mnemosyne_client.create_issue("T"))


def test_import_issues(monkeypatch):
    monkeypatch.setattr(mnemosyne_client.settings, "mnemosyne_api_key", "test-key")
    response = MagicMock(
        status_code=200,
        json=MagicMock(return_value={"imported": 2, "updated": 0, "total": 2}),
    )

    with patch("mnemosyne_client.httpx.AsyncClient") as mock_client:
        mock_client.return_value.__aenter__.return_value.post = AsyncMock(
            return_value=response
        )
        result = asyncio.run(
            mnemosyne_client.import_issues(
                [{"identifier": "COM-1"}, {"identifier": "COM-2"}]
            )
        )

    assert result == {"imported": 2, "updated": 0, "total": 2}


def test_import_issues_missing_key_raises(monkeypatch):
    monkeypatch.setattr(mnemosyne_client.settings, "mnemosyne_api_key", "")

    with pytest.raises(UpstreamError):
        asyncio.run(mnemosyne_client.import_issues([]))


def test_wrappers_delegate(monkeypatch):
    stub = MagicMock()
    stub.get_backlog = AsyncMock(return_value="get_backlog")
    stub.create_issue = AsyncMock(return_value="create_issue")
    stub.update_state = AsyncMock(return_value="update_state")
    stub.delete_issue = AsyncMock(return_value="delete_issue")
    stub.get_issue = AsyncMock(return_value="get_issue")
    stub.update_issue = AsyncMock(return_value="update_issue")
    stub.update_priority = AsyncMock(return_value="update_priority")
    stub.find_user_by_email = AsyncMock(return_value="find_user_by_email")
    stub.update_assignee = AsyncMock(return_value="update_assignee")
    monkeypatch.setattr(issue_client, "_selected", lambda: stub)

    assert asyncio.run(issue_client.get_backlog()) == "get_backlog"
    assert asyncio.run(issue_client.create_issue("T")) == "create_issue"
    assert asyncio.run(issue_client.update_state("COM-1", "Done")) == "update_state"
    assert asyncio.run(issue_client.delete_issue("COM-1")) == "delete_issue"
    assert asyncio.run(issue_client.get_issue("COM-1")) == "get_issue"
    assert asyncio.run(issue_client.update_issue("COM-1", "T")) == "update_issue"
    assert asyncio.run(issue_client.update_priority("COM-1", 2)) == "update_priority"
    assert (
        asyncio.run(issue_client.find_user_by_email("a@x.com")) == "find_user_by_email"
    )
    assert (
        asyncio.run(issue_client.update_assignee("COM-1", "a@x.com"))
        == "update_assignee"
    )


def test_issue_client_get_backlog_compact_only_for_mnemosyne(monkeypatch):
    for backend in (mnemosyne_client, linear_client):
        name = backend.__name__.removesuffix("_client")
        monkeypatch.setattr(settings, "issue_store", name)
        backlog = AsyncMock(return_value=[{"identifier": "COM-1"}])
        monkeypatch.setattr(backend, "get_backlog", backlog)

        assert asyncio.run(issue_client.get_backlog(compact=True)) == [
            {"identifier": "COM-1"}
        ]
        if name == "mnemosyne":
            backlog.assert_awaited_once_with(compact=True)
        else:
            backlog.assert_awaited_once_with()
