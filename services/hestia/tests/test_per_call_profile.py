"""COM-10537: optional per-call profile on Oracle query and PO generation."""

import asyncio
import json
from unittest.mock import AsyncMock, patch

import oracle
import po
import pytest
from pydantic import ValidationError
from scope_profiles import UnknownScopeProfileError
from sophia_models import (
    CreateStoryFromInputRequest,
    CreateStoryRequest,
    OracleDecision,
    OracleQueryRequest,
)

from shared.profiles import ProfileLabelError


def _oracle_context(profile="vimalmenon"):
    return {
        "profile": profile,
        "exists": True,
        "label": profile.title(),
        "scope_text": "Legacy scope",
        "in_scope": ["portfolio"],
        "out_of_scope": ["admin"],
        "focus": "Legacy focus",
        "focus_feature": "SEO",
    }


def _run_oracle(profile=None, context=None, error=None):
    response = json.dumps(
        {
            "decision": "Ship it",
            "rationale": "Because",
            "guideline_ids": ["g1"],
            "clarifying_question": "",
        }
    )
    generate = AsyncMock(return_value=response)
    get_focus = AsyncMock(return_value=context or _oracle_context())
    if error is not None:
        get_focus = AsyncMock(side_effect=error)
    scopes = {"admin": "Admin platform scope", "vimalmenon": "Vimal portfolio scope"}
    focuses = {"admin": "Platform reliability", "vimalmenon": "SEO growth"}
    with (
        patch(
            "oracle.list_guidelines",
            new=AsyncMock(return_value=[{"id": "g1", "title": "T", "content": "C"}]),
        ),
        patch("oracle.get_scope_text", new=AsyncMock(side_effect=scopes.__getitem__)),
        patch(
            "oracle.list_focus_areas",
            new=AsyncMock(side_effect=lambda *, profile: {"active": focuses[profile]}),
        ),
        patch("oracle.get_knowledge_context", new=AsyncMock(return_value="")),
        patch("oracle.get_parameters", new=AsyncMock(return_value=[])),
        patch("oracle.generate_text", new=generate),
        patch("oracle._append_decision_to_wiki", new=AsyncMock()),
        patch("oracle.record_active_profile_usage", new=AsyncMock()),
        patch("oracle.profile_guardrails.capture_agent_run", new=AsyncMock()),
        patch.object(oracle.scope_profiles, "get_profile_focus", get_focus),
        patch.object(
            oracle.scope_profiles,
            "get_active_profile_focus",
            AsyncMock(return_value=_oracle_context("admin")),
        ),
    ):
        result = asyncio.run(oracle.query_oracle("Should we ship?", profile=profile))
    return result, generate, get_focus


def test_oracle_explicit_profile_loads_that_profile_scope_and_focus():
    result, generate, get_focus = _run_oracle(profile="vimalmenon")
    assert result["profile"] == "vimalmenon"
    assert get_focus.await_args.args == ("vimalmenon",)
    system = generate.await_args.args[1]
    assert "Vimal portfolio scope" in system
    assert "current Oracle focus for profile vimalmenon is: SEO growth" in system
    assert "Admin platform scope" not in system


def test_oracle_omitted_profile_uses_active_profile():
    result, generate, get_focus = _run_oracle(profile=None)
    assert result["profile"] == "admin"
    get_focus.assert_not_awaited()
    system = generate.await_args.args[1]
    assert "Admin platform scope" in system
    assert "current Oracle focus for profile admin is: Platform reliability" in system


def test_oracle_unknown_profile_is_clear_error():
    with pytest.raises(UnknownScopeProfileError, match="unknown profile 'ghost'"):
        _run_oracle(
            profile="ghost",
            error=UnknownScopeProfileError("unknown profile 'ghost'"),
        )


def test_oracle_route_echoes_profile_and_returns_404_unknown(client, admin_headers):
    decision = {
        "id": "dc-1",
        "profile": "vimalmenon",
        "question": "q",
        "decision": "yes",
        "rationale": "r",
        "clarifying_question": "",
        "guidelines_used": [],
        "created_at": "2026-01-01T00:00:00+00:00",
    }
    with patch("src.main.query_oracle", new=AsyncMock(return_value=decision)) as query:
        response = client.post(
            "/api/v1/oracle/query",
            headers=admin_headers,
            json={"question": "q", "profile": "vimalmenon"},
        )
    assert response.status_code == 200
    assert response.json()["decision"]["profile"] == "vimalmenon"
    query.assert_awaited_once_with("q", profile="vimalmenon")

    with patch(
        "src.main.query_oracle",
        new=AsyncMock(side_effect=UnknownScopeProfileError("unknown profile 'ghost'")),
    ):
        response = client.post(
            "/api/v1/oracle/query",
            headers=admin_headers,
            json={"question": "q", "profile": "ghost"},
        )
    assert response.status_code == 404
    assert "unknown profile 'ghost'" in response.json()["detail"]


def _active(profile="vimalmenon", focus="Portfolio content"):
    return {
        "profile": profile,
        "exists": True,
        "label": profile.title(),
        "scope_text": f"{profile} scope",
        "in_scope": [],
        "out_of_scope": [],
        "focus": focus,
        "focus_feature": None,
    }


def test_po_create_story_defaults_to_quota_profile_and_explicit_wins():
    created = {"identifier": "COM-77", "url": "https://example/COM-77"}
    allocations = {"admin": 20, "vimalmenon": 30, "completeautomate": 50}
    with (
        patch("po.get_allocations", new=AsyncMock(return_value=allocations)),
        patch("po.get_backlog", new=AsyncMock(return_value=[])),
        patch("po.review_and_refine_story", new=AsyncMock(return_value={})),
        patch("po.create_issue", new=AsyncMock(return_value=created)) as create,
        patch("po.classify_story_on_create", new=AsyncMock()),
        patch("po._audit", new=AsyncMock()),
    ):
        result = asyncio.run(po.create_story("Unmapped task"))
        assert create.await_args.args[4] == ["profile:completeautomate"]
        assert result["profile"] == "completeautomate"
        assert result["profile_choice"]["source"] == "quota_deficit"
        create.reset_mock()
        asyncio.run(po.create_story("Unmapped task", profile="admin"))
        assert create.await_args.args[4] == ["profile:admin"]
    with pytest.raises(ProfileLabelError):
        asyncio.run(po.create_story("Unmapped task", profile="ghost"))


def test_po_create_from_input_defaults_to_quota_profile():
    allocations = {"admin": 20, "vimalmenon": 30, "completeautomate": 50}
    with (
        patch("po.get_allocations", new=AsyncMock(return_value=allocations)),
        patch("po.get_backlog", new=AsyncMock(return_value=[])),
        patch.object(
            po.scope_profiles,
            "get_profile_focus",
            new=AsyncMock(return_value=_active("completeautomate", "SEO")),
        ),
        patch("po._load_story_template", new=AsyncMock(return_value=None)),
        patch("po._story_template_text", new=AsyncMock(return_value="")),
        patch(
            "po._record_story_template_use",
            new=AsyncMock(
                return_value={
                    "template_id": None,
                    "template_version": None,
                    "template_version_id": None,
                }
            ),
        ),
        patch(
            "po._generate_text_with_lessons",
            new=AsyncMock(
                return_value='{"title": "Landing page", "description": "d", "priority": 3}'
            ),
        ) as generate,
        patch(
            "po.create_issue",
            new=AsyncMock(return_value={"identifier": "COM-78", "url": None}),
        ) as create,
        patch("po.classify_story_on_create", new=AsyncMock()),
    ):
        result = asyncio.run(po.create_story_from_input("Improve landing"))
    assert create.await_args.kwargs["labels"] == ["profile:completeautomate"]
    assert result["profile"] == "completeautomate"
    assert result["profile_choice"]["source"] == "quota_deficit"
    assert "Target profile: completeautomate." in generate.await_args.args[0]
    assert "Focus for this profile: SEO." in generate.await_args.args[0]


def test_po_suggest_story_uses_per_call_or_quota_profile():
    allocations = {"admin": 20, "vimalmenon": 30, "completeautomate": 50}
    with (
        patch("po.get_allocations", new=AsyncMock(return_value=allocations)),
        patch("po.get_backlog", new=AsyncMock(return_value=[])),
        patch.object(
            po.scope_profiles,
            "get_profile_focus",
            new=AsyncMock(return_value=_active("admin", "Platform")),
        ),
        patch("po._load_story_template", new=AsyncMock(return_value=None)),
        patch("po._story_template_text", new=AsyncMock(return_value="")),
        patch(
            "po._record_story_template_use",
            new=AsyncMock(
                return_value={
                    "template_id": None,
                    "template_version": None,
                    "template_version_id": None,
                }
            ),
        ),
        patch(
            "po._generate_text_with_lessons",
            new=AsyncMock(
                return_value='{"title": "New story", "description": "d", "priority": 3}'
            ),
        ) as generate,
        patch("po.review_and_refine_story", new=AsyncMock(return_value={})),
        patch("po.get_focus", new=AsyncMock(return_value="Portfolio content")),
    ):
        result = asyncio.run(po.suggest_story(profile="admin"))
        assert result["profile"] == "admin"
        assert result["profile_choice"]["source"] == "explicit"
        prompt = generate.await_args.args[0]
        assert "Target profile: admin." in prompt
        assert "Focus for this profile: Platform." in prompt
        generate.reset_mock()
        result = asyncio.run(po.suggest_story())
        assert result["profile"] == "completeautomate"
        assert result["profile_choice"]["source"] == "quota_deficit"
        assert "Target profile: completeautomate." in generate.await_args.args[0]
    with pytest.raises(ProfileLabelError):
        asyncio.run(po.suggest_story(profile="ghost"))


def test_models_allow_omitted_profile_and_reject_unknown():
    assert OracleQueryRequest(question="q").profile is None
    assert CreateStoryRequest(title="t").profile is None
    assert CreateStoryFromInputRequest(input="i").profile is None
    with pytest.raises(ValidationError):
        CreateStoryRequest(title="t", profile="ghost")
    with pytest.raises(ValidationError):
        CreateStoryFromInputRequest(input="i", profile="ghost")
    decision = OracleDecision(
        id="d",
        question="q",
        decision="yes",
        rationale="r",
        created_at="now",
        profile="admin",
    )
    assert decision.profile == "admin"
