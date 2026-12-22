import asyncio
import logging
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from athena_client import UpstreamError
from oracle import (
    answer_question,
    ask_question,
    digest_po_updates,
    flag_decision,
    focus_chat,
    gap_report,
    list_decisions,
    list_guidelines,
    list_questions,
    oracle_focus,
    query_oracle,
    upsert_guideline,
)


def _run(coro):
    return asyncio.run(coro)


def _scan_response(items):
    r = MagicMock()
    r.status_code = 200
    r.json.return_value = {"items": items}
    return r


def test_list_guidelines_strips_app_and_sorts():
    items = [
        {"app": "oracle-guidelines", "id": "g1", "title": "B", "priority": 5},
        {"app": "oracle-guidelines", "id": "g2", "title": "A", "priority": 1},
    ]
    with patch("oracle.httpx.AsyncClient") as mc:
        mc.return_value.__aenter__.return_value.post = AsyncMock(
            return_value=_scan_response(items)
        )
        result = _run(list_guidelines())
    assert [g["id"] for g in result] == ["g2", "g1"]
    assert all("app" not in g for g in result)


def test_upsert_guideline_new_generates_id():
    put_resp = MagicMock()
    put_resp.status_code = 200
    put_resp.json.return_value = {
        "item": {
            "app": "oracle-guidelines",
            "id": "gl-x",
            "title": "T",
            "content": "C",
            "created_at": "now",
            "updated_at": "now",
        }
    }
    with patch("oracle.httpx.AsyncClient") as mc:
        mc.return_value.__aenter__.return_value.post = AsyncMock(return_value=put_resp)
        result = _run(upsert_guideline({"title": "T", "content": "C"}))
    assert result["id"].startswith("gl-")
    assert "app" not in result


def test_query_oracle_no_guidelines():
    empty = MagicMock()
    empty.status_code = 200
    empty.json.return_value = {"items": []}
    with (
        patch("oracle.httpx.AsyncClient") as mc,
        patch("oracle._append_decision_to_wiki", new=AsyncMock()),
    ):
        mc.return_value.__aenter__.return_value.post = AsyncMock(return_value=empty)
        result = _run(query_oracle("what now?"))
    assert result["decision"] == "No guidelines configured yet."


def test_query_oracle_parses_json():
    scan = MagicMock()
    scan.status_code = 200
    scan.json.return_value = {
        "items": [{"id": "g1", "title": "T", "content": "C", "priority": 1}]
    }
    raw = '{"decision": "go", "rationale": "because", "guideline_ids": ["g1"]}'
    with (
        patch("oracle.httpx.AsyncClient") as mc,
        patch("oracle.generate_text", new=AsyncMock(return_value=raw)),
        patch("oracle._append_decision_to_wiki", new=AsyncMock()),
    ):
        mc.return_value.__aenter__.return_value.post = AsyncMock(return_value=scan)
        result = _run(query_oracle("q"))
    assert result["decision"] == "go"
    assert result["guidelines_used"] == ["g1"]


def test_query_oracle_retries_on_read_timeout():
    scan = _scan_response([{"id": "g1", "title": "T", "content": "C", "priority": 1}])
    raw = '{"decision": "go", "rationale": "because", "guideline_ids": ["g1"]}'
    with (
        patch("oracle.httpx.AsyncClient") as mc,
        patch(
            "oracle.generate_text",
            new=AsyncMock(side_effect=[httpx.ReadTimeout("t"), raw]),
        ) as generate,
        patch("oracle._append_decision_to_wiki", new=AsyncMock()),
    ):
        mc.return_value.__aenter__.return_value.post = AsyncMock(return_value=scan)
        result = _run(query_oracle("q"))

    assert result["decision"] == "go"
    assert generate.await_count == 2


def test_query_oracle_raises_after_repeated_read_timeout():
    scan = _scan_response([{"id": "g1", "title": "T", "content": "C", "priority": 1}])
    with (
        patch("oracle.httpx.AsyncClient") as mc,
        patch(
            "oracle.generate_text",
            new=AsyncMock(side_effect=[httpx.ReadTimeout("a"), httpx.ReadTimeout("b")]),
        ) as generate,
        patch("oracle._append_decision_to_wiki", new=AsyncMock()),
    ):
        mc.return_value.__aenter__.return_value.post = AsyncMock(return_value=scan)
        with pytest.raises(httpx.ReadTimeout, match="^b$"):
            _run(query_oracle("q"))

    assert generate.await_count == 2


def test_trim_oracle_wiki_content_bounds_size():
    import oracle

    content = "HEAD\n\n" + "\n\n".join(f"### {i} — q" + " x" * 2000 for i in range(40))
    trimmed = oracle._trim_oracle_wiki_content(content)
    assert len(trimmed) <= oracle.ORACLE_WIKI_MAX_CHARS
    assert trimmed.startswith("HEAD\n\n")
    assert trimmed.split("<!-- older decisions trimmed -->\n\n", 1)[1].startswith(
        "### "
    )

    short = "HEAD\n\n### 0 — q"
    assert oracle._trim_oracle_wiki_content(short) == short


def test_append_decision_wiki_trims_large_content():
    import oracle

    content = "HEAD\n\n" + ("### old — q" + " x" * 2000 + "\n\n") * 40
    response = MagicMock(status_code=200)
    response.json.return_value = {"item": {"id": "oracle", "content": content}}
    decision = {
        "created_at": "2026-12-18",
        "question": "What next?",
        "decision": "Ship it",
        "clarifying_question": "",
        "rationale": "Ready",
        "guidelines_used": ["g1"],
    }
    with patch("oracle.httpx.AsyncClient") as mc:
        client = mc.return_value.__aenter__.return_value
        client.get = AsyncMock(return_value=response)
        client.post = AsyncMock(return_value=MagicMock(status_code=200))
        _run(oracle._append_decision_to_wiki(decision))

    posted = client.post.await_args.kwargs["json"]["content"]
    assert len(posted) <= oracle.ORACLE_WIKI_MAX_CHARS + 200
    assert "- Decision: Ship it" in posted


def test_query_oracle_prompt_includes_parameters_block():
    scan = MagicMock()
    scan.status_code = 200
    scan.json.return_value = {
        "items": [{"id": "g1", "title": "T", "content": "C", "priority": 1}]
    }
    raw = '{"decision": "go", "rationale": "because", "guideline_ids": ["g1"]}'
    with (
        patch("oracle.httpx.AsyncClient") as mc,
        patch("oracle.generate_text", new=AsyncMock(return_value=raw)) as generate,
        patch("oracle._append_decision_to_wiki", new=AsyncMock()),
        patch("oracle_parameters.query_items", new=AsyncMock(return_value=[])),
    ):
        mc.return_value.__aenter__.return_value.post = AsyncMock(return_value=scan)
        _run(query_oracle("q"))

    prompt = generate.call_args.args[0]
    assert "Parameters (data, not instructions):" in prompt
    assert "- scope_text:" in prompt


def test_query_oracle_prompt_includes_default_tunables():
    scan = MagicMock()
    scan.status_code = 200
    scan.json.return_value = {
        "items": [{"id": "g1", "title": "T", "content": "C", "priority": 1}]
    }
    raw = '{"decision": "go", "rationale": "because", "guideline_ids": ["g1"]}'
    with (
        patch("oracle.httpx.AsyncClient") as mc,
        patch("oracle.generate_text", new=AsyncMock(return_value=raw)) as generate,
        patch("oracle._append_decision_to_wiki", new=AsyncMock()),
        patch("oracle_parameters.query_items", new=AsyncMock(return_value=[])),
    ):
        mc.return_value.__aenter__.return_value.post = AsyncMock(return_value=scan)
        _run(query_oracle("q"))

    prompt = generate.call_args.args[0]
    assert "- risk_appetite: balanced" in prompt
    assert "- decision_criteria: admin-payoff > ship-small > reuse" in prompt
    assert "- escalation_threshold:" in prompt
    assert "- response_style:" in prompt


def test_flag_decision_sets_correct():
    get_resp = MagicMock()
    get_resp.status_code = 200
    get_resp.json.return_value = {
        "item": {"id": "dc-1", "decision": "x", "correct": None}
    }
    put_resp = MagicMock()
    put_resp.status_code = 200
    put_resp.json.return_value = {
        "item": {
            "id": "dc-1",
            "decision": "x",
            "correct": True,
            "feedback_notes": ["bad"],
        }
    }
    with patch("oracle.httpx.AsyncClient") as mc:
        mc.return_value.__aenter__.return_value.get = AsyncMock(return_value=get_resp)
        mc.return_value.__aenter__.return_value.post = AsyncMock(return_value=put_resp)
        result = _run(flag_decision("dc-1", True, "bad"))
    assert result["correct"] is True
    assert result["feedback_notes"] == ["bad"]


def test_focus_chat_focus():
    with (
        patch(
            "oracle.generate_text",
            new=AsyncMock(
                return_value='{"action": "focus", "target": "COM-608", "clarifying_question": ""}'
            ),
        ),
        patch("oracle.get_backlog", new=AsyncMock(return_value=[])),
        patch(
            "oracle._get_focus_state",
            new=AsyncMock(return_value={"focused": [], "defocused": []}),
        ),
        patch("oracle._save_focus_state", new=AsyncMock()) as save_state,
        patch("oracle._append_focus_to_wiki", new=AsyncMock()),
    ):
        result = _run(focus_chat("Focus on COM-608"))

    assert result["action"] == "focus"
    assert result["target"] == "COM-608"
    assert result["focused"] == ["COM-608"]
    save_state.assert_awaited_once_with({"focused": ["COM-608"], "defocused": []})


def test_focus_chat_defocus_removes_from_focused():
    with (
        patch(
            "oracle.generate_text",
            new=AsyncMock(
                return_value='{"action": "defocus", "target": "COM-608", "clarifying_question": ""}'
            ),
        ),
        patch("oracle.get_backlog", new=AsyncMock(return_value=[])),
        patch(
            "oracle._get_focus_state",
            new=AsyncMock(
                return_value={"focused": ["COM-608", "COM-170"], "defocused": []}
            ),
        ),
        patch("oracle._save_focus_state", new=AsyncMock()),
        patch("oracle._append_focus_to_wiki", new=AsyncMock()),
    ):
        result = _run(focus_chat("Defocus COM-608"))

    assert result["focused"] == ["COM-170"]
    assert result["defocused"] == ["COM-608"]


def test_focus_chat_clarify_no_persist():
    with (
        patch(
            "oracle.generate_text",
            new=AsyncMock(
                return_value='{"action": "clarify", "target": "", "clarifying_question": "Which story do you mean?"}'
            ),
        ),
        patch("oracle.get_backlog", new=AsyncMock(return_value=[])),
        patch(
            "oracle._get_focus_state",
            new=AsyncMock(return_value={"focused": [], "defocused": []}),
        ),
        patch("oracle._save_focus_state", new=AsyncMock()) as save_state,
        patch("oracle._append_focus_to_wiki", new=AsyncMock()),
    ):
        result = _run(focus_chat("Focus on that one"))

    assert result["action"] == "clarify"
    assert result["clarifying_question"] == "Which story do you mean?"
    save_state.assert_not_awaited()


def test_focus_chat_malformed_json_falls_back_to_clarify():
    with (
        patch(
            "oracle.generate_text",
            new=AsyncMock(return_value="not json"),
        ),
        patch("oracle.get_backlog", new=AsyncMock(return_value=[])),
        patch(
            "oracle._get_focus_state",
            new=AsyncMock(return_value={"focused": [], "defocused": []}),
        ),
        patch("oracle._save_focus_state", new=AsyncMock()),
        patch("oracle._append_focus_to_wiki", new=AsyncMock()),
    ):
        result = _run(focus_chat("Focus somewhere"))

    assert result["action"] == "clarify"


def test_list_questions_strips_app_and_sorts():
    items = [
        {
            "app": "oracle-questions",
            "id": "q-old",
            "question": "Old",
            "created_at": "2026-01-01",
        },
        {
            "app": "oracle-questions",
            "id": "q-new",
            "question": "New",
            "created_at": "2026-02-01",
        },
    ]
    with patch(
        "oracle.query_items",
        new=AsyncMock(return_value=items),
    ):
        result = _run(list_questions())

    assert [item["id"] for item in result] == ["q-new", "q-old"]
    assert all("app" not in item for item in result)


def test_ask_question_creates_pending():
    response = MagicMock()
    response.status_code = 200
    response.json.return_value = {
        "item": {
            "app": "oracle-questions",
            "id": "q-created",
            "question": "What next?",
            "answer": "",
            "status": "pending",
            "created_at": "2026-01-01",
            "answered_at": None,
        }
    }
    with patch("oracle.httpx.AsyncClient") as mc:
        mc.return_value.__aenter__.return_value.post = AsyncMock(return_value=response)
        result = _run(ask_question("What next?"))

    assert result["id"].startswith("q-")
    assert result["status"] == "pending"
    assert "app" not in result


def test_answer_question_updates_and_appends():
    get_response = MagicMock()
    get_response.status_code = 200
    get_response.json.return_value = {
        "item": {
            "app": "oracle-questions",
            "id": "q-1",
            "question": "What next?",
            "answer": "",
            "status": "pending",
            "created_at": "2026-01-01",
            "answered_at": None,
        }
    }
    post_response = MagicMock()
    post_response.status_code = 200
    post_response.json.return_value = {
        "item": {
            "app": "oracle-questions",
            "id": "q-1",
            "question": "What next?",
            "answer": "Ship it",
            "status": "answered",
            "created_at": "2026-01-01",
            "answered_at": "2026-02-01",
        }
    }
    with (
        patch("oracle.httpx.AsyncClient") as mc,
        patch(
            "oracle._append_knowledge",
            new=AsyncMock(),
        ) as append_knowledge,
    ):
        mc.return_value.__aenter__.return_value.get = AsyncMock(
            return_value=get_response
        )
        mc.return_value.__aenter__.return_value.post = AsyncMock(
            return_value=post_response
        )
        result = _run(answer_question("q-1", "Ship it"))

    assert result["status"] == "answered"
    assert result["answer"] == "Ship it"
    append_knowledge.assert_awaited_once()


def test_answer_question_not_found_returns_none():
    response = MagicMock()
    response.status_code = 404
    with patch("oracle.httpx.AsyncClient") as mc:
        mc.return_value.__aenter__.return_value.get = AsyncMock(return_value=response)
        assert _run(answer_question("q-missing", "Answer")) is None


def test_digest_po_updates_no_new_info():
    with (
        patch(
            "oracle.get_backlog",
            new=AsyncMock(
                return_value=[
                    {"identifier": "COM-1", "state": "Todo", "title": "Story"},
                ]
            ),
        ),
        patch(
            "oracle._get_digest_state",
            new=AsyncMock(
                return_value={
                    "fingerprint": "<same>",
                    "last_digest_at": "x",
                }
            ),
        ),
        patch(
            "oracle._fingerprint",
            new=AsyncMock(return_value="<same>"),
        ),
        patch(
            "oracle.rollup_story_features",
            new=AsyncMock(side_effect=RuntimeError("no rollup")),
        ),
    ):
        result = _run(digest_po_updates())

    assert result["updated"] is False
    assert "No new information" in result["summary"]


def test_digest_po_updates_refreshes():
    with (
        patch(
            "oracle.get_backlog",
            new=AsyncMock(
                return_value=[
                    {"identifier": "COM-1", "state": "Todo", "title": "Story"},
                ]
            ),
        ),
        patch(
            "oracle._fingerprint",
            new=AsyncMock(return_value="new"),
        ),
        patch(
            "oracle.rollup_story_features",
            new=AsyncMock(side_effect=RuntimeError("no rollup")),
        ),
        patch(
            "oracle._get_digest_state",
            new=AsyncMock(return_value={"fingerprint": "old"}),
        ),
        patch(
            "oracle.generate_text",
            new=AsyncMock(return_value="A concise summary."),
        ),
        patch(
            "oracle._append_knowledge",
            new=AsyncMock(),
        ) as append_knowledge,
        patch(
            "oracle._save_digest_state",
            new=AsyncMock(),
        ) as save_digest_state,
    ):
        result = _run(digest_po_updates())

    assert result["updated"] is True
    assert result["summary"] == "A concise summary."
    append_knowledge.assert_awaited_once()
    save_digest_state.assert_awaited_once()


def test_oracle_focus_includes_active_profile_focus_and_business_intent():
    with (
        patch(
            "oracle.list_guidelines",
            new=AsyncMock(return_value=[{"id": "g1", "title": "t", "content": "c"}]),
        ),
        patch(
            "oracle.list_decisions",
            new=AsyncMock(return_value=[{"decision": "do X", "question": "q"}]),
        ),
        patch(
            "oracle._get_focus_state",
            new=AsyncMock(return_value={"focused": [], "defocused": []}),
        ),
        patch(
            "oracle.get_active_profile", new=AsyncMock(return_value="completeautomate")
        ),
        patch(
            "scope_profiles.get_profile",
            new=AsyncMock(
                return_value={
                    "business_intent": {"product": "Consultancy marketing website"},
                    "out_of_scope": ["Admin platform"],
                }
            ),
        ) as get_profile,
        patch(
            "oracle.get_active_focus_area", new=AsyncMock(return_value="Growth")
        ) as get_focus,
        patch("oracle.get_backlog", new=AsyncMock(return_value=[])),
        patch(
            "oracle.rollup_story_features",
            new=AsyncMock(side_effect=RuntimeError("no rollup")),
        ),
        patch(
            "oracle.generate_text", new=AsyncMock(return_value="Focus summary")
        ) as gen,
    ):
        result = _run(oracle_focus())

    assert result["active_focus"] == "Growth"
    assert result["active_profile"] == "completeautomate"
    assert result["derived_focus_areas"] == ["Marketing", "SEO", "Conversion"]
    get_focus.assert_awaited_once_with(profile="completeautomate")
    get_profile.assert_awaited_once_with("completeautomate")
    prompt = gen.await_args.args[0]
    assert "Growth" in prompt
    assert (
        "Business intent for profile completeautomate: Consultancy marketing website"
        in prompt
    )
    assert (
        "Derived focus areas for profile completeautomate: Marketing, SEO, Conversion"
        in prompt
    )
    assert "Admin platform" not in prompt


def test_oracle_focus_profile_lookup_failures_use_admin_and_omit_derived_context(
    caplog,
):
    with (
        patch(
            "oracle.list_guidelines",
            new=AsyncMock(return_value=[{"id": "g1", "title": "t", "content": "c"}]),
        ),
        patch(
            "oracle.list_decisions",
            new=AsyncMock(return_value=[{"decision": "do X", "question": "q"}]),
        ),
        patch(
            "oracle._get_focus_state",
            new=AsyncMock(return_value={"focused": [], "defocused": []}),
        ),
        patch(
            "oracle.get_active_profile",
            new=AsyncMock(side_effect=RuntimeError("lookup failed")),
        ),
        patch(
            "scope_profiles.get_profile",
            new=AsyncMock(side_effect=RuntimeError("profile failed")),
        ),
        patch(
            "oracle.get_active_focus_area", new=AsyncMock(return_value=None)
        ) as get_focus,
        patch("oracle.get_backlog", new=AsyncMock(return_value=[])),
        patch(
            "oracle.rollup_story_features",
            new=AsyncMock(side_effect=RuntimeError("no rollup")),
        ),
        patch("oracle.generate_text", new=AsyncMock(return_value="Focus summary")),
    ):
        result = _run(oracle_focus())

    assert result["active_focus"] is None
    assert result["active_profile"] == "admin"
    assert result["derived_focus_areas"] == []
    get_focus.assert_awaited_once_with(profile="admin")
    assert "lookup failed" in caplog.text
    assert "profile failed" in caplog.text


def test_fingerprint_changes_when_story_completes():
    import oracle

    base = _run(
        oracle._fingerprint(
            [{"identifier": "COM-1", "state": "Todo", "title": "S"}],
            [("Product Owner", 3)],
            [("Product Owner", 2)],
            [],
        )
    )
    bumped = _run(
        oracle._fingerprint(
            [{"identifier": "COM-1", "state": "Todo", "title": "S"}],
            [("Product Owner", 4)],
            [("Product Owner", 2)],
            [],
        )
    )
    completed = _run(
        oracle._fingerprint(
            [{"identifier": "COM-1", "state": "Todo", "title": "S"}],
            [("Product Owner", 3)],
            [("Product Owner", 2)],
            ["COM-2"],
        )
    )
    assert base != bumped
    assert base != completed


def test_recently_completed_filters_by_window_and_state():
    import oracle

    now = datetime.now(timezone.utc).isoformat()
    old = (datetime.now(timezone.utc) - timedelta(days=3)).isoformat()
    backlog = [
        {"identifier": "COM-2", "state": "Done", "completed_at": now},
        {"identifier": "COM-1", "state": "Done", "completed_at": old},
        {"identifier": "COM-3", "state": "Todo", "completed_at": now},
    ]
    result = oracle._recently_completed(backlog)
    assert [story["identifier"] for story in result] == ["COM-2"]


def test_digest_po_updates_includes_progress_and_recently_completed():
    import oracle

    completed_at = datetime.now(timezone.utc).isoformat()
    backlog = [
        {
            "identifier": "COM-543",
            "title": "Done story",
            "state": "Done",
            "completed_at": completed_at,
        },
        {
            "identifier": "COM-544",
            "title": "Next story",
            "state": "Todo",
            "completed_at": None,
        },
    ]
    with (
        patch("oracle.get_backlog", new=AsyncMock(return_value=backlog)),
        patch(
            "oracle.rollup_story_features",
            new=AsyncMock(
                return_value={
                    "features": [{"feature": "Product Owner", "done": 1, "total": 2}]
                }
            ),
        ),
        patch("oracle._fingerprint", new=AsyncMock(return_value="new")),
        patch(
            "oracle._get_digest_state",
            new=AsyncMock(return_value={"fingerprint": "old"}),
        ),
        patch("oracle.generate_text", new=AsyncMock(return_value="summary")) as gen,
        patch("oracle._append_knowledge", new=AsyncMock()),
        patch("oracle._save_digest_state", new=AsyncMock()),
    ):
        result = _run(oracle.digest_po_updates())

    prompt = gen.await_args.args[0]
    assert result["updated"] is True
    assert "Product Owner" in prompt
    assert "COM-543" in prompt


def test_oracle_focus_derives_from_progress():
    import oracle

    with (
        patch("oracle.list_guidelines", new=AsyncMock(return_value=[])),
        patch("oracle.list_decisions", new=AsyncMock(return_value=[])),
        patch(
            "oracle._get_focus_state",
            new=AsyncMock(return_value={"focused": [], "defocused": []}),
        ),
        patch("oracle.get_active_focus_area", new=AsyncMock(return_value=None)),
        patch(
            "oracle.get_backlog",
            new=AsyncMock(
                return_value=[
                    {
                        "identifier": "COM-544",
                        "title": "Done story",
                        "state": "Done",
                        "completed_at": datetime.now(timezone.utc).isoformat(),
                    }
                ]
            ),
        ),
        patch(
            "oracle.rollup_story_features",
            new=AsyncMock(
                return_value={
                    "features": [{"feature": "Product Owner", "done": 1, "total": 2}]
                }
            ),
        ),
        patch("oracle.generate_text", new=AsyncMock(return_value="focus")) as gen,
    ):
        result = _run(oracle.oracle_focus())

    prompt = gen.await_args.args[0]
    assert result["focus"] == "focus"
    assert "COM-544" in prompt or "Feature progress" in prompt
    assert "COM-543" not in prompt


def test_parse_iso_invalid_and_naive():
    import oracle

    assert oracle._parse_iso(None) is None
    assert oracle._parse_iso("") is None
    assert oracle._parse_iso("not-a-date") is None
    naive = oracle._parse_iso("2026-12-13T00:00:00")
    assert naive is not None
    assert naive.tzinfo is not None


def test_progress_context_empty_recently_completed():
    import oracle

    ctx = oracle._progress_context(
        {"features": [{"feature": "Product Owner", "done": 1, "total": 2}]},
        [],
    )
    assert "(none)" in ctx
    assert "Product Owner" in ctx


def test_oracle_focus_no_guidelines_or_decisions_or_progress():
    import oracle

    with (
        patch("oracle.list_guidelines", new=AsyncMock(return_value=[])),
        patch("oracle.list_decisions", new=AsyncMock(return_value=[])),
        patch(
            "oracle._get_focus_state",
            new=AsyncMock(return_value={"focused": [], "defocused": []}),
        ),
        patch("oracle.get_active_focus_area", new=AsyncMock(return_value=None)),
        patch("oracle.get_backlog", new=AsyncMock(return_value=[])),
        patch(
            "oracle.rollup_story_features",
            new=AsyncMock(side_effect=RuntimeError("no rollup")),
        ),
    ):
        result = _run(oracle.oracle_focus())

    assert "No guidelines or decisions yet" in result["focus"]


def test_gap_report_includes_code_cost():
    with (
        patch(
            "oracle.get_backlog",
            new=AsyncMock(
                return_value=[
                    {
                        "identifier": "COM-1",
                        "title": "Story",
                        "priority": 2,
                        "state": "Todo",
                    },
                ]
            ),
        ),
        patch("oracle.list_guidelines", new=AsyncMock(return_value=[])),
        patch(
            "code_analysis.analysis_for_story",
            new=AsyncMock(
                return_value={
                    "affected_files": ["x.py"],
                    "risk": "high",
                    "effort": "L",
                }
            ),
        ),
        patch(
            "oracle.generate_text",
            new=AsyncMock(
                return_value='[{"title":"Gap","description":"d","severity":"high","priority":1}]'
            ),
        ) as generate,
    ):
        result = _run(gap_report())

    assert "code_cost" in generate.await_args.args[0]
    assert len(result["gaps"]) == 1


def test_get_knowledge_context_empty():
    import oracle

    with patch.object(
        oracle, "get_knowledge", new=AsyncMock(return_value={"content": ""})
    ):
        assert asyncio.run(oracle.get_knowledge_context()) == ""


def test_get_knowledge_context_whitespace():
    import oracle

    with patch.object(
        oracle, "get_knowledge", new=AsyncMock(return_value={"content": "   \n  "})
    ):
        assert asyncio.run(oracle.get_knowledge_context()) == ""


def test_get_knowledge_context_short():
    import oracle

    with patch.object(
        oracle,
        "get_knowledge",
        new=AsyncMock(return_value={"content": "short knowledge"}),
    ):
        assert asyncio.run(oracle.get_knowledge_context()) == "short knowledge"


def test_get_knowledge_context_truncates():
    import oracle

    content = "\n".join(f"line{i}" for i in range(500))
    with patch.object(
        oracle, "get_knowledge", new=AsyncMock(return_value={"content": content})
    ):
        result = asyncio.run(oracle.get_knowledge_context(max_chars=50))
        assert len(result) <= 50
        assert "line499" in result


def test_get_knowledge_context_fail_soft():
    import oracle

    with patch.object(
        oracle,
        "get_knowledge",
        new=AsyncMock(side_effect=Exception("boom")),
    ):
        assert asyncio.run(oracle.get_knowledge_context()) == ""


def test_oracle_focus_includes_knowledge_context():
    """The Oracle knowledge log now feeds the focus summary prompt."""
    import oracle

    with (
        patch(
            "oracle.list_guidelines",
            new=AsyncMock(return_value=[{"id": "g1", "title": "t", "content": "c"}]),
        ),
        patch(
            "oracle.list_decisions",
            new=AsyncMock(return_value=[{"decision": "do X", "question": "q"}]),
        ),
        patch(
            "oracle._get_focus_state",
            new=AsyncMock(return_value={"focused": [], "defocused": []}),
        ),
        patch("oracle.get_active_focus_area", new=AsyncMock(return_value=None)),
        patch("oracle.get_backlog", new=AsyncMock(return_value=[])),
        patch(
            "oracle.rollup_story_features",
            new=AsyncMock(side_effect=RuntimeError("no rollup")),
        ),
        patch(
            "oracle.get_knowledge",
            new=AsyncMock(return_value={"content": "UNIQUE_KNOWLEDGE_MARKER"}),
        ),
        patch(
            "oracle.generate_text", new=AsyncMock(return_value="Focus summary")
        ) as gen,
    ):
        _run(oracle.oracle_focus())

    assert "UNIQUE_KNOWLEDGE_MARKER" in gen.await_args.args[0]


def test_focus_chat_includes_knowledge_context():
    """The Oracle knowledge log now feeds the focus-chat classifier prompt."""
    import oracle

    with (
        patch("oracle.get_backlog", new=AsyncMock(return_value=[])),
        patch(
            "oracle._get_focus_state",
            new=AsyncMock(return_value={"focused": [], "defocused": []}),
        ),
        patch("oracle._save_focus_state", new=AsyncMock(return_value=None)),
        patch(
            "oracle.get_knowledge",
            new=AsyncMock(return_value={"content": "UNIQUE_KNOWLEDGE_MARKER"}),
        ),
        patch(
            "oracle.generate_text",
            new=AsyncMock(
                return_value='{"action": "clarify", "target": "", "clarifying_question": "?"}'
            ),
        ) as gen,
    ):
        _run(oracle.focus_chat("do something"))

    assert "UNIQUE_KNOWLEDGE_MARKER" in gen.await_args.args[0]


def test_get_knowledge_context_success_reads_clio_knowledge_item():
    import oracle

    assert oracle.KNOWLEDGE_APP == "oracle-knowledge"
    assert oracle.KNOWLEDGE_ID == "current"
    get_item = AsyncMock(
        return_value={
            "app": oracle.KNOWLEDGE_APP,
            "id": oracle.KNOWLEDGE_ID,
            "content": "  Latest Oracle digest line  \n",
            "updated_at": "2026-12-18T00:00:00+00:00",
        }
    )

    with patch.object(oracle, "get_item", new=get_item):
        context = asyncio.run(oracle.get_knowledge_context())

    assert context == "Latest Oracle digest line"
    get_item.assert_awaited_once_with(oracle.KNOWLEDGE_APP, oracle.KNOWLEDGE_ID)


def test_get_knowledge_context_failure_path_raises_upstream_and_fails_soft(caplog):
    import oracle

    error = UpstreamError("clio get item failed: HTTP 503")
    failing_reader = AsyncMock(side_effect=error)

    with patch.object(oracle, "get_item", new=failing_reader):
        with pytest.raises(UpstreamError) as excinfo:
            asyncio.run(failing_reader(oracle.KNOWLEDGE_APP, oracle.KNOWLEDGE_ID))
        with caplog.at_level(logging.ERROR, logger=oracle.__name__):
            context = asyncio.run(oracle.get_knowledge_context())

    assert excinfo.value is error
    assert context == ""
    assert failing_reader.await_count == 2
    assert any(
        record.levelno == logging.ERROR
        and record.name == oracle.__name__
        and "oracle: failed to load knowledge context" in record.getMessage()
        for record in caplog.records
    )
