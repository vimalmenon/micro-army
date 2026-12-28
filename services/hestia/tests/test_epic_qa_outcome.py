"""Tests for epic-level QA review outcome recording (COM-27)."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import po
import pytest


@pytest.fixture
def mock_deps(monkeypatch):
    """Mock all dependencies for submit_epic_qa_review."""
    monkeypatch.setattr(po, "get_issue", AsyncMock(return_value={
        "identifier": "COM-100",
        "title": "Test Epic",
        "state": "In Review",
        "acceptance_criteria": "Test criteria",
    }))
    monkeypatch.setattr(po, "list_issues", AsyncMock(return_value=[
        {"identifier": "COM-101", "parent": "COM-100", "state": "Done"},
    ]))
    monkeypatch.setattr(po, "epic_qa_checklist", lambda epic, children: {"ready": True})
    monkeypatch.setattr(po, "update_item_fields", AsyncMock())
    monkeypatch.setattr(po, "_audit", AsyncMock())
    monkeypatch.setattr(po.settings, "issue_store", "clio")
    
    capture_mock = AsyncMock()
    monkeypatch.setattr(po, "capture_qa_outcome", capture_mock)
    
    return capture_mock


def test_epic_qa_pass_records_outcome(mock_deps):
    """Epic QA pass should record a qa_pass outcome for quality-analyst."""
    result = asyncio.run(po.submit_epic_qa_review(
        "COM-100",
        "pass",
        findings="",
        evidence=["https://example.com/proof"],
        agent="quality-analyst",
    ))
    
    assert result["verdict"] == "pass"
    assert result["state"] == "Done"
    
    # Verify capture_qa_outcome was called
    mock_deps.assert_awaited_once()
    call_args = mock_deps.call_args
    review = call_args.args[0]
    agent_id = call_args.kwargs["agent_id"]

    assert review["identifier"] == "COM-100"
    assert review["verdict"] == "pass"
    assert review["reviewer"] == "quality-analyst"
    assert agent_id == "quality-analyst"


def test_qa_outcome_signal_counts_for_quality_analyst_metrics():
    """QA pass/fail signals must count as feedback when tuning QA prompts."""
    import agent_self_improvement_daily as daily

    metrics = daily.outcome_metrics(
        [
            {"signal": "qa_pass", "details": {}, "agent_id": "quality-analyst"},
            {"signal": "qa_fail", "details": {}, "agent_id": "quality-analyst"},
        ]
    )
    assert metrics["total_outcomes"] == 2
    assert metrics["positive"] == 1
    assert metrics["negative"] == 1
    assert metrics["feedback_total"] == 2
    assert metrics["success_rate"] == 0.5


def test_epic_qa_fail_records_outcome(mock_deps):
    """Epic QA fail should record a qa_fail outcome for quality-analyst."""
    result = asyncio.run(po.submit_epic_qa_review(
        "COM-100",
        "fail",
        findings="Missing tests",
        evidence=[],
        agent="quality-analyst",
    ))
    
    assert result["verdict"] == "fail"
    assert result["state"] == "In Progress"
    
    # Verify capture_qa_outcome was called
    mock_deps.assert_awaited_once()
    call_args = mock_deps.call_args
    review = call_args.args[0]
    agent_id = call_args.kwargs["agent_id"]
    
    assert review["identifier"] == "COM-100"
    assert review["verdict"] == "fail"
    assert review["findings"] == "Missing tests"
    assert agent_id == "quality-analyst"


def test_epic_qa_outcome_failure_is_fail_soft(mock_deps, caplog):
    """Epic QA review should succeed even if outcome recording fails."""
    mock_deps.side_effect = RuntimeError("outcome recording failed")
    
    # Should not raise
    result = asyncio.run(po.submit_epic_qa_review(
        "COM-100",
        "pass",
        findings="",
        evidence=["https://example.com/proof"],
    ))
    
    assert result["verdict"] == "pass"
    assert "Could not capture" in caplog.text


def test_epic_qa_requires_evidence_for_pass(mock_deps):
    """Epic QA pass requires evidence URLs."""
    with pytest.raises(Exception, match="evidence is required"):
        asyncio.run(po.submit_epic_qa_review(
            "COM-100",
            "pass",
            findings="",
            evidence=[],
        ))
    
    # Outcome should not be recorded if validation fails
    mock_deps.assert_not_awaited()


def test_epic_qa_requires_findings_for_fail(mock_deps):
    """Epic QA fail requires findings."""
    with pytest.raises(Exception, match="findings are required"):
        asyncio.run(po.submit_epic_qa_review(
            "COM-100",
            "fail",
            findings="",
            evidence=[],
        ))
    
    # Outcome should not be recorded if validation fails
    mock_deps.assert_not_awaited()


def test_issue_client_list_issues_applies_limit(monkeypatch):
    import issue_client

    backlog = [{"identifier": "COM-1"}, {"identifier": "COM-2"}]
    monkeypatch.setattr(
        issue_client,
        "_selected",
        lambda: SimpleNamespace(get_backlog=AsyncMock(return_value=backlog)),
    )
    assert asyncio.run(issue_client.list_issues(limit=1)) == [{"identifier": "COM-1"}]
    assert asyncio.run(issue_client.list_issues()) == backlog
