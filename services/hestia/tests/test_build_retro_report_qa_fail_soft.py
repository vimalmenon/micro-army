import asyncio
import logging
from unittest.mock import AsyncMock, patch

import main
import mnemosyne_client
import pytest


def _patch_reads(*, qa_verdict=None, qa_reviewer=None, qa_evidence=None):
    return (
        patch.object(
            main.mnemosyne_client, "get_issues", new=AsyncMock(return_value=[])
        ),
        patch.object(
            main.mnemosyne_client,
            "get_issue_history",
            new=AsyncMock(return_value=[]),
        ),
        patch.object(
            main.mnemosyne_client,
            "get_issue_comments",
            new=AsyncMock(return_value=[]),
        ),
        patch.object(
            main.mnemosyne_client,
            "get_issue_timestamps",
            new=AsyncMock(return_value=[]),
        ),
        patch.object(
            main.mnemosyne_client,
            "get_qa_verdict",
            new=qa_verdict or AsyncMock(return_value=["pass"]),
        ),
        patch.object(
            main.mnemosyne_client,
            "get_qa_reviewer",
            new=qa_reviewer or AsyncMock(return_value=["quality-analyst"]),
        ),
        patch.object(
            main.mnemosyne_client,
            "get_qa_evidence",
            new=qa_evidence or AsyncMock(return_value=["https://e/1"]),
        ),
        patch.object(main.retro, "build_retro_report", return_value={"groomed": 0}),
    )


def _enter(patches):
    from contextlib import ExitStack

    stack = ExitStack()
    for item in patches:
        stack.enter_context(item)
    return stack


def test_build_retro_report_reads_qa_verdict_reviewer_evidence():
    with _enter(_patch_reads()):
        result = asyncio.run(main.build_retro_report("2026-12-18"))

    assert result["metrics"] == {"groomed": 0}
    assert result["bullets"] == []
    assert result["qa_verdict"] == ["pass"]
    assert result["qa_reviewer"] == ["quality-analyst"]
    assert result["qa_evidence"] == ["https://e/1"]


@pytest.mark.parametrize(
    ("method", "key", "error_text"),
    [
        ("get_qa_verdict", "qa_verdict", "qa_verdict down"),
        ("get_qa_reviewer", "qa_reviewer", "qa_reviewer down"),
        ("get_qa_evidence", "qa_evidence", "qa_evidence down"),
    ],
)
def test_qa_read_failure_logs_error_and_uses_safe_default(
    caplog, method, key, error_text
):
    overrides = {"qa_verdict": None, "qa_reviewer": None, "qa_evidence": None}
    overrides[key] = AsyncMock(side_effect=RuntimeError(error_text))
    patches = _patch_reads(**overrides)
    with _enter(patches), caplog.at_level(logging.ERROR, logger="main"):
        result = asyncio.run(main.build_retro_report("2026-12-18"))

    assert result[key] == []
    assert "metrics" in result and "bullets" in result
    other_keys = {
        "get_qa_verdict": "qa_reviewer",
        "get_qa_reviewer": "qa_verdict",
        "get_qa_evidence": "qa_verdict",
    }
    assert result[other_keys[method]]
    assert any(
        record.levelno == logging.ERROR
        and f"failed to read {key} for retro report" in record.getMessage()
        and error_text in record.getMessage()
        for record in caplog.records
    )


def test_mnemosyne_client_extracts_qa_fields_from_issues():
    issues = [
        {
            "qa_verdict": "pass",
            "qa_reviewer": "quality-analyst",
            "qa_evidence": ["e1", "e2"],
        },
        {"qa_verdict": None, "qa_reviewer": "", "qa_evidence": "e3"},
        {"bad": 1},
        "junk",
    ]
    with patch.object(
        mnemosyne_client, "get_backlog", new=AsyncMock(return_value=issues)
    ):
        verdicts = asyncio.run(mnemosyne_client.get_qa_verdict())
        reviewers = asyncio.run(mnemosyne_client.get_qa_reviewer())
        evidence = asyncio.run(mnemosyne_client.get_qa_evidence())

    assert verdicts == ["pass"]
    assert reviewers == ["quality-analyst"]
    assert evidence == ["e1", "e2", "e3"]
