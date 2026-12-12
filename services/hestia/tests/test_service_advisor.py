import asyncio
import json
from unittest.mock import AsyncMock, patch

import pytest

from service_advisor import (
    accept_service_proposal,
    dismiss_service_proposal,
    list_decomposition_reports,
    list_service_proposals,
    propose_service_changes,
    suggest_decomposition,
)


def test_propose_service_changes_persists():
    raw = json.dumps(
        [
            {
                "title": "T",
                "target_service": "hestia",
                "kind": "code",
                "files": ["a.py"],
                "change_summary": "c",
                "rationale": "r",
                "risk": "low",
                "effort": "S",
                "test_plan": "t",
            }
        ]
    )
    put_item = AsyncMock()
    with patch(
        "service_advisor.get_article",
        new=AsyncMock(return_value={"content": "t"}),
    ), patch(
        "service_advisor.pythia_client.generate_text", new=AsyncMock(return_value=raw)
    ), patch(
        "service_advisor.put_item", new=put_item
    ):
        result = asyncio.run(propose_service_changes("hestia"))

    assert len(result) == 1
    assert result[0]["status"] == "pending"
    assert result[0]["target_service"] == "hestia"
    assert result[0]["id"].startswith("sp-")
    assert put_item.await_count >= 1


def test_propose_service_changes_empty_on_bad_json():
    with patch(
        "service_advisor.get_article",
        new=AsyncMock(return_value={"content": "t"}),
    ), patch(
        "service_advisor.pythia_client.generate_text",
        new=AsyncMock(return_value="not json"),
    ):
        result = asyncio.run(propose_service_changes("hestia"))

    assert result == []


def test_suggest_decomposition_returns_report():
    raw = json.dumps(
        {
            "summary": "s",
            "candidates": [
                {
                    "name": "payments",
                    "split_from": "hestia",
                    "why": "w",
                    "principle": "bounded-context",
                    "effort": "M",
                    "migration_sketch": "m",
                    "risk": "medium",
                }
            ],
            "anti_patterns": [],
        }
    )
    with patch(
        "service_advisor.get_article",
        new=AsyncMock(return_value={"content": "t"}),
    ), patch(
        "service_advisor.pythia_client.generate_text",
        new=AsyncMock(return_value=raw),
    ), patch(
        "service_advisor.put_item", new=AsyncMock()
    ):
        report = asyncio.run(suggest_decomposition())

    assert report["id"].startswith("dc-")
    assert report["status"] == "pending"
    assert len(report["candidates"]) == 1


def test_list_service_proposals_maps_items():
    with patch(
        "service_advisor.query_items",
        new=AsyncMock(
            return_value=[
                {
                    "app": "service-proposals",
                    "id": "sp-1",
                    "title": "t",
                    "status": "pending",
                }
            ]
        ),
    ):
        result = asyncio.run(list_service_proposals())

    assert len(result) == 1
    assert result[0]["id"] == "sp-1"


def test_accept_service_proposal_creates_story():
    with patch(
        "service_advisor.get_item",
        new=AsyncMock(
            return_value={
                "id": "sp-1",
                "title": "T",
                "change_summary": "c",
                "rationale": "r",
                "files": ["a"],
            }
        ),
    ), patch("service_advisor.put_item", new=AsyncMock()), patch(
        "po.create_story",
        new=AsyncMock(return_value={"identifier": "COM-9", "url": "u"}),
    ):
        result = asyncio.run(accept_service_proposal("sp-1"))

    assert result["identifier"] == "COM-9"
    assert result["proposal_id"] == "sp-1"


def test_accept_service_proposal_missing_raises():
    with patch("service_advisor.get_item", new=AsyncMock(return_value=None)):
        with pytest.raises(ValueError):
            asyncio.run(accept_service_proposal("x"))


def test_dismiss_service_proposal():
    with patch(
        "service_advisor.get_item",
        new=AsyncMock(return_value={"id": "sp-1", "title": "T"}),
    ), patch("service_advisor.put_item", new=AsyncMock()):
        result = asyncio.run(dismiss_service_proposal("sp-1"))

    assert result["status"] == "dismissed"


def test_list_decomposition_reports():
    with patch(
        "service_advisor.query_items",
        new=AsyncMock(
            return_value=[
                {"app": "decomposition-reports", "id": "dc-1", "summary": "s"}
            ]
        ),
    ):
        result = asyncio.run(list_decomposition_reports())

    assert result[0]["id"] == "dc-1"
