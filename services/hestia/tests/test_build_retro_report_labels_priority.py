import asyncio
import logging
from unittest.mock import AsyncMock, patch

import main
import mnemosyne_client
import pytest


def _patched_reads(
    *,
    labels=None,
    priority=None,
    errors=None,
):
    """Patch the Mnemosyne reads used by build_retro_report."""
    errors = errors or {}
    issues = errors.get("issues", AsyncMock(return_value=[{"identifier": "COM-1"}]))
    history = errors.get("history", AsyncMock(return_value=[]))
    labels_read = errors.get("labels", AsyncMock(return_value=labels or []))
    priority_read = errors.get("priority", AsyncMock(return_value=priority))
    return (
        patch.object(main.mnemosyne_client, "get_issues", new=issues),
        patch.object(main.mnemosyne_client, "get_issue_history", new=history),
        patch.object(main.mnemosyne_client, "get_labels", new=labels_read),
        patch.object(main.mnemosyne_client, "get_priority", new=priority_read),
    )


def test_build_retro_report_reads_labels_and_priority():
    issues_patch, history_patch, labels_patch, priority_patch = _patched_reads(
        labels=["backend", "retro:daily"], priority=2
    )
    with (
        issues_patch,
        history_patch,
        labels_patch,
        priority_patch,
        patch.object(
            main.retro, "build_retro_report", return_value={"groomed": 1}
        ) as builder,
    ):
        result = asyncio.run(main.build_retro_report("2026-12-18"))

    assert result["labels"] == ["backend", "retro:daily"]
    assert result["priority"] == 2
    assert result["metrics"] == {"groomed": 1}
    builder.assert_called_once_with(
        issues=[{"identifier": "COM-1"}],
        history=[],
        comments=[],
        timestamps=[],
        day="2026-12-18",
    )


def test_labels_read_failure_logs_error_and_uses_empty_default(caplog):
    issues_patch, history_patch, labels_patch, priority_patch = _patched_reads(
        errors={"labels": AsyncMock(side_effect=RuntimeError("labels down"))},
        priority=3,
    )
    with (
        issues_patch,
        history_patch,
        labels_patch,
        priority_patch,
        patch.object(main.retro, "build_retro_report", return_value={"groomed": 0}),
        caplog.at_level(logging.ERROR, logger="main"),
    ):
        result = asyncio.run(main.build_retro_report("2026-12-18"))

    assert result["labels"] == []
    assert result["priority"] == 3
    assert any(
        record.levelno == logging.ERROR
        and "failed to read Mnemosyne labels for retro report" in record.getMessage()
        and "labels down" in record.getMessage()
        for record in caplog.records
    )


def test_priority_read_failure_logs_error_and_uses_none_default(caplog):
    issues_patch, history_patch, labels_patch, priority_patch = _patched_reads(
        labels=["retro:daily"],
        errors={"priority": AsyncMock(side_effect=RuntimeError("priority down"))},
    )
    with (
        issues_patch,
        history_patch,
        labels_patch,
        priority_patch,
        patch.object(main.retro, "build_retro_report", return_value={"groomed": 0}),
        caplog.at_level(logging.ERROR, logger="main"),
    ):
        result = asyncio.run(main.build_retro_report("2026-12-18"))

    assert result["priority"] is None
    assert result["labels"] == ["retro:daily"]
    assert any(
        record.levelno == logging.ERROR
        and "failed to read Mnemosyne priority for retro report" in record.getMessage()
        and "priority down" in record.getMessage()
        for record in caplog.records
    )


def test_upstream_exceptions_do_not_propagate_out_of_build_retro_report(caplog):
    issues_patch, history_patch, labels_patch, priority_patch = _patched_reads(
        errors={
            "issues": AsyncMock(side_effect=RuntimeError("issues down")),
            "history": AsyncMock(side_effect=RuntimeError("history down")),
            "labels": AsyncMock(side_effect=RuntimeError("labels down")),
            "priority": AsyncMock(side_effect=RuntimeError("priority down")),
        },
    )
    with (
        issues_patch,
        history_patch,
        labels_patch,
        priority_patch,
        caplog.at_level(logging.ERROR, logger="main"),
    ):
        result = asyncio.run(main.build_retro_report("2026-12-18"))

    assert result["day"] == "2026-12-18"
    assert result["labels"] == []
    assert result["priority"] is None
    assert isinstance(result["metrics"], dict)
    assert isinstance(result["bullets"], list)


def test_client_get_labels_returns_sorted_distinct_labels():
    backlog = [
        {"identifier": "COM-1", "labels": ["backend", "retro:daily"]},
        {"identifier": "COM-2", "labels": ["backend", " ui "]},
        {"identifier": "COM-3"},
        {"identifier": "COM-4", "labels": "not-a-list"},
    ]
    with patch.object(
        mnemosyne_client, "get_backlog", new=AsyncMock(return_value=backlog)
    ) as get_backlog:
        result = asyncio.run(mnemosyne_client.get_labels())

    assert result == ["backend", "retro:daily", "ui"]
    get_backlog.assert_awaited_once()


def test_client_get_priority_returns_highest_priority_or_none():
    backlog = [
        {"identifier": "COM-1", "priority": 3},
        {"identifier": "COM-2", "priority": 1},
        {"identifier": "COM-3", "priority": None},
        {"identifier": "COM-4", "priority": "2"},
    ]
    with patch.object(
        mnemosyne_client, "get_backlog", new=AsyncMock(return_value=backlog)
    ) as get_backlog:
        assert asyncio.run(mnemosyne_client.get_priority()) == 1
    get_backlog.assert_awaited_once()

    with patch.object(mnemosyne_client, "get_backlog", new=AsyncMock(return_value=[])):
        assert asyncio.run(mnemosyne_client.get_priority()) is None
