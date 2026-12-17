"""Tests for per-story acceptance criteria, test notes, Copilot prompt, and dependency tracking."""

import asyncio
from unittest.mock import AsyncMock, patch

from po import _parse_blocked_by, get_story_specs, list_story_specs, set_story_specs

QA_DEFAULTS = {
    "qa_verdict": None,
    "qa_findings": "",
    "qa_evidence": [],
    "qa_reviewed_at": None,
    "qa_reviewer": None,
    "submitted_for_review_at": None,
}


def test_get_story_specs_returns_defaults():
    with patch("po.get_item", new=AsyncMock(return_value=None)) as g:
        result = asyncio.run(get_story_specs("COM-607"))

    assert result["identifier"] == "COM-607"
    assert result["acceptance_criteria"] == ""
    assert result["test_notes"] == ""
    assert result["copilot_prompt"] == ""
    assert result["blocked_by"] == []
    assert result["rollback_steps"] == []
    assert result["test_evidence"] == []
    assert result["failure_handling"] == ""
    g.assert_awaited_once_with("po", "specs:COM-607")


def test_get_story_specs_returns_stored_values():
    with patch(
        "po.get_item",
        new=AsyncMock(
            return_value={
                "acceptance_criteria": "AC",
                "test_notes": "TN",
                "copilot_prompt": "run npm test",
            }
        ),
    ):
        result = asyncio.run(get_story_specs("COM-607"))

    assert result["acceptance_criteria"] == "AC"
    assert result["test_notes"] == "TN"
    assert result["copilot_prompt"] == "run npm test"


def test_get_story_specs_returns_copilot_prompt():
    with patch(
        "po.get_item",
        new=AsyncMock(return_value={"copilot_prompt": "run npm test"}),
    ):
        result = asyncio.run(get_story_specs("COM-607"))

    assert result["copilot_prompt"] == "run npm test"


def test_get_story_specs_returns_blocked_by():
    with patch(
        "po.get_item",
        new=AsyncMock(return_value={"blocked_by": ["COM-188", "COM-186"]}),
    ):
        result = asyncio.run(get_story_specs("COM-607"))

    assert result["blocked_by"] == ["COM-188", "COM-186"]


def test_get_story_specs_blocked_by_string():
    with patch(
        "po.get_item",
        new=AsyncMock(return_value={"blocked_by": "COM-188, COM-186"}),
    ):
        result = asyncio.run(get_story_specs("COM-607"))

    assert result["blocked_by"] == ["COM-188", "COM-186"]


def test_get_story_specs_returns_rollback_steps_and_failure_handling():
    with patch(
        "po.get_item",
        new=AsyncMock(
            return_value={
                "rollback_steps": ["restore database", "restart service"],
                "failure_handling": "Notify the on-call engineer.",
            }
        ),
    ):
        result = asyncio.run(get_story_specs("COM-607"))

    assert result["rollback_steps"] == ["restore database", "restart service"]
    assert result["failure_handling"] == "Notify the on-call engineer."


def test_get_story_specs_rollback_steps_string():
    with patch(
        "po.get_item",
        new=AsyncMock(
            return_value={"rollback_steps": "restore database, restart service"}
        ),
    ):
        result = asyncio.run(get_story_specs("COM-607"))

    assert result["rollback_steps"] == ["restore database", "restart service"]


def test_get_story_specs_returns_test_evidence():
    with patch(
        "po.get_item",
        new=AsyncMock(
            return_value={
                "test_evidence": [
                    "https://example.com/run/1",
                    "https://example.com/run/2",
                ]
            }
        ),
    ):
        result = asyncio.run(get_story_specs("COM-607"))

    assert result["test_evidence"] == [
        "https://example.com/run/1",
        "https://example.com/run/2",
    ]


def test_get_story_specs_test_evidence_string():
    with patch(
        "po.get_item",
        new=AsyncMock(return_value={"test_evidence": "https://a.com, https://b.com"}),
    ):
        result = asyncio.run(get_story_specs("COM-607"))

    assert result["test_evidence"] == ["https://a.com", "https://b.com"]


def test_parse_blocked_by_none():
    assert _parse_blocked_by(None) == []


def test_parse_blocked_by_string():
    assert _parse_blocked_by(" a, b ,c ") == ["a", "b", "c"]


def test_parse_blocked_by_list():
    assert _parse_blocked_by([" a ", 2]) == ["a", "2"]


def test_parse_blocked_by_unexpected():
    assert _parse_blocked_by(123) == []


def test_list_story_specs():
    with patch(
        "po.query_items",
        new=AsyncMock(
            return_value=[
                {"id": "focus:vimal"},
                {
                    "id": "specs:COM-607",
                    "acceptance_criteria": "AC",
                    "test_notes": "TN",
                    "copilot_prompt": "",
                    "blocked_by": ["COM-188"],
                    "started_at": None,
                    "completed_at": None,
                },
            ]
        ),
    ) as q:
        result = asyncio.run(list_story_specs())

    assert result == [
        {
            "identifier": "COM-607",
            "acceptance_criteria": "AC",
            "test_notes": "TN",
            "copilot_prompt": "",
            "blocked_by": ["COM-188"],
            "rollback_steps": [],
            "test_evidence": [],
            "failure_handling": "",
            "started_at": None,
            "completed_at": None,
            **QA_DEFAULTS,
        }
    ]
    q.assert_awaited_once_with("po", id_prefix="specs:")


def test_list_story_specs_returns_rollback_steps_and_failure_handling():
    with patch(
        "po.query_items",
        new=AsyncMock(
            return_value=[
                {
                    "id": "specs:COM-607",
                    "rollback_steps": "restore database, restart service",
                    "failure_handling": "Notify the on-call engineer.",
                }
            ]
        ),
    ):
        result = asyncio.run(list_story_specs())

    assert result == [
        {
            "identifier": "COM-607",
            "acceptance_criteria": "",
            "test_notes": "",
            "copilot_prompt": "",
            "blocked_by": [],
            "rollback_steps": ["restore database", "restart service"],
            "test_evidence": [],
            "failure_handling": "Notify the on-call engineer.",
            "started_at": None,
            "completed_at": None,
            **QA_DEFAULTS,
        }
    ]


def test_list_story_specs_returns_test_evidence():
    with patch(
        "po.query_items",
        new=AsyncMock(
            return_value=[
                {
                    "id": "specs:COM-607",
                    "test_evidence": "https://a.com, https://b.com",
                }
            ]
        ),
    ):
        result = asyncio.run(list_story_specs())

    assert result == [
        {
            "identifier": "COM-607",
            "acceptance_criteria": "",
            "test_notes": "",
            "copilot_prompt": "",
            "blocked_by": [],
            "rollback_steps": [],
            "test_evidence": ["https://a.com", "https://b.com"],
            "failure_handling": "",
            "started_at": None,
            "completed_at": None,
            **QA_DEFAULTS,
        }
    ]


def test_set_story_specs_calls_put_item():
    with (
        patch("po.get_item", new=AsyncMock(return_value=None)),
        patch("po.put_item", new=AsyncMock()) as p,
    ):
        result = asyncio.run(set_story_specs("COM-607", "AC", "TN", "run npm test"))

    assert result == {
        "identifier": "COM-607",
        "acceptance_criteria": "AC",
        "test_notes": "TN",
        "copilot_prompt": "run npm test",
        "blocked_by": [],
        "rollback_steps": [],
        "test_evidence": [],
        "failure_handling": "",
        "started_at": None,
        "completed_at": None,
        **QA_DEFAULTS,
    }
    p.assert_awaited_once_with(
        "po",
        "specs:COM-607",
        acceptance_criteria="AC",
        test_notes="TN",
        copilot_prompt="run npm test",
        blocked_by=[],
        rollback_steps=[],
        failure_handling="",
        test_evidence=[],
        started_at=None,
        completed_at=None,
    )


def test_set_story_specs_persists_rollback_steps_and_failure_handling():
    with (
        patch("po.get_item", new=AsyncMock(return_value=None)),
        patch("po.put_item", new=AsyncMock()) as p,
    ):
        result = asyncio.run(
            set_story_specs(
                "COM-607",
                "AC",
                "TN",
                "run npm test",
                [],
                ["restore database", "restart service"],
                "Notify the on-call engineer.",
            )
        )

    assert result["rollback_steps"] == ["restore database", "restart service"]
    assert result["failure_handling"] == "Notify the on-call engineer."
    p.assert_awaited_once_with(
        "po",
        "specs:COM-607",
        acceptance_criteria="AC",
        test_notes="TN",
        copilot_prompt="run npm test",
        blocked_by=[],
        rollback_steps=["restore database", "restart service"],
        failure_handling="Notify the on-call engineer.",
        test_evidence=[],
        started_at=None,
        completed_at=None,
    )


def test_set_story_specs_persists_test_evidence():
    with (
        patch("po.get_item", new=AsyncMock(return_value=None)),
        patch("po.put_item", new=AsyncMock()) as p,
    ):
        result = asyncio.run(
            set_story_specs(
                "COM-607",
                "AC",
                "TN",
                "run npm test",
                [],
                [],
                "Notify",
                ["https://example.com/run/1", "https://example.com/run/2"],
            )
        )

    assert result["test_evidence"] == [
        "https://example.com/run/1",
        "https://example.com/run/2",
    ]
    p.assert_awaited_once_with(
        "po",
        "specs:COM-607",
        acceptance_criteria="AC",
        test_notes="TN",
        copilot_prompt="run npm test",
        blocked_by=[],
        rollback_steps=[],
        failure_handling="Notify",
        test_evidence=[
            "https://example.com/run/1",
            "https://example.com/run/2",
        ],
        started_at=None,
        completed_at=None,
    )


def test_get_story_specs_route(client):
    result = {
        "identifier": "COM-607",
        "acceptance_criteria": "AC",
        "test_notes": "TN",
        "copilot_prompt": "",
        "blocked_by": [],
        "rollback_steps": [],
        "test_evidence": [],
        "failure_handling": "",
        "started_at": None,
        "completed_at": None,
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
        "copilot_prompt": "run npm test",
        "blocked_by": [],
        "rollback_steps": ["restore database"],
        "test_evidence": ["https://example.com/run/1"],
        "failure_handling": "Notify the on-call engineer.",
        "started_at": None,
        "completed_at": None,
    }
    with patch(
        "sophia_routes.set_story_specs", new=AsyncMock(return_value=result)
    ) as s:
        response = client.post(
            "/po/story/COM-607/specs",
            json={
                "acceptance_criteria": "AC",
                "test_notes": "TN",
                "copilot_prompt": "run npm test",
                "rollback_steps": ["restore database"],
                "test_evidence": ["https://example.com/run/1"],
                "failure_handling": "Notify the on-call engineer.",
            },
        )

    assert response.status_code == 200
    assert response.json() == result
    s.assert_awaited_once_with(
        "COM-607",
        "AC",
        "TN",
        "run npm test",
        [],
        ["restore database"],
        "Notify the on-call engineer.",
        ["https://example.com/run/1"],
    )
