import asyncio
import logging
from unittest.mock import AsyncMock, patch

import httpx
import main
import mnemosyne_client
import pytest
from athena_client import UpstreamError


@pytest.mark.parametrize(
    ("comments", "timestamps"),
    [([], []), ([{"body": "Done"}], [{"identifier": "COM-1", "started_at": "t1"}])],
)
def test_build_retro_report_reads_issues_and_history(comments, timestamps):
    issues = [{"identifier": "COM-1", "state": "Todo"}]
    history = [{"issue_id": "COM-1", "field": "state"}]
    get_issues = AsyncMock(return_value=issues)
    get_history = AsyncMock(return_value=history)
    with (
        patch.object(main.mnemosyne_client, "get_issues", new=get_issues),
        patch.object(main.mnemosyne_client, "get_issue_history", new=get_history),
        patch.object(main.mnemosyne_client, "get_issue_comments", return_value=comments),
        patch.object(
            main.mnemosyne_client, "get_issue_timestamps", return_value=timestamps
        ),
        patch.object(
            main.retro, "build_retro_report", return_value={"groomed": 1}
        ) as builder,
    ):
        result = asyncio.run(main.build_retro_report("2026-12-18"))

    assert result["metrics"] == {"groomed": 1}
    builder.assert_called_once_with(
        issues=issues,
        history=history,
        comments=comments,
        timestamps=timestamps,
        day="2026-12-18",
    )


def test_issues_read_failure_logs_error_and_uses_safe_default(caplog):
    get_issues = AsyncMock(side_effect=RuntimeError("issues down"))
    get_history = AsyncMock(return_value=[])
    with (
        patch.object(main.mnemosyne_client, "get_issues", new=get_issues),
        patch.object(main.mnemosyne_client, "get_issue_history", new=get_history),
        patch.object(main.mnemosyne_client, "get_issue_comments", return_value=[]),
        patch.object(main.mnemosyne_client, "get_issue_timestamps", return_value=[]),
        patch.object(
            main.retro, "build_retro_report", return_value={"groomed": 0}
        ) as builder,
        caplog.at_level(logging.ERROR, logger="main"),
    ):
        result = asyncio.run(main.build_retro_report("2026-12-18"))

    assert "metrics" in result and "bullets" in result
    builder.assert_called_once_with(
        issues=[], history=[], comments=[], timestamps=[], day="2026-12-18"
    )
    assert any(
        record.levelno == logging.ERROR
        and "failed to read Mnemosyne issues" in record.getMessage()
        and "issues down" in record.getMessage()
        for record in caplog.records
    )


def test_history_read_failure_logs_error_and_uses_safe_default(caplog):
    issues = [{"identifier": "COM-1"}]
    get_issues = AsyncMock(return_value=issues)
    get_history = AsyncMock(side_effect=RuntimeError("history down"))
    with (
        patch.object(main.mnemosyne_client, "get_issues", new=get_issues),
        patch.object(main.mnemosyne_client, "get_issue_history", new=get_history),
        patch.object(main.mnemosyne_client, "get_issue_comments", return_value=[]),
        patch.object(main.mnemosyne_client, "get_issue_timestamps", return_value=[]),
        patch.object(
            main.retro, "build_retro_report", return_value={"groomed": 0}
        ) as builder,
        caplog.at_level(logging.ERROR, logger="main"),
    ):
        result = asyncio.run(main.build_retro_report("2026-12-18"))

    assert "metrics" in result and "bullets" in result
    builder.assert_called_once_with(
        issues=issues, history=[], comments=[], timestamps=[], day="2026-12-18"
    )
    assert any(
        record.levelno == logging.ERROR
        and "failed to read Mnemosyne issue history" in record.getMessage()
        and "history down" in record.getMessage()
        for record in caplog.records
    )


def test_comments_read_failure_logs_error_and_uses_safe_default(caplog):
    issues = [{"identifier": "COM-1"}]
    with (
        patch.object(main.mnemosyne_client, "get_issues", return_value=issues),
        patch.object(main.mnemosyne_client, "get_issue_history", return_value=[]),
        patch.object(
            main.mnemosyne_client,
            "get_issue_comments",
            side_effect=RuntimeError("comments down"),
        ),
        patch.object(
            main.mnemosyne_client, "get_issue_timestamps", return_value=[]
        ) as get_timestamps,
        patch.object(main.retro, "build_retro_report", return_value={}) as builder,
        caplog.at_level(logging.ERROR, logger="main"),
    ):
        result = asyncio.run(main.build_retro_report("2026-12-18"))

    assert "metrics" in result and "bullets" in result
    get_timestamps.assert_awaited_once()
    builder.assert_called_once_with(
        issues=issues, history=[], comments=[], timestamps=[], day="2026-12-18"
    )
    assert (
        "main",
        logging.ERROR,
        "failed to read Mnemosyne comments for retro report: comments down",
    ) in caplog.record_tuples


def test_timestamps_read_failure_logs_error_and_uses_safe_default(caplog):
    with (
        patch.object(main.mnemosyne_client, "get_issues", return_value=[]),
        patch.object(main.mnemosyne_client, "get_issue_history", return_value=[]),
        patch.object(
            main.mnemosyne_client, "get_issue_comments", return_value=[]
        ) as get_comments,
        patch.object(
            main.mnemosyne_client,
            "get_issue_timestamps",
            side_effect=RuntimeError("timestamps down"),
        ),
        patch.object(main.retro, "build_retro_report", return_value={}) as builder,
        caplog.at_level(logging.ERROR, logger="main"),
    ):
        asyncio.run(main.build_retro_report("2026-12-18"))

    get_comments.assert_awaited_once()
    builder.assert_called_once_with(
        issues=[], history=[], comments=[], timestamps=[], day="2026-12-18"
    )
    assert (
        "main",
        logging.ERROR,
        "failed to read Mnemosyne timestamps for retro report: timestamps down",
    ) in caplog.record_tuples


def test_comments_and_timestamps_failures_do_not_prevent_report(caplog):
    with (
        patch.object(main.mnemosyne_client, "get_issues", return_value=[]),
        patch.object(main.mnemosyne_client, "get_issue_history", return_value=[]),
        patch.object(
            main.mnemosyne_client,
            "get_issue_comments",
            side_effect=RuntimeError("comments down"),
        ),
        patch.object(
            main.mnemosyne_client,
            "get_issue_timestamps",
            side_effect=RuntimeError("timestamps down"),
        ),
        caplog.at_level(logging.ERROR, logger="main"),
    ):
        result = asyncio.run(main.build_retro_report("2026-12-18"))

    assert isinstance(result, dict)
    assert "metrics" in result and "bullets" in result
    assert (
        "main",
        logging.ERROR,
        "failed to read Mnemosyne comments for retro report: comments down",
    ) in caplog.record_tuples
    assert (
        "main",
        logging.ERROR,
        "failed to read Mnemosyne timestamps for retro report: timestamps down",
    ) in caplog.record_tuples


def test_mnemosyne_client_get_issues_delegates_to_get_backlog():
    backlog = [{"identifier": "COM-1"}]
    with patch.object(
        mnemosyne_client, "get_backlog", new=AsyncMock(return_value=backlog)
    ) as get_backlog:
        result = asyncio.run(mnemosyne_client.get_issues())

    assert result == backlog
    get_backlog.assert_awaited_once()


def test_mnemosyne_client_get_issue_history_reads_activity_feeds():
    captured = []

    class Response:
        def __init__(self, status_code, payload):
            self.status_code = status_code
            self._payload = payload

        def json(self):
            return self._payload

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, headers):
            captured.append(url)
            if url.endswith("/COM-1/activity"):
                return Response(200, {"history": [{"at": "t1"}]})
            return Response(200, {"history": [{"at": "t2"}]})

    with (
        patch.object(
            mnemosyne_client,
            "get_backlog",
            new=AsyncMock(
                return_value=[{"identifier": "COM-1"}, {"identifier": "COM-2"}]
            ),
        ),
        patch.object(mnemosyne_client.httpx, "AsyncClient", return_value=FakeClient()),
    ):
        result = asyncio.run(mnemosyne_client.get_issue_history())

    assert result == [{"at": "t1"}, {"at": "t2"}]
    assert any(url.endswith("/api/v1/issues/COM-1/activity") for url in captured)

    class FailingClient(FakeClient):
        async def get(self, url, headers):
            return Response(503, {})

    with (
        patch.object(
            mnemosyne_client,
            "get_backlog",
            new=AsyncMock(return_value=[{"identifier": "COM-1"}]),
        ),
        patch.object(
            mnemosyne_client.httpx, "AsyncClient", return_value=FailingClient()
        ),
    ):
        with pytest.raises(UpstreamError, match="mnemosyne returned 503"):
            asyncio.run(mnemosyne_client.get_issue_history())


@pytest.mark.parametrize("status_code", [200, 503])
def test_mnemosyne_client_get_issue_comments_reads_comment_endpoints(status_code):
    paths = []

    def respond(request):
        paths.append(request.url.path)
        return httpx.Response(status_code, json={"items": [{"body": request.url.path}]})

    client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
    with (
        patch.object(
            mnemosyne_client,
            "get_backlog",
            return_value=[{"identifier": "COM-1"}, {}, {"identifier": "COM-2"}],
        ),
        patch.object(mnemosyne_client.httpx, "AsyncClient", return_value=client),
    ):
        if status_code == 503:
            with pytest.raises(UpstreamError, match="mnemosyne returned 503"):
                asyncio.run(mnemosyne_client.get_issue_comments())
            assert paths == ["/api/v1/issues/COM-1/comments"]
        else:
            result = asyncio.run(mnemosyne_client.get_issue_comments())
            assert paths == [
                "/api/v1/issues/COM-1/comments",
                "/api/v1/issues/COM-2/comments",
            ]
            assert result == [{"body": path} for path in paths]


def test_mnemosyne_client_get_issue_timestamps_reads_lifecycle_fields():
    timestamps = {
        "identifier": "COM-1",
        "grooming_started_at": "t1",
        "grooming_completed_at": "t2",
        "started_at": "t3",
        "completed_at": "t4",
    }
    with patch.object(
        mnemosyne_client,
        "get_backlog",
        return_value=[
            {**timestamps, "title": "Issue one"},
            {},
            {"identifier": "COM-2", "started_at": "t5"},
        ],
    ):
        result = asyncio.run(mnemosyne_client.get_issue_timestamps())

    assert result == [
        timestamps,
        {
            "identifier": "COM-2",
            "grooming_started_at": None,
            "grooming_completed_at": None,
            "started_at": "t5",
            "completed_at": None,
        },
    ]
