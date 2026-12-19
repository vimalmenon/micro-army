import asyncio
from unittest.mock import AsyncMock

import main
import pytest

DAY = "2026-12-18"


@pytest.fixture
def mock_retro_reads(monkeypatch):
    for name in (
        "get_issue_history",
        "get_issue_comments",
        "get_issue_timestamps",
        "get_qa_verdict",
        "get_qa_reviewer",
        "get_qa_evidence",
        "get_labels",
    ):
        monkeypatch.setattr(main.mnemosyne_client, name, AsyncMock(return_value=[]))
    monkeypatch.setattr(
        main.mnemosyne_client, "get_priority", AsyncMock(return_value=None)
    )
    get_issues = AsyncMock()
    monkeypatch.setattr(main.mnemosyne_client, "get_issues", get_issues)
    return get_issues


def test_retro_aggregation_priority_mix_from_mocked_prioritized_items(mock_retro_reads):
    mock_retro_reads.return_value = [
        {"identifier": "COM-1", "priority": 2},
        {"identifier": "COM-2", "priority": 2},
        {"identifier": "COM-3", "priority": 0},
        {"identifier": "COM-4", "priority": "P2"},
        {"identifier": "COM-5", "priority": None},
        {"identifier": "COM-6", "priority": 9},
        {"identifier": "COM-7", "priority": 1},
        {"identifier": "COM-8", "priority": "p3"},
    ]
    report = asyncio.run(main.build_retro_report(DAY))

    expected = {"P2": 3, "P0": 1, "P1": 1, "P3": 1}
    assert report["priority_mix"] == expected
    assert report["metrics"]["priority_mix"] == expected
    assert report["day"] == DAY


def test_retro_aggregation_priority_mix_omitted_when_no_priorities(mock_retro_reads):
    mock_retro_reads.return_value = [
        {"identifier": "COM-1", "priority": None},
        {"identifier": "COM-2"},
    ]
    report = asyncio.run(main.build_retro_report(DAY))

    assert report.get("priority_mix", {}) == {}
    assert "priority_mix" not in report["metrics"]
