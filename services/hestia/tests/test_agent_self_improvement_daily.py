"""Tests for the daily self-improvement digest (COM-43)."""

import asyncio
from unittest.mock import AsyncMock, patch

import agent_self_improvement_daily as daily
import pytest
from agent_objectives import ROLE_CATALOG
from athena_client import UpstreamError
from config import settings


def _outcome(outcome_id, agent_id="oracle", signal="accepted", details=None, verdict=None):
    payload = details if isinstance(details, dict) else {}
    if verdict is not None:
        payload = {**payload, "verdict": verdict}
    return {
        "id": outcome_id,
        "agent_id": agent_id,
        "signal": signal,
        "details": payload,
        "timestamp": "2026-12-22T10:00:00+00:00",
    }


def test_outcome_metrics_success_rate_and_quality():
    outcomes = [
        _outcome("o1", signal="accepted"),
        _outcome("o2", signal="rejected"),
        _outcome("o3", signal="suggestion_verified"),
    ]

    metrics = daily.outcome_metrics(outcomes)

    assert metrics["total_outcomes"] == 3
    assert metrics["positive"] == 2
    assert metrics["negative"] == 1
    assert metrics["feedback_total"] == 3
    assert metrics["success_rate"] == pytest.approx(0.6667, rel=1e-3)
    assert metrics["verified_outcomes"] == 1
    assert metrics["outcome_quality"] == pytest.approx(0.5556, rel=1e-3)


def test_outcome_metrics_empty():
    assert daily.outcome_metrics([]) == {
        "total_outcomes": 0,
        "positive": 0,
        "negative": 0,
        "feedback_total": 0,
        "success_rate": None,
        "verified_outcomes": 0,
        "outcome_quality": None,
    }


def test_enabled_agents_explicit_env_and_default(monkeypatch):
    assert daily.enabled_agents([" oracle ", "seo", "oracle", ""]) == ["oracle", "seo"]
    with pytest.raises(ValueError, match="agents must be a list"):
        daily.enabled_agents("oracle")

    monkeypatch.setattr(daily.settings, "agent_self_improvement_agents", " oracle, seo ")
    assert daily.enabled_agents() == ["oracle", "seo"]

    monkeypatch.setattr(daily.settings, "agent_self_improvement_agents", "")
    assert daily.enabled_agents() == sorted(ROLE_CATALOG)


def test_review_objectives_ok_and_fail_soft(monkeypatch):
    monkeypatch.setattr(
        daily,
        "get_effective_objectives",
        AsyncMock(
            return_value={
                "objectives": [{"text": "Own the backlog"}, {"text": "Prioritize work"}],
                "source": "role_default",
                "stored": False,
                "derived": True,
            }
        ),
    )
    review = asyncio.run(daily.review_objectives("product-owner"))
    assert review["status"] == "ok"
    assert review["count"] == 2
    assert review["objectives"] == ["Own the backlog", "Prioritize work"]
    assert review["derived"] is True
    assert review["error"] is None

    monkeypatch.setattr(
        daily, "get_effective_objectives", AsyncMock(side_effect=RuntimeError("clio down"))
    )
    failed = asyncio.run(daily.review_objectives("oracle"))
    assert failed["status"] == "unavailable"
    assert failed["count"] == 0
    assert "clio down" in failed["error"]


def test_suggest_improvements_branches():
    low = daily.suggest_improvements(
        "oracle",
        {"total_outcomes": 2, "feedback_total": 2, "success_rate": 0.2, "outcome_quality": 0.3},
        {"status": "ok", "count": 1},
        {"changed": False},
    )
    assert [item["area"] for item in low] == ["prompt", "skills"]

    healthy = daily.suggest_improvements(
        "oracle",
        {"total_outcomes": 4, "feedback_total": 4, "success_rate": 0.9, "outcome_quality": 0.8},
        {"status": "ok", "count": 2},
        {"changed": True},
    )
    assert [item["area"] for item in healthy] == ["prompt", "knowledge"]

    empty = daily.suggest_improvements(
        "seo",
        {"total_outcomes": 0, "feedback_total": 0, "success_rate": None, "outcome_quality": None},
        {"status": "unavailable", "count": 0},
        {"changed": False},
    )
    assert [item["area"] for item in empty] == ["data", "objectives"]

    unlabeled = daily.suggest_improvements(
        "oracle",
        {"total_outcomes": 1, "feedback_total": 0, "success_rate": None, "outcome_quality": 0.9},
        {"status": "ok", "count": 1},
        {"changed": False, "error": "boom"},
    )
    assert unlabeled == [
        {
            "area": "data",
            "suggestion": (
                "Capture explicit accepted/rejected feedback on outcomes so success "
                "rate can be tracked."
            ),
        }
    ]


def test_run_daily_self_improvement_stores_reviews(monkeypatch):
    monkeypatch.setattr(
        daily,
        "run_lessons_digests",
        AsyncMock(
            return_value={
                "processed": 2,
                "changed": 1,
                "dry_run": False,
                "error": None,
                "agents": [
                    {
                        "agent_id": "oracle",
                        "changed": True,
                        "added": [{"text": "lesson"}],
                        "version": 2,
                        "error": None,
                    },
                    {"agent_id": "seo", "changed": False, "error": None},
                ],
            }
        ),
    )

    async def fake_outcomes(agent_id=None, limit=50):
        if agent_id == "seo":
            raise UpstreamError("outcomes down")
        return [_outcome("o1", agent_id="oracle", signal="accepted")]

    monkeypatch.setattr(daily, "list_outcomes", AsyncMock(side_effect=fake_outcomes))
    monkeypatch.setattr(
        daily,
        "review_objectives",
        AsyncMock(
            side_effect=[
                {"status": "ok", "count": 1, "objectives": ["Apply guidelines"], "source": "role_default", "stored": False, "derived": True, "error": None},
                {"status": "ok", "count": 1, "objectives": ["Audit pages"], "source": "role_default", "stored": False, "derived": True, "error": None},
            ]
        ),
    )
    put_item = AsyncMock()
    monkeypatch.setattr(daily, "put_item", put_item)

    result = asyncio.run(daily.run_daily_self_improvement(["oracle", "seo"]))

    assert result["processed"] == 2
    assert result["changed"] == 1
    assert result["dry_run"] is False
    assert result["error"] is None
    assert [item["agent_id"] for item in result["agents"]] == ["oracle", "seo"]
    oracle_review = result["agents"][0]
    assert oracle_review["review_stored"] is True
    assert oracle_review["digest"]["changed"] is True
    assert oracle_review["digest"]["added_count"] == 1
    assert oracle_review["performance_metrics"]["success_rate"] == 1.0
    assert any(item["area"] == "knowledge" for item in oracle_review["suggestions"])
    seo_review = result["agents"][1]
    assert seo_review["performance_metrics"]["total_outcomes"] == 0
    assert any(item["area"] == "data" for item in seo_review["suggestions"])
    assert put_item.await_count == 2
    assert put_item.await_args_list[0].args[0] == daily.REVIEWS_APP
    assert put_item.await_args_list[0].args[1] == "oracle"


def test_run_daily_self_improvement_dry_run_and_env_agents(monkeypatch):
    monkeypatch.setattr(daily.settings, "agent_self_improvement_agents", " oracle , seo ")
    run_digest = AsyncMock(
        return_value={
            "processed": 2,
            "changed": 0,
            "dry_run": True,
            "error": None,
            "agents": [
                {"agent_id": "oracle", "changed": False, "error": None},
                {"agent_id": "seo", "changed": False, "error": None},
            ],
        }
    )
    monkeypatch.setattr(daily, "run_lessons_digests", run_digest)
    monkeypatch.setattr(
        daily, "list_outcomes", AsyncMock(return_value=[_outcome("o1", signal="accepted")])
    )
    monkeypatch.setattr(
        daily,
        "review_objectives",
        AsyncMock(
            return_value={
                "status": "ok",
                "count": 1,
                "objectives": ["Goal"],
                "source": "role_default",
                "stored": False,
                "derived": True,
                "error": None,
            }
        ),
    )
    put_item = AsyncMock()
    monkeypatch.setattr(daily, "put_item", put_item)

    result = asyncio.run(daily.run_daily_self_improvement(dry_run=True))

    assert result["processed"] == 2
    assert all(item["review_stored"] is False for item in result["agents"])
    put_item.assert_not_awaited()
    run_digest.assert_awaited_once_with(
        ["oracle", "seo"], max_lessons=daily.DEFAULT_DIGEST_LESSONS, dry_run=True
    )


def test_run_daily_self_improvement_save_failure_is_fail_soft(monkeypatch):
    monkeypatch.setattr(
        daily,
        "run_lessons_digests",
        AsyncMock(
            return_value={
                "processed": 1,
                "changed": 0,
                "dry_run": False,
                "error": None,
                "agents": [{"agent_id": "oracle", "changed": False, "error": None}],
            }
        ),
    )
    monkeypatch.setattr(daily, "list_outcomes", AsyncMock(return_value=[]))
    monkeypatch.setattr(
        daily,
        "review_objectives",
        AsyncMock(
            return_value={
                "status": "ok",
                "count": 1,
                "objectives": ["Goal"],
                "source": "role_default",
                "stored": False,
                "derived": True,
                "error": None,
            }
        ),
    )
    monkeypatch.setattr(daily, "put_item", AsyncMock(side_effect=RuntimeError("clio down")))

    result = asyncio.run(daily.run_daily_self_improvement(["oracle"]))

    assert result["processed"] == 1
    assert result["agents"][0]["review_stored"] is False


def test_daily_self_improvement_endpoint(client, monkeypatch):
    monkeypatch.setattr(settings, "api_key", "internal-secret")
    with patch(
        "src.main.run_daily_self_improvement",
        AsyncMock(return_value={"processed": 1, "agents": []}),
    ) as run:
        response = client.post(
            "/api/v1/internal/agent-self-improvement/daily",
            headers={"X-API-Key": "internal-secret"},
            json={"agents": ["oracle"], "max_lessons": 2, "dry_run": True},
        )
    assert response.status_code == 200
    run.assert_awaited_once_with(["oracle"], max_lessons=2, dry_run=True)

    with patch(
        "src.main.run_daily_self_improvement",
        AsyncMock(side_effect=ValueError("agents must be a list")),
    ):
        bad = client.post(
            "/api/v1/internal/agent-self-improvement/daily",
            headers={"X-API-Key": "internal-secret"},
            json={"agents": ["oracle"]},
        )
    assert bad.status_code == 400

    with patch(
        "src.main.run_daily_self_improvement",
        AsyncMock(side_effect=UpstreamError("clio down")),
    ):
        failed = client.post(
            "/api/v1/internal/agent-self-improvement/daily",
            headers={"X-API-Key": "internal-secret"},
            json={},
        )
    assert failed.status_code == 502

    assert client.post("/api/v1/internal/agent-self-improvement/daily", json={}).status_code == 401
