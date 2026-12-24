"""Tests for bulk duplicate detection (COM-1002)."""

import pytest
from duplicate_detector import (
    _normalize_tokens,
    _story_text,
    cluster_duplicates,
    detect_backlog_duplicates,
    find_similar_titles,
    run_duplicate_scan,
)


def test_normalize_tokens():
    text = "Add login feature for users"
    tokens = _normalize_tokens(text)
    assert "add" not in tokens  # stopword
    assert "login" in tokens
    assert "feature" in tokens
    assert "users" in tokens


def test_normalize_tokens_empty():
    assert _normalize_tokens("") == set()
    assert _normalize_tokens(None) == set()


def test_story_text():
    item = {"title": "Add login", "description": "for users"}
    assert _story_text(item) == "Add login for users"


def test_story_text_missing_fields():
    item = {"title": "Add login"}
    assert _story_text(item) == "Add login "


def test_find_similar_titles_exact():
    existing = ["Add login feature", "Update documentation"]
    matches = find_similar_titles("Add login feature", existing)
    assert len(matches) == 1
    assert matches[0]["similarity"] == 1.0
    assert matches[0]["reason"] == "exact"


def test_find_similar_titles_fuzzy():
    existing = ["Add login feature for users", "Implement login functionality"]
    matches = find_similar_titles("Add login for users", existing, threshold=0.5)
    assert len(matches) >= 1
    assert any(m["reason"] == "fuzzy" for m in matches)


def test_find_similar_titles_no_match():
    existing = ["Update documentation", "Refactor parser"]
    matches = find_similar_titles("Add login feature", existing, threshold=0.5)
    assert len(matches) == 0


def test_detect_backlog_duplicates_empty():
    assert detect_backlog_duplicates([]) == []


def test_detect_backlog_duplicates_single():
    backlog = [{"identifier": "COM-1", "title": "Add login", "state": "Backlog"}]
    assert detect_backlog_duplicates(backlog) == []


def test_detect_backlog_duplicates_no_active():
    backlog = [
        {"identifier": "COM-1", "title": "Add login", "state": "Done"},
        {"identifier": "COM-2", "title": "Add login feature", "state": "Done"},
    ]
    assert detect_backlog_duplicates(backlog) == []


def test_detect_backlog_duplicates_finds_pair():
    backlog = [
        {
            "identifier": "COM-1",
            "title": "Add login feature for users",
            "state": "Backlog",
            "description": "Implement authentication",
        },
        {
            "identifier": "COM-2",
            "title": "Add login functionality for users",
            "state": "Todo",
            "description": "Implement authentication system",
        },
        {
            "identifier": "COM-3",
            "title": "Update documentation",
            "state": "In Progress",
            "description": "",
        },
    ]
    pairs = detect_backlog_duplicates(backlog, threshold=0.6)
    assert len(pairs) == 1
    assert pairs[0]["story_a"]["identifier"] == "COM-1"
    assert pairs[0]["story_b"]["identifier"] == "COM-2"
    assert pairs[0]["similarity"] >= 0.6
    assert "login" in pairs[0]["shared_tokens"]


def test_detect_backlog_duplicates_respects_threshold():
    backlog = [
        {
            "identifier": "COM-1",
            "title": "Add login feature",
            "state": "Backlog",
            "description": "",
        },
        {
            "identifier": "COM-2",
            "title": "Update documentation",
            "state": "Backlog",
            "description": "",
        },
    ]
    pairs = detect_backlog_duplicates(backlog, threshold=0.8)
    assert len(pairs) == 0


def test_detect_backlog_duplicates_multiple_pairs():
    backlog = [
        {
            "identifier": "COM-1",
            "title": "Add login feature for users",
            "state": "Backlog",
            "description": "auth",
        },
        {
            "identifier": "COM-2",
            "title": "Add login functionality for users",
            "state": "Todo",
            "description": "auth system",
        },
        {
            "identifier": "COM-3",
            "title": "Add user authentication login",
            "state": "Backlog",
            "description": "auth feature",
        },
        {
            "identifier": "COM-4",
            "title": "Update docs",
            "state": "In Progress",
            "description": "",
        },
    ]
    pairs = detect_backlog_duplicates(backlog, threshold=0.5)
    assert len(pairs) >= 1


def test_cluster_duplicates_empty():
    assert cluster_duplicates([]) == []


def test_cluster_duplicates_single_pair():
    pairs = [
        {
            "story_a": {"identifier": "COM-1", "title": "A", "state": "Backlog"},
            "story_b": {"identifier": "COM-2", "title": "B", "state": "Backlog"},
            "similarity": 0.8,
            "shared_tokens": ["token"],
        }
    ]
    clusters = cluster_duplicates(pairs)
    assert len(clusters) == 1
    assert len(clusters[0]) == 2


def test_cluster_duplicates_chain():
    pairs = [
        {
            "story_a": {"identifier": "COM-1", "title": "A", "state": "Backlog"},
            "story_b": {"identifier": "COM-2", "title": "B", "state": "Backlog"},
            "similarity": 0.8,
            "shared_tokens": ["token"],
        },
        {
            "story_a": {"identifier": "COM-2", "title": "B", "state": "Backlog"},
            "story_b": {"identifier": "COM-3", "title": "C", "state": "Backlog"},
            "similarity": 0.7,
            "shared_tokens": ["token"],
        },
    ]
    clusters = cluster_duplicates(pairs)
    assert len(clusters) == 1
    assert len(clusters[0]) == 3


def test_cluster_duplicates_separate():
    pairs = [
        {
            "story_a": {"identifier": "COM-1", "title": "A", "state": "Backlog"},
            "story_b": {"identifier": "COM-2", "title": "B", "state": "Backlog"},
            "similarity": 0.8,
            "shared_tokens": ["token"],
        },
        {
            "story_a": {"identifier": "COM-3", "title": "C", "state": "Backlog"},
            "story_b": {"identifier": "COM-4", "title": "D", "state": "Backlog"},
            "similarity": 0.7,
            "shared_tokens": ["token"],
        },
    ]
    clusters = cluster_duplicates(pairs)
    assert len(clusters) == 2


@pytest.mark.asyncio
async def test_run_duplicate_scan_success():
    backlog = [
        {
            "identifier": "COM-1",
            "title": "Add login feature",
            "state": "Backlog",
            "description": "",
        },
        {
            "identifier": "COM-2",
            "title": "Implement login functionality",
            "state": "Todo",
            "description": "",
        },
        {
            "identifier": "COM-3",
            "title": "Update docs",
            "state": "Done",
            "description": "",
        },
    ]

    from unittest.mock import AsyncMock, patch

    with patch("issue_client.get_backlog", new=AsyncMock(return_value=backlog)):
        result = await run_duplicate_scan(threshold=0.5)

    assert result["error"] is None
    assert result["total_active"] == 2
    assert result["total_duplicates"] >= 0
    assert isinstance(result["pairs"], list)
    assert isinstance(result["clusters"], list)


@pytest.mark.asyncio
async def test_run_duplicate_scan_upstream_error():
    from unittest.mock import AsyncMock, patch

    with patch(
        "issue_client.get_backlog",
        new=AsyncMock(side_effect=Exception("Upstream error")),
    ):
        result = await run_duplicate_scan()

    assert result["error"] == "Upstream error"
    assert result["pairs"] == []
    assert result["clusters"] == []
    assert result["total_active"] == 0
    assert result["total_duplicates"] == 0
