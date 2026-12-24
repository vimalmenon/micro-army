"""Tests for cross-epic dependency map drift detection (COM-262)."""

import asyncio
from unittest.mock import AsyncMock, patch

from dependency_map_drift import (
    _extract_epic_ids,
    _extract_story_ids,
    _parse_wiki_article,
    detect_dependency_map_drift,
    run_dependency_map_drift_check,
)


def _backlog() -> list[dict]:
    return [
        {
            "identifier": "COM-100",
            "title": "Epic A",
            "parent": None,
            "state": "Backlog",
        },
        {
            "identifier": "COM-101",
            "title": "Story A1",
            "parent": "COM-100",
            "state": "Todo",
        },
        {
            "identifier": "COM-200",
            "title": "Epic B",
            "parent": None,
            "state": "Backlog",
        },
        {
            "identifier": "COM-201",
            "title": "Story B1",
            "parent": "COM-200",
            "state": "In Progress",
        },
        {
            "identifier": "COM-300",
            "title": "Epic C",
            "parent": None,
            "state": "Backlog",
        },
        {
            "identifier": "COM-301",
            "title": "Story C1",
            "parent": "COM-300",
            "state": "Done",
        },
    ]


def _records() -> list[dict]:
    return [
        {
            "id": "dep-1",
            "source_epic": "COM-100",
            "target_epic": "COM-200",
            "status": "open",
        },
        {
            "id": "dep-2",
            "source_epic": "COM-200",
            "target_epic": "COM-300",
            "status": "in_progress",
        },
    ]


def test_extract_epic_ids():
    backlog = _backlog()
    epics = _extract_epic_ids(backlog)
    assert epics == {"COM-100", "COM-200", "COM-300"}


def test_extract_story_ids():
    backlog = _backlog()
    stories = _extract_story_ids(backlog)
    assert stories == {"COM-100", "COM-101", "COM-200", "COM-201", "COM-300", "COM-301"}


def test_parse_wiki_article():
    content = """
# Cross-epic dependencies

| Shared dependency | Consumers | Status |
|-------------------|-----------|--------|
| **Auth service** | COM-101, COM-201 | active |
| **Database migration** | COM-301 | planned |
"""
    entries = _parse_wiki_article(content)
    assert len(entries) == 2
    assert entries[0]["name"] == "Auth service"
    assert entries[0]["consumer_ids"] == ["COM-101", "COM-201"]
    assert entries[1]["name"] == "Database migration"
    assert entries[1]["consumer_ids"] == ["COM-301"]


def test_detect_drift_no_drift():
    backlog = _backlog()
    records = _records()
    wiki_content = """
| Shared dependency | Consumers | Status |
|-------------------|-----------|--------|
| **Auth service** | COM-101, COM-201 | active |
"""
    findings = detect_dependency_map_drift(records, backlog, wiki_content)
    assert findings["stale_records"] == []
    assert findings["stale_wiki_entries"] == []
    assert findings["missing_records"] == []
    assert findings["error"] is None


def test_detect_drift_stale_records():
    backlog = _backlog()
    records = [
        {
            "id": "dep-stale",
            "source_epic": "COM-999",  # doesn't exist
            "target_epic": "COM-200",
            "status": "open",
        }
    ]
    wiki_content = ""
    findings = detect_dependency_map_drift(records, backlog, wiki_content)
    assert len(findings["stale_records"]) == 1
    assert findings["stale_records"][0]["id"] == "dep-stale"
    assert findings["stale_records"][0]["field"] == "source_epic"
    assert findings["stale_records"][0]["value"] == "COM-999"


def test_detect_drift_stale_wiki_entries():
    backlog = _backlog()
    records = _records()
    wiki_content = """
| Shared dependency | Consumers | Status |
|-------------------|-----------|--------|
| **Auth service** | COM-101, COM-999 | active |
"""
    findings = detect_dependency_map_drift(records, backlog, wiki_content)
    assert len(findings["stale_wiki_entries"]) == 1
    assert findings["stale_wiki_entries"][0]["name"] == "Auth service"
    assert findings["stale_wiki_entries"][0]["consumer_id"] == "COM-999"


def test_detect_drift_missing_records():
    backlog = _backlog()
    records = []  # no records
    wiki_content = """
| Shared dependency | Consumers | Status |
|-------------------|-----------|--------|
| **Auth service** | COM-101 | active |
"""
    findings = detect_dependency_map_drift(records, backlog, wiki_content)
    assert len(findings["missing_records"]) == 1
    assert (
        "wiki article has entries but no dependency records exist"
        in findings["missing_records"][0]["reason"]
    )


def test_detect_drift_empty_wiki():
    backlog = _backlog()
    records = _records()
    wiki_content = ""
    findings = detect_dependency_map_drift(records, backlog, wiki_content)
    assert findings["stale_records"] == []
    assert findings["stale_wiki_entries"] == []
    assert findings["missing_records"] == []


def test_run_drift_check_happy_path():
    backlog = _backlog()
    records = [
        {
            "id": "dep-1",
            "source_epic": "COM-100",
            "target_epic": "COM-200",
            "created_at": "2026-01-01T00:00:00Z",
        },
    ]
    wiki_article = {"content": "| **Auth** | COM-101 | active |"}

    with (
        patch("dependency_map_drift.query_items", new=AsyncMock(return_value=records)),
        patch("dependency_map_drift.get_backlog", new=AsyncMock(return_value=backlog)),
        patch(
            "dependency_map_drift.get_item", new=AsyncMock(return_value=wiki_article)
        ),
    ):
        result = asyncio.run(run_dependency_map_drift_check())

    assert result["total_records"] == 1
    assert result["total_wiki_entries"] == 1
    assert result["stale_records"] == []
    assert result["stale_wiki_entries"] == []
    assert result["error"] is None


def test_run_drift_check_no_wiki_article():
    backlog = _backlog()
    records = _records()

    with (
        patch("dependency_map_drift.query_items", new=AsyncMock(return_value=records)),
        patch("dependency_map_drift.get_backlog", new=AsyncMock(return_value=backlog)),
        patch("dependency_map_drift.get_item", new=AsyncMock(return_value=None)),
    ):
        result = asyncio.run(run_dependency_map_drift_check())

    assert result["total_records"] == 2
    assert result["total_wiki_entries"] == 0
    assert result["error"] is None


def test_run_drift_check_upstream_failure():
    with (
        patch(
            "dependency_map_drift.query_items",
            new=AsyncMock(side_effect=Exception("Clio down")),
        ),
        patch("dependency_map_drift.get_backlog", new=AsyncMock(return_value=[])),
        patch("dependency_map_drift.get_item", new=AsyncMock(return_value=None)),
    ):
        result = asyncio.run(run_dependency_map_drift_check())

    assert result["total_records"] == 0
    assert result["error"] == "Clio down"
    assert result["stale_records"] == []
