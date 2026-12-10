"""Tests for per-story acceptance criteria and test notes."""

import asyncio

from unittest.mock import AsyncMock, patch

from po import get_story_specs, set_story_specs


def test_get_story_specs_returns_defaults():
    with patch("po.get_item", new=AsyncMock(return_value=None)) as g:
        result = asyncio.run(get_story_specs("COM-607"))

    assert result["identifier"] == "COM-607"
    assert result["acceptance_criteria"] == ""
    assert result["test_notes"] == ""
    g.assert_awaited_once_with("po", "specs:COM-607")


def test_get_story_specs_returns_stored_values():
    with patch(
        "po.get_item",
        new=AsyncMock(return_value={"acceptance_criteria": "AC", "test_notes": "TN"}),
    ):
        result = asyncio.run(get_story_specs("COM-607"))

    assert result["acceptance_criteria"] == "AC"
    assert result["test_notes"] == "TN"


def test_set_story_specs_calls_put_item():
    with patch("po.put_item", new=AsyncMock()) as p:
        result = asyncio.run(set_story_specs("COM-607", "AC", "TN"))

    assert result == {
        "identifier": "COM-607",
        "acceptance_criteria": "AC",
        "test_notes": "TN",
    }
    p.assert_awaited_once_with(
        "po",
        "specs:COM-607",
        acceptance_criteria="AC",
        test_notes="TN",
    )


def test_get_story_specs_route(client):
    result = {
        "identifier": "COM-607",
        "acceptance_criteria": "AC",
        "test_notes": "TN",
    }
    with patch("sophia_routes.get_story_specs", new=AsyncMock(return_value=result)):
        response = client.get("/po/story/COM-607/specs")

    assert response.status_code == 200
    assert response.json() == result


def test_set_story_specs_route(client):
    result = {
        "identifier": "COM-607",
        "acceptance_criteria": "AC",
        "test_notes": "TN",
    }
    with patch("sophia_routes.set_story_specs", new=AsyncMock(return_value=result)) as s:
        response = client.post(
            "/po/story/COM-607/specs",
            json={"acceptance_criteria": "AC", "test_notes": "TN"},
        )

    assert response.status_code == 200
    assert response.json() == result
    s.assert_awaited_once_with("COM-607", "AC", "TN")
