import asyncio
from unittest.mock import AsyncMock, call, patch

import agent_outcomes
import code_analysis
import httpx
import oracle
import po
import po_status
import pytest
import scope_change_request
import site_suggestions


def test_apollo_accept_dismiss_and_reaccept(monkeypatch):
    suggestion = {"title": "Reduce triage steps", "status": "dismissed"}
    docs = {}

    async def save_suggestion(app, key, **fields):
        suggestion.update(fields)

    async def save_outcomes(app, key, **fields):
        docs[app, key] = {"app": app, "id": key, **fields}

    save = AsyncMock(side_effect=save_suggestion)
    outcome_save = AsyncMock(side_effect=save_outcomes)
    create = AsyncMock(
        return_value={"identifier": "COM-42", "url": "https://linear/42"}
    )
    capture = AsyncMock(wraps=agent_outcomes.record_feedback_outcome)
    monkeypatch.setattr(code_analysis, "get_item", AsyncMock(return_value=suggestion))
    monkeypatch.setattr(code_analysis, "put_item", save)
    monkeypatch.setattr(code_analysis, "record_outcome", capture)
    monkeypatch.setattr(po, "create_story", create)
    monkeypatch.setattr(
        agent_outcomes,
        "get_item_strict",
        AsyncMock(side_effect=lambda app, key: docs.get((app, key))),
    )
    monkeypatch.setattr(agent_outcomes, "put_item", outcome_save)
    monkeypatch.setattr(
        agent_outcomes,
        "query_items",
        AsyncMock(
            side_effect=lambda app, *, strict: [
                doc for (a, _), doc in docs.items() if a == app
            ]
        ),
    )

    async def exercise():
        expected = {
            "identifier": "COM-42",
            "url": "https://linear/42",
            "suggestion_id": "s1",
        }
        assert await code_analysis.accept_suggestion("s1") == expected
        assert await code_analysis.accept_suggestion("s1") == expected
        for _ in range(2):
            assert (await code_analysis.dismiss_suggestion("s1"))[
                "status"
            ] == "dismissed"
        assert await code_analysis.accept_suggestion("s1") == expected
        assert suggestion["status"] == "accepted"
        assert [
            row.signal
            for row in await agent_outcomes.list_outcomes(agent_id="code-analyst")
        ] == ["rejected", "accepted"]

    asyncio.run(exercise())
    create.assert_awaited_once()
    assert save.await_count == 3
    assert outcome_save.await_count == 2
    accepted = call("code-analyst", "s1", "accepted", suggestion["title"])
    rejected = call("code-analyst", "s1", "rejected", suggestion["title"])
    assert capture.await_args_list == [accepted, accepted, rejected, rejected, accepted]


def test_apollo_dismiss_survives_outcome_store_failure(monkeypatch, caplog):
    monkeypatch.setattr(
        code_analysis, "get_item", AsyncMock(return_value={"status": "pending"})
    )
    save = AsyncMock()
    monkeypatch.setattr(code_analysis, "put_item", save)
    monkeypatch.setattr(agent_outcomes, "get_item_strict", AsyncMock(return_value=None))
    monkeypatch.setattr(
        agent_outcomes, "put_item", AsyncMock(side_effect=RuntimeError("Clio offline"))
    )

    assert asyncio.run(code_analysis.dismiss_suggestion("s1")) == {
        "suggestion_id": "s1",
        "status": "dismissed",
    }
    save.assert_awaited_once_with(
        code_analysis.SUGGESTIONS_APP, "s1", status="dismissed"
    )
    assert (
        "could not record agent outcome code-analyst/s1/rejected: Clio offline"
        in caplog.text
    )


@pytest.mark.parametrize(
    ("evidence", "expected"), [(" x" + "x" * 300, "x" * 300), ("  ", "admin verdict")]
)
def test_feedback_adapter_normalizes_evidence_and_deduplicates(
    monkeypatch, evidence, expected
):
    get = AsyncMock(return_value=None)
    put = AsyncMock()
    monkeypatch.setattr(agent_outcomes, "get_item_strict", get)
    monkeypatch.setattr(agent_outcomes, "put_item", put)

    async def exercise():
        first = await agent_outcomes.record_feedback_outcome(
            " oracle ", " d1 ", "correct", evidence
        )
        assert first["agent_id"] == "oracle"
        assert first["source"] == "d1"
        assert first["evidence"] == expected
        assert first["details"] == {"origin": "admin-feedback"}
        assert first["deduplicated"] is False
        get.return_value = first
        repeat = await agent_outcomes.record_feedback_outcome(
            "oracle", "d1", "correct", "new note"
        )
        assert repeat == {**first, "deduplicated": True}

    asyncio.run(exercise())
    put.assert_awaited_once()


def test_feedback_adapter_rejects_unknown_signal(monkeypatch):
    get = AsyncMock()
    monkeypatch.setattr(agent_outcomes, "get_item_strict", get)
    with pytest.raises(ValueError, match="invalid outcome signal"):
        asyncio.run(agent_outcomes.record_feedback_outcome("oracle", "d1", "unknown"))
    get.assert_not_awaited()


@pytest.mark.parametrize("failure", ["read", "timeout"])
def test_feedback_adapter_survives_read_failure(monkeypatch, caplog, failure):
    async def read(*args):
        if failure == "read":
            raise RuntimeError("Clio offline")
        await asyncio.Future()

    put = AsyncMock()
    monkeypatch.setattr(agent_outcomes, "get_item_strict", AsyncMock(side_effect=read))
    monkeypatch.setattr(agent_outcomes, "put_item", put)
    monkeypatch.setattr(agent_outcomes, "FEEDBACK_CAPTURE_TIMEOUT", 0.01)
    assert (
        asyncio.run(agent_outcomes.record_feedback_outcome("oracle", "d1", "correct"))
        is None
    )
    put.assert_not_awaited()
    error = "Clio offline" if failure == "read" else "TimeoutError"
    assert f"could not record agent outcome oracle/d1/correct: {error}" in caplog.text


@pytest.mark.parametrize("agent", [{"agent": "content-strategist"}, {}])
def test_site_verdicts_capture_agent_even_on_repeat(monkeypatch, agent):
    item = {
        "id": "s1",
        "site": "home.completeautomate.com",
        "title": "Update homepage",
        "page_url": "https://home.completeautomate.com",
        **agent,
    }

    async def save(updated):
        item.update(updated)
        return updated

    create = AsyncMock(return_value={"identifier": "COM-42"})
    capture = AsyncMock()
    monkeypatch.setattr(site_suggestions, "_find", AsyncMock(return_value=item))
    monkeypatch.setattr(site_suggestions, "_save", AsyncMock(side_effect=save))
    monkeypatch.setattr(site_suggestions.issue_client, "create_issue", create)
    monkeypatch.setattr(site_suggestions, "record_outcome", capture)

    async def exercise():
        for _ in range(2):
            assert await site_suggestions.create_story_from_suggestion("s1") == {
                "identifier": "COM-42"
            }
        for _ in range(2):
            assert (await site_suggestions.dismiss_suggestion("s1"))[
                "status"
            ] == "dismissed"

    asyncio.run(exercise())
    create.assert_awaited_once()
    agent_id = agent.get("agent", "seo")
    accepted = call(agent_id, "s1", "accepted", item["title"])
    rejected = call(agent_id, "s1", "rejected", item["title"])
    assert capture.await_args_list == [accepted, accepted, rejected, rejected]


def test_site_dismiss_survives_unexpected_capture_exception(monkeypatch, caplog):
    monkeypatch.setattr(
        site_suggestions, "_find", AsyncMock(return_value={"id": "s1", "agent": "seo"})
    )
    monkeypatch.setattr(
        site_suggestions, "_save", AsyncMock(side_effect=lambda row: row)
    )
    monkeypatch.setattr(
        site_suggestions,
        "record_outcome",
        AsyncMock(side_effect=RuntimeError("offline")),
    )
    assert (
        asyncio.run(site_suggestions.dismiss_suggestion("s1"))["status"] == "dismissed"
    )
    assert "could not record agent outcome" in caplog.text


def test_ux_suggestion_verdicts(monkeypatch):
    items = {
        "accept": {"id": "accept", "title": "Speed up the panel"},
        "dismiss": {"id": "dismiss", "title": "Change typography"},
    }

    async def save(app, key, **fields):
        items[key].update(fields)

    persist = AsyncMock(side_effect=save)
    capture = AsyncMock()
    monkeypatch.setattr(
        po_status, "get_item", AsyncMock(side_effect=lambda app, key: items.get(key))
    )
    monkeypatch.setattr(po_status, "put_item", persist)
    monkeypatch.setattr(po_status, "record_outcome", capture)
    monkeypatch.setattr(
        po, "create_story", AsyncMock(return_value={"identifier": "COM-42"})
    )

    async def exercise():
        assert (await po_status.create_story_from_ux_suggestion("accept"))[
            "identifier"
        ] == "COM-42"
        assert items["accept"]["status"] == "accepted"
        dismissed = await po_status.dismiss_ux_suggestion("dismiss", reason="Too broad")
        assert dismissed["status"] == items["dismiss"]["status"] == "dismissed"
        assert items["dismiss"]["reason"] == "Too broad"
        assert items["dismiss"]["updated_at"]
        assert (
            await po_status.dismiss_ux_suggestion("dismiss", reason="Another reason")
            == dismissed
        )
        with pytest.raises(po_status.SuggestionStateError, match="already accepted"):
            await po_status.dismiss_ux_suggestion("accept", reason="Too broad")
        with pytest.raises(po_status.SuggestionNotFoundError):
            await po_status.dismiss_ux_suggestion("missing", reason="Too broad")

    asyncio.run(exercise())
    assert persist.await_count == 2
    rejected = call(
        "ux-designer", "dismiss", "rejected", "Change typography", profile="admin"
    )
    assert capture.await_args_list == [
        call(
            "ux-designer", "accept", "accepted", "Speed up the panel", profile="admin"
        ),
        rejected,
        rejected,
    ]


@pytest.mark.parametrize(
    ("correct", "note", "signal", "evidence"),
    [
        (
            True,
            "Right call",
            "accepted",
            "Q: Why? | Feedback: Right call | Verdict: correct",
        ),
        (False, "", "rejected", "Q: Why? | Verdict: incorrect"),
    ],
)
def test_oracle_feedback_captures_verdict(monkeypatch, correct, note, signal, evidence):
    capture = AsyncMock()
    monkeypatch.setattr(oracle, "record_outcome", capture)
    with patch("oracle.httpx.AsyncClient") as client:
        http = client.return_value.__aenter__.return_value
        http.get = AsyncMock(
            return_value=httpx.Response(
                200, json={"item": {"id": "d1", "question": "Why?"}}
            )
        )
        http.post = AsyncMock(return_value=httpx.Response(200, json={}))
        assert (
            asyncio.run(oracle.flag_decision("d1", correct, note))["correct"] is correct
        )
    capture.assert_awaited_once_with(
        "oracle",
        "d1",
        signal,
        evidence,
        evidence_url="https://admin.completeautomate.com/oracle/decisions/d1",
        details={
            "decision_id": "d1",
            "question": "Why?",
            "answer": "",
            "feedback": note,
            "verdict": "correct" if correct else "incorrect",
        },
    )



def test_oracle_feedback_signals_feed_success_rate(monkeypatch):
    import agent_performance

    captured = []

    async def capture(agent_id, source, signal, evidence, **_kwargs):
        captured.append(
            {"agent_id": agent_id, "source": source, "signal": signal, "evidence": evidence}
        )

    monkeypatch.setattr(oracle, "record_outcome", capture)
    with patch("oracle.httpx.AsyncClient") as client:
        http = client.return_value.__aenter__.return_value
        http.get = AsyncMock(
            return_value=httpx.Response(
                200, json={"item": {"id": "d1", "question": "Why?"}}
            )
        )
        http.post = AsyncMock(return_value=httpx.Response(200, json={}))
        asyncio.run(oracle.flag_decision("d1", True, "Right call"))
        asyncio.run(oracle.flag_decision("d1", False, "Wrong call"))

    assert [item["signal"] for item in captured] == ["accepted", "rejected"]
    metrics = agent_performance.compute_agent_metrics("oracle", captured)
    assert metrics["success_total"] == 2
    assert metrics["success_rate"] == 0.5
    assert metrics["accepted"] == 1
    assert metrics["rejected"] == 1


def test_oracle_feedback_includes_answer_and_skips_insufficient_evidence(monkeypatch, caplog):
    capture = AsyncMock()
    monkeypatch.setattr(oracle, "record_outcome", capture)
    with patch("oracle.httpx.AsyncClient") as client:
        http = client.return_value.__aenter__.return_value
        http.get = AsyncMock(
            side_effect=[
                httpx.Response(
                    200,
                    json={
                        "item": {
                            "id": "d2",
                            "question": "Which option?",
                            "decision": "Ship option A",
                        }
                    },
                ),
                httpx.Response(200, json={"item": {"id": "d3", "correct": None}}),
            ]
        )
        http.post = AsyncMock(
            side_effect=[
                httpx.Response(200, json={}),
                httpx.Response(
                    200, json={"item": {"id": "d3", "correct": True}}
                ),
            ]
        )
        asyncio.run(oracle.flag_decision("d2", True, "Clear rationale"))
        with caplog.at_level("WARNING"):
            result = asyncio.run(oracle.flag_decision("d3", True, ""))

    assert result["correct"] is True
    capture.assert_awaited_once()
    args, kwargs = capture.await_args
    assert args[:4] == (
        "oracle",
        "d2",
        "accepted",
        "Q: Which option? | A: Ship option A | Feedback: Clear rationale | Verdict: correct",
    )
    assert kwargs["evidence_url"] == "https://admin.completeautomate.com/oracle/decisions/d2"
    assert kwargs["details"]["answer"] == "Ship option A"
    assert "d3 has insufficient evidence" in caplog.text


def test_feedback_adapter_forwards_evidence_url_and_details(monkeypatch):
    record = AsyncMock(return_value={"id": "o1"})
    monkeypatch.setattr(agent_outcomes, "record_outcome", record)

    result = asyncio.run(
        agent_outcomes.record_feedback_outcome(
            " oracle ",
            " d1 ",
            "accepted",
            "Q: Why? | Verdict: correct",
            evidence_url="https://admin.completeautomate.com/oracle/decisions/d1",
            details={"decision_id": "d1", "verdict": "correct"},
            profile="admin",
        )
    )

    assert result == {"id": "o1"}
    record.assert_awaited_once()
    _args, kwargs = record.await_args
    assert kwargs["evidence_url"] == "https://admin.completeautomate.com/oracle/decisions/d1"
    assert kwargs["details"] == {
        "origin": "admin-feedback",
        "decision_id": "d1",
        "verdict": "correct",
        "profile": "admin",
    }
    assert kwargs["profile"] == "admin"

def test_oracle_feedback_does_not_capture_missing_decision(monkeypatch):
    capture = AsyncMock()
    monkeypatch.setattr(oracle, "record_outcome", capture)
    with patch("oracle.httpx.AsyncClient") as client:
        http = client.return_value.__aenter__.return_value
        http.get = AsyncMock(return_value=httpx.Response(404))
        http.post = AsyncMock()
        assert asyncio.run(oracle.flag_decision("missing", False)) is None
        http.post.assert_not_awaited()
    capture.assert_not_awaited()


@pytest.mark.parametrize(
    ("action", "status", "signal"),
    [
        (scope_change_request.approve_change_request, "approved", "accepted"),
        (scope_change_request.reject_change_request, "rejected", "rejected"),
    ],
)
def test_scope_review_captures_verdict(monkeypatch, action, status, signal):
    request = {
        "id": "r1",
        "status": "pending",
        "proposed_scope_text": "New scope",
        "proposed_in_scope": [],
        "proposed_out_of_scope": [],
        "base_version": 1,
    }
    capture = AsyncMock()
    monkeypatch.setattr(
        scope_change_request, "get_item", AsyncMock(return_value=request)
    )
    monkeypatch.setattr(scope_change_request, "put_item", AsyncMock())
    monkeypatch.setattr(
        scope_change_request, "set_scope", AsyncMock(return_value={"version": 2})
    )
    monkeypatch.setattr(scope_change_request, "record_outcome", capture)
    assert asyncio.run(action("r1", "reviewer", "Reason"))["status"] == status
    capture.assert_awaited_once_with("oracle", "r1", signal, "reviewer: Reason")

    request["status"] = status
    with pytest.raises(ValueError, match="not pending"):
        asyncio.run(action("r1", "reviewer", "Reason"))
    capture.assert_awaited_once()
