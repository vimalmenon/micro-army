"""Tests for product-owner epic/story traceability."""

import asyncio
from unittest.mock import AsyncMock, patch

from po import build_traceability


def _backlog() -> list[dict]:
    return [
        {
            "identifier": "COM-122",
            "title": "Observability",
            "parent": None,
            "priority": None,
            "state": None,
        },
        {
            "identifier": "COM-123",
            "title": "Sophia 2.0",
            "parent": None,
            "priority": None,
            "state": None,
        },
        {
            "identifier": "COM-127",
            "title": "Health checks",
            "parent": "COM-122",
            "priority": 1,
            "state": "Todo",
            "labels": ["backend"],
        },
        {
            "identifier": "COM-128",
            "title": "Log aggregation",
            "parent": "COM-122",
            "priority": 2,
            "state": "Todo",
            "labels": [],
        },
        {
            "identifier": "COM-131",
            "title": "Copilot chat",
            "parent": "COM-123",
            "priority": 1,
            "state": "Todo",
            "labels": ["ai"],
        },
    ]


def _specs() -> list[dict]:
    return [
        {
            "identifier": "COM-127",
            "blocked_by": ["COM-128", "COM-131"],
        },
        {
            "identifier": "COM-131",
            "blocked_by": ["COM-127"],
        },
    ]


def test_build_traceability_groups_stories_and_resolves_dependencies():
    with (
        patch("po.get_backlog", new=AsyncMock(return_value=_backlog())),
        patch("po.list_story_specs", new=AsyncMock(return_value=_specs())),
        patch("po.get_article", new=AsyncMock(return_value={})),
    ):
        result = asyncio.run(build_traceability())

    epics = {epic["identifier"]: epic for epic in result["epics"]}
    story = epics["COM-122"]["stories"][0]

    assert story["identifier"] == "COM-127"
    assert story["dependencies"] == [
        {
            "identifier": "COM-128",
            "title": "Log aggregation",
            "cross_epic": False,
        },
        {
            "identifier": "COM-131",
            "title": "Copilot chat",
            "cross_epic": True,
        },
    ]
    assert epics["COM-123"]["stories"][0]["dependencies"] == [
        {
            "identifier": "COM-127",
            "title": "Health checks",
            "cross_epic": True,
        }
    ]


def test_build_traceability_returns_sorted_dependency_edges():
    with (
        patch("po.get_backlog", new=AsyncMock(return_value=_backlog())),
        patch("po.list_story_specs", new=AsyncMock(return_value=_specs())),
        patch("po.get_article", new=AsyncMock(return_value={})),
    ):
        result = asyncio.run(build_traceability())

    assert result["dependencies"] == [
        {"source": "COM-127", "target": "COM-128", "cross_epic": False},
        {"source": "COM-127", "target": "COM-131", "cross_epic": True},
        {"source": "COM-131", "target": "COM-127", "cross_epic": True},
    ]


def test_build_traceability_parses_shared_dependencies():
    article = {
        "content": """
| Shared dependency | Consumers | Status |
| --- | --- | --- |
| **Loki + Promtail** for log aggregation | COM-122; COM-123 | **LIVE** in production |
| *OpenTelemetry* — tracing | COM-122 | **PLANNED** |
"""
    }

    with (
        patch("po.get_backlog", new=AsyncMock(return_value=_backlog())),
        patch("po.list_story_specs", new=AsyncMock(return_value=[])),
        patch("po.get_article", new=AsyncMock(return_value=article)),
    ):
        result = asyncio.run(build_traceability())

    assert result["shared_dependencies"] == [
        {
            "name": "Loki + Promtail",
            "consumers": [
                {"identifier": "COM-122", "title": "Observability"},
                {"identifier": "COM-123", "title": "Sophia 2.0"},
            ],
            "status": "LIVE in production",
        },
        {
            "name": "OpenTelemetry",
            "consumers": [
                {"identifier": "COM-122", "title": "Observability"},
            ],
            "status": "PLANNED",
        },
    ]


def test_build_traceability_fails_soft_when_dependency_map_unavailable():
    with (
        patch("po.get_backlog", new=AsyncMock(return_value=_backlog())),
        patch("po.list_story_specs", new=AsyncMock(return_value=[])),
        patch("po.get_article", new=AsyncMock(side_effect=Exception("unavailable"))),
    ):
        result = asyncio.run(build_traceability())

    assert result["shared_dependencies"] == []
