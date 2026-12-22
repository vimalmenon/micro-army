"""COM-10108: active lessons appear in Oracle, PO and Apollo prompts."""

import asyncio
import json
from copy import deepcopy
from unittest.mock import AsyncMock

import agent_lessons as lessons_store
import code_analysis
import oracle
import po
import scope_profiles


def _documents(monkeypatch):
    docs = {}

    async def get_item(app, key):
        return deepcopy(docs.get((app, key)))

    async def put_item(app, key, **fields):
        docs[app, key] = deepcopy(fields)

    monkeypatch.setattr(lessons_store, "get_item", get_item)
    monkeypatch.setattr(lessons_store, "put_item", put_item)
    monkeypatch.setattr(
        scope_profiles,
        "get_active_profile_focus",
        AsyncMock(
            return_value={
                "profile": "vimalmenon",
                "exists": True,
                "label": "Vimal Menon",
                "scope_text": "",
                "in_scope": [],
                "out_of_scope": [],
                "focus": None,
                "focus_feature": None,
            }
        ),
    )
    return docs


def test_oracle_prompt_includes_active_lessons_and_excludes_retired(monkeypatch):
    _documents(monkeypatch)
    asyncio.run(
        lessons_store.add_lesson("oracle", "Oracle active lesson text", evidence="e")
    )
    asyncio.run(
        lessons_store.add_lesson(
            "oracle", "Oracle profile lesson text", scope="profile", profile_id="vimalmenon", evidence="e"
        )
    )
    retired = asyncio.run(
        lessons_store.add_lesson("oracle", "Oracle retired lesson text", evidence="e")
    )
    asyncio.run(lessons_store.retire_lesson("oracle", retired["id"]))
    generate = AsyncMock(
        return_value=json.dumps(
            {
                "decision": "Proceed",
                "rationale": "Because",
                "guideline_ids": ["g1"],
                "clarifying_question": "",
            }
        )
    )
    monkeypatch.setattr(oracle, "generate_text", generate)
    monkeypatch.setattr(oracle, "list_guidelines", AsyncMock(return_value=[{"id": "g1", "title": "Rule", "content": "Follow"}]), raising=False)
    monkeypatch.setattr(oracle, "get_scope_text", AsyncMock(return_value="all"), raising=False)
    monkeypatch.setattr(oracle, "get_knowledge_context", AsyncMock(return_value="notes"), raising=False)
    monkeypatch.setattr(oracle, "get_parameters", AsyncMock(return_value=[]), raising=False)
    monkeypatch.setattr(oracle, "record_active_profile_usage", AsyncMock(), raising=False)
    monkeypatch.setattr(oracle, "_append_decision_to_wiki", AsyncMock(), raising=False)
    monkeypatch.setattr(oracle, "get_article", AsyncMock(return_value={}), raising=False)

    asyncio.run(oracle.query_oracle("Should we ship?"))

    call = generate.await_args
    system = call.kwargs.get("system") or (call.args[1] if len(call.args) > 1 else "")
    assert "Oracle active lesson text" in system
    assert "Oracle profile lesson text" in system
    assert "Oracle retired lesson text" not in system
    assert "advisory background only" in system
    assert "do not override the tool's rules" in system


def test_po_prompt_includes_active_lessons_and_excludes_retired(monkeypatch):
    _documents(monkeypatch)
    asyncio.run(
        lessons_store.add_lesson("product-owner", "PO active lesson text", evidence="e")
    )
    asyncio.run(
        lessons_store.add_lesson(
            "product-owner",
            "PO profile lesson text",
            scope="profile",
            profile_id="vimalmenon",
            evidence="e",
        )
    )
    retired = asyncio.run(
        lessons_store.add_lesson("product-owner", "PO retired lesson text", evidence="e")
    )
    asyncio.run(lessons_store.retire_lesson("product-owner", retired["id"]))
    generate = AsyncMock(return_value="response")
    monkeypatch.setattr(po, "generate_text", generate)

    asyncio.run(po._generate_text_with_lessons("prompt"))

    system = generate.await_args.kwargs["system"]
    assert "PO active lesson text" in system
    assert "PO profile lesson text" in system
    assert "PO retired lesson text" not in system
    assert "advisory background only" in system


def test_apollo_analysis_and_review_prompts_include_active_lessons(monkeypatch):
    _documents(monkeypatch)
    asyncio.run(
        lessons_store.add_lesson("code-analyst", "Apollo active lesson text", evidence="e")
    )
    asyncio.run(
        lessons_store.add_lesson(
            "code-analyst",
            "Apollo profile lesson text",
            scope="profile",
            profile_id="vimalmenon",
            evidence="e",
        )
    )
    retired = asyncio.run(
        lessons_store.add_lesson("code-analyst", "Apollo retired lesson text", evidence="e")
    )
    asyncio.run(lessons_store.retire_lesson("code-analyst", retired["id"]))
    generate = AsyncMock(
        return_value=json.dumps(
            {
                "risk": "low",
                "effort": "S",
                "affected_files": [],
                "standards": [],
                "notes": "ok",
            }
        )
    )
    monkeypatch.setattr(code_analysis.pythia_client, "generate_text", generate)
    monkeypatch.setattr(code_analysis, "get_article", AsyncMock(return_value={}))
    monkeypatch.setattr(code_analysis, "fail_soft_call", AsyncMock(return_value={}))
    monkeypatch.setattr(code_analysis, "_active_code_context", AsyncMock(return_value=None))
    monkeypatch.setattr(
        code_analysis.issue_client,
        "get_issue",
        AsyncMock(return_value={"title": "Add page", "description": "desc"}),
    )
    monkeypatch.setattr(code_analysis, "put_item", AsyncMock(), raising=False)
    monkeypatch.setattr(code_analysis, "_append_knowledge", AsyncMock(), raising=False)
    monkeypatch.setattr(code_analysis, "_load_review_articles", AsyncMock(return_value={}))

    asyncio.run(code_analysis.analyze_story("COM-1", repo_context="evidence"))
    system = generate.await_args.kwargs["system"]
    assert "Apollo active lesson text" in system
    assert "Apollo profile lesson text" in system
    assert "Apollo retired lesson text" not in system
    assert "advisory background only" in system

    generate.reset_mock()
    asyncio.run(code_analysis.review_story({"title": "Update dependency"}))
    system = generate.await_args.kwargs["system"]
    assert "Apollo active lesson text" in system
    assert "Apollo profile lesson text" in system
    assert "Apollo retired lesson text" not in system
    assert "advisory background only" in system
