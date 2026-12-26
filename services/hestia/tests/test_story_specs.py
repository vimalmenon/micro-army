"""Tests for per-story acceptance criteria, test notes, Copilot prompt, and dependency tracking."""

import asyncio
from unittest.mock import ANY, AsyncMock, patch

import po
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
    with patch("po.get_item_strict", new=AsyncMock(return_value=None)) as g:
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
        "po.get_item_strict",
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
        "po.get_item_strict",
        new=AsyncMock(return_value={"copilot_prompt": "run npm test"}),
    ):
        result = asyncio.run(get_story_specs("COM-607"))

    assert result["copilot_prompt"] == "run npm test"


def test_get_story_specs_returns_blocked_by():
    with patch(
        "po.get_item_strict",
        new=AsyncMock(return_value={"blocked_by": ["COM-188", "COM-186"]}),
    ):
        result = asyncio.run(get_story_specs("COM-607"))

    assert result["blocked_by"] == ["COM-188", "COM-186"]


def test_get_story_specs_blocked_by_string():
    with patch(
        "po.get_item_strict",
        new=AsyncMock(return_value={"blocked_by": "COM-188, COM-186"}),
    ):
        result = asyncio.run(get_story_specs("COM-607"))

    assert result["blocked_by"] == ["COM-188", "COM-186"]


def test_get_story_specs_returns_blocked_questions():
    questions = [
        {
            "id": "q1",
            "text": "Which surfaces have you verified?",
            "options": [{"label": "All", "recommended": True}, {"label": "None"}],
            "allow_other": True,
            "asked_at": "2026-12-19T04:00:00Z",
            "asked_by": "elara",
        }
    ]
    with patch(
        "po.get_item_strict",
        new=AsyncMock(return_value={"blocked_questions": questions}),
    ):
        result = asyncio.run(get_story_specs("COM-607"))

    assert result["blocked_questions"] == questions


def test_get_story_specs_blocked_questions_default_empty():
    with patch("po.get_item_strict", new=AsyncMock(return_value=None)):
        result = asyncio.run(get_story_specs("COM-607"))

    assert result["blocked_questions"] == []


def test_story_specs_response_model_exposes_blocked_questions():
    from sophia_models import StorySpecs

    questions = [{"id": "q1", "text": "Which surfaces?", "options": []}]
    specs = StorySpecs(identifier="COM-607", blocked_questions=questions)

    assert specs.blocked_questions == questions


def test_get_story_specs_returns_rollback_steps_and_failure_handling():
    with patch(
        "po.get_item_strict",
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
        "po.get_item_strict",
        new=AsyncMock(
            return_value={"rollback_steps": "restore database, restart service"}
        ),
    ):
        result = asyncio.run(get_story_specs("COM-607"))

    assert result["rollback_steps"] == ["restore database", "restart service"]


def test_get_story_specs_returns_test_evidence():
    with patch(
        "po.get_item_strict",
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
        "po.get_item_strict",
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
            "blocked_questions": [],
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
            "blocked_questions": [],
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
            "blocked_questions": [],
            "started_at": None,
            "completed_at": None,
            **QA_DEFAULTS,
        }
    ]


def test_set_story_specs_updates_only_spec_fields():
    with patch(
        "po.update_item_fields",
        new=AsyncMock(side_effect=lambda app, key, fields, **kw: fields),
    ) as p:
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
        "blocked_questions": [],
        "started_at": None,
        "completed_at": None,
        **QA_DEFAULTS,
    }
    p.assert_awaited_once_with(
        "po",
        "specs:COM-607",
        {
            "acceptance_criteria": "AC",
            "test_notes": "TN",
            "copilot_prompt": "run npm test",
            "blocked_by": [],
            "rollback_steps": [],
            "failure_handling": "",
            "test_evidence": [],
            "specs_revision": ANY,
        },
        remove_fields=[
            "qa_verdict",
            "qa_findings",
            "qa_evidence",
            "qa_reviewed_at",
            "qa_reviewer",
            "qa_submission_token",
        ],
    )


def test_set_story_specs_persists_rollback_steps_and_failure_handling():
    with patch(
        "po.update_item_fields",
        new=AsyncMock(side_effect=lambda app, key, fields, **kw: fields),
    ) as p:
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
    _, _, fields = p.await_args.args
    assert fields["rollback_steps"] == result["rollback_steps"]
    assert fields["failure_handling"] == result["failure_handling"]


def test_set_story_specs_persists_test_evidence():
    with patch(
        "po.update_item_fields",
        new=AsyncMock(side_effect=lambda app, key, fields, **kw: fields),
    ) as p:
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
    assert p.await_args.args[2]["test_evidence"] == result["test_evidence"]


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
        "blocked_questions": [],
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
        "blocked_questions": [],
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


def test_identical_specs_publish_is_noop_no_history_no_issue_mutation(monkeypatch):
    monkeypatch.setattr(po.settings, "issue_store", "mnemosyne")
    stored = {
        "specs_revision": "rev-1",
        "acceptance_criteria": "No-op criteria",
        "test_notes": "No-op notes",
        "copilot_prompt": "No-op prompt",
        "blocked_by": ["COM-1"],
        "rollback_steps": ["rollback"],
        "failure_handling": "Notify on-call",
        "test_evidence": ["https://example.com/run/1"],
    }
    story = {
        "identifier": "COM-2711",
        "title": "Add focused no-op specs publish test",
        "description": "Story",
        "state": "In Review",
        "qa_verdict": "pass",
        "qa_findings": "none",
        "qa_evidence": ["https://example.com/evidence/1"],
        "qa_reviewed_at": "2026-12-18T00:00:00Z",
        "qa_reviewer": "qa",
        "qa_submission_token": "token-abc",
        "qa_specs_revision": "rev-1",
        "updated_at": "2026-12-18T01:00:00Z",
        "completed_at": None,
    }
    before = dict(story)

    with (
        patch("po.get_item_strict", new=AsyncMock(return_value=stored)) as get_item,
        patch("po.get_issue", new=AsyncMock(return_value=story)) as get_issue,
        patch("po.update_item_fields", new=AsyncMock()) as update_item,
        patch.object(
            po.mnemosyne_client, "update_issue", new=AsyncMock()
        ) as update_issue,
    ):
        result = asyncio.run(
            po.set_story_specs(
                "COM-2711",
                acceptance_criteria="No-op criteria",
                test_notes="No-op notes",
                copilot_prompt="No-op prompt",
                blocked_by=["COM-1"],
                rollback_steps=["rollback"],
                failure_handling="Notify on-call",
                test_evidence=["https://example.com/run/1"],
            )
        )

    assert story == before
    assert story["state"] == "In Review"
    assert story["qa_verdict"] == "pass"
    assert story["qa_submission_token"] == "token-abc"
    assert story["updated_at"] == "2026-12-18T01:00:00Z"
    update_issue.assert_not_awaited()
    update_item.assert_not_awaited()
    get_item.assert_awaited_once_with("po", "specs:COM-2711")
    get_issue.assert_awaited_once_with("COM-2711")
    assert result["qa_verdict"] == "pass"
    assert result["qa_submission_token"] == "token-abc:rev-1"
    assert result["acceptance_criteria"] == "No-op criteria"
    assert result["test_notes"] == "No-op notes"


def test_story_specs_accepts_acceptance_criteria_as_list():
    """COM-48: Clio may return acceptance_criteria as a list; model must coerce to str."""
    from sophia_models import StorySpecs

    specs = StorySpecs(
        identifier="COM-48",
        acceptance_criteria=["First criterion", "Second criterion", ""],
    )
    assert specs.acceptance_criteria == "First criterion\nSecond criterion"


def test_story_specs_accepts_all_str_fields_as_lists():
    """COM-48: all str fields defensively coerce lists to newline-joined strings."""
    from sophia_models import StorySpecs

    specs = StorySpecs(
        identifier="COM-48",
        acceptance_criteria=["AC1", "AC2"],
        test_notes=["Note 1", "Note 2"],
        copilot_prompt=["Prompt 1", "Prompt 2"],
        failure_handling=["Handle 1", "Handle 2"],
        qa_findings=["Finding 1", "Finding 2"],
        qa_story_description=["Desc 1", "Desc 2"],
    )
    assert specs.acceptance_criteria == "AC1\nAC2"
    assert specs.test_notes == "Note 1\nNote 2"
    assert specs.copilot_prompt == "Prompt 1\nPrompt 2"
    assert specs.failure_handling == "Handle 1\nHandle 2"
    assert specs.qa_findings == "Finding 1\nFinding 2"
    assert specs.qa_story_description == "Desc 1\nDesc 2"


def test_story_specs_accepts_str_fields_as_strings():
    """COM-48: string inputs still work unchanged."""
    from sophia_models import StorySpecs

    specs = StorySpecs(
        identifier="COM-48",
        acceptance_criteria="Single criterion",
        test_notes="Single note",
        copilot_prompt="Single prompt",
        failure_handling="Single handling",
        qa_findings="Single finding",
        qa_story_description="Single description",
    )
    assert specs.acceptance_criteria == "Single criterion"
    assert specs.test_notes == "Single note"
    assert specs.copilot_prompt == "Single prompt"
    assert specs.failure_handling == "Single handling"
    assert specs.qa_findings == "Single finding"
    assert specs.qa_story_description == "Single description"


def test_story_specs_accepts_none_for_str_fields():
    """COM-48: None coerces to '' for required str fields, None for optional ones."""
    from sophia_models import StorySpecs

    specs = StorySpecs(
        identifier="COM-48",
        acceptance_criteria=None,
        test_notes=None,
        copilot_prompt=None,
        failure_handling=None,
        qa_findings=None,
        qa_story_description=None,
    )
    assert specs.acceptance_criteria == ""
    assert specs.test_notes == ""
    assert specs.copilot_prompt == ""
    assert specs.failure_handling == ""
    assert specs.qa_findings == ""
    assert specs.qa_story_description is None


def test_po_list_story_specs_coerces_list_acceptance_criteria(client, headers, monkeypatch):
    """COM-48: GET /po/specs returns 200 when Clio returns acceptance_criteria as a list."""
    specs = [
        {
            "identifier": "COM-48",
            "acceptance_criteria": ["AC1", "AC2"],
            "test_notes": "",
            "copilot_prompt": "",
            "blocked_by": [],
            "rollback_steps": [],
            "test_evidence": [],
            "failure_handling": "",
            "blocked_questions": [],
        }
    ]
    with patch("sophia_routes.list_story_specs", new=AsyncMock(return_value=specs)):
        resp = client.get("/po/specs", headers=headers)
    assert resp.status_code == 200
    data = resp.json()
    assert len(data) == 1
    assert data[0]["identifier"] == "COM-48"
    assert data[0]["acceptance_criteria"] == "AC1\nAC2"


def test_po_get_story_specs_coerces_list_acceptance_criteria(client, headers, monkeypatch):
    """COM-48: GET /po/story/{id}/specs returns 200 when Clio returns a list."""
    specs = {
        "identifier": "COM-48",
        "acceptance_criteria": ["AC1", "AC2"],
        "test_notes": "",
        "copilot_prompt": "",
        "blocked_by": [],
        "rollback_steps": [],
        "test_evidence": [],
        "failure_handling": "",
        "blocked_questions": [],
    }
    with patch("sophia_routes.get_story_specs", new=AsyncMock(return_value=specs)):
        resp = client.get("/po/story/COM-48/specs", headers=headers)
    assert resp.status_code == 200
    data = resp.json()
    assert data["identifier"] == "COM-48"
    assert data["acceptance_criteria"] == "AC1\nAC2"
