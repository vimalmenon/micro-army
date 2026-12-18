import asyncio
from unittest.mock import AsyncMock, MagicMock

import service


def _row(grooming_started_at=None, grooming_completed_at=None):
    return {
        "id": "COM-7",
        "title": "Grooming timestamps",
        "description": "",
        "created_at": "2026-12-17T09:00:00+00:00",
        "created_by": "elara",
        "started_at": None,
        "completed_at": None,
        "grooming_started_at": grooming_started_at,
        "grooming_completed_at": grooming_completed_at,
        "state": "In Progress",
        "priority": 2,
        "assignee": None,
        "parent_id": None,
        "url": None,
        "qa_verdict": None,
        "qa_findings": None,
        "qa_evidence": "[]",
        "qa_reviewed_at": None,
        "qa_reviewer": None,
        "qa_submission_token": None,
        "qa_specs_revision": None,
    }


def _conn():
    conn = AsyncMock()
    conn.execute = MagicMock()
    conn.execute.return_value.fetchall.return_value = [{"label": "agent:mac3"}]
    return conn


async def _row_to_dict(row):
    conn = _conn()
    return await asyncio.to_thread(service.build_issue_dict, conn, row)


def test_row_to_dict_exposes_populated_grooming_timestamps():
    started = "2026-12-18T09:00:00+00:00"
    completed = "2026-12-18T09:30:00+00:00"
    row = _row(grooming_started_at=started, grooming_completed_at=completed)
    result = asyncio.run(_row_to_dict(row))

    assert "grooming_started_at" in result
    assert "grooming_completed_at" in result
    assert result["grooming_started_at"] == started
    assert result["grooming_completed_at"] == completed
    assert result["identifier"] == "COM-7"
    assert result["labels"] == ["agent:mac3"]


def test_row_to_dict_exposes_null_grooming_timestamps():
    result = asyncio.run(_row_to_dict(_row()))

    assert "grooming_started_at" in result
    assert "grooming_completed_at" in result
    assert result["grooming_started_at"] is None
    assert result["grooming_completed_at"] is None


def test_row_to_dict_preserves_other_timestamps():
    row = _row()
    row["started_at"] = "2026-12-18T10:00:00+00:00"
    row["completed_at"] = "2026-12-18T11:00:00+00:00"
    result = asyncio.run(_row_to_dict(row))

    assert result["started_at"] == row["started_at"]
    assert result["completed_at"] == row["completed_at"]
    assert result["grooming_started_at"] is None
    assert result["grooming_completed_at"] is None
