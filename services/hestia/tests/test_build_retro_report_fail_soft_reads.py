import asyncio
import logging
from unittest.mock import AsyncMock, patch

import main
import mnemosyne_client
import pytest
from athena_client import UpstreamError


def test_build_retro_report_reads_issues_and_history():
    issues = [{"identifier": "COM-1", "state": "Todo"}]
    history = [{"issue_id": "COM-1", "field": "state"}]
    get_issues = AsyncMock(return_value=issues)
    get_history = AsyncMock(return_value=history)
    with (
        patch.object(main.mnemosyne_client, "get_issues", new=get_issues),
        patch.object(main.mnemosyne_client, "get_issue_history", new=get_history),
        patch.object(
            main.retro, "build_retro_report", return_value={"groomed": 1}
        ) as builder,
    ):
        result = asyncio.run(main.build_retro_report("2026-12-18"))

    assert result["metrics"] == {"groomed": 1}
    builder.assert_called_once_with(issues=issues, history=history, day="2026-12-18")


def test_issues_read_failure_logs_error_and_uses_safe_default(caplog):
    get_issues = AsyncMock(side_effect=RuntimeError("issues down"))
    get_history = AsyncMock(return_value=[])
    with (
        patch.object(main.mnemosyne_client, "get_issues", new=get_issues),
        patch.object(main.mnemosyne_client, "get_issue_history", new=get_history),
        patch.object(
            main.retro, "build_retro_report", return_value={"groomed": 0}
        ) as builder,
        caplog.at_level(logging.ERROR, logger="main"),
    ):
        result = asyncio.run(main.build_retro_report("2026-12-18"))

    assert "metrics" in result and "bullets" in result
    builder.assert_called_once_with(issues=[], history=[], day="2026-12-18")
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
        patch.object(
            main.retro, "build_retro_report", return_value={"groomed": 0}
        ) as builder,
        caplog.at_level(logging.ERROR, logger="main"),
    ):
        result = asyncio.run(main.build_retro_report("2026-12-18"))

    assert "metrics" in result and "bullets" in result
    builder.assert_called_once_with(issues=issues, history=[], day="2026-12-18")
    assert any(
        record.levelno == logging.ERROR
        and "failed to read Mnemosyne issue history" in record.getMessage()
        and "history down" in record.getMessage()
        for record in caplog.records
    )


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
