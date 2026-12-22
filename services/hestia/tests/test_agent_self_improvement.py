import asyncio
import json
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import agent_lessons_digest as digest
import agent_metrics
import agent_outcomes
import agent_self_improvement as si
import pytest
from agent_lessons import AGENT_LESSONS_APP, MAX_LESSONS
from config import settings
from prometheus_client import generate_latest


def _outcome(agent_id, signal, day="2026-12-21", source="s", outcome_id=None):
    return {
        "id": outcome_id or f"{agent_id}-{signal}-{day}-{source}",
        "agent_id": agent_id,
        "source": source,
        "signal": signal,
        "story_id": None,
        "timestamp": f"{day}T10:00:00+00:00",
        "evidence": "evidence",
    }


def _lesson(lesson_id, status="active", agent_id="oracle"):
    return {
        "id": lesson_id,
        "agent_id": agent_id,
        "text": f"lesson {lesson_id}",
        "source_outcome_id": "o1",
        "evidence": "e",
        "created_at": "2026-12-01T00:00:00+00:00",
        "status": status,
        "retired_at": "2026-12-02T00:00:00+00:00" if status == "retired" else None,
        "scope": "role",
        "scope_id": agent_id,
        "history": [],
    }


@pytest.fixture
def docs(monkeypatch):
    store = {}

    async def get_item(app, key):
        return deepcopy(store.get((app, key)))

    async def put_item(app, key, **fields):
        store[(app, key)] = {"app": app, "id": key, **deepcopy(fields)}

    async def query_items(app, **kwargs):
        return [deepcopy(doc) for (doc_app, _), doc in store.items() if doc_app == app]

    monkeypatch.setattr(si, "get_item", get_item)
    monkeypatch.setattr(si, "put_item", put_item)
    monkeypatch.setattr(si, "query_items", query_items)
    return store


def test_outcome_counter_and_digest_metrics_emission(monkeypatch, docs):
    stored = {}

    async def get_item(app, key):
        return stored.get((app, key))

    async def put_item(app, key, **fields):
        stored[(app, key)] = {"app": app, "id": key, **fields}

    monkeypatch.setattr(agent_outcomes, "get_item_strict", get_item)
    monkeypatch.setattr(agent_outcomes, "put_item", put_item)
    before = agent_metrics.AGENT_OUTCOMES_TOTAL.labels(
        agent_id="metrics-agent", signal="accepted"
    )._value.get()
    asyncio.run(
        agent_outcomes.record_outcome(
            agent_id="metrics-agent",
            source="s1",
            signal="accepted",
            timestamp="2026-12-21T10:00:00+00:00",
            evidence="good",
        )
    )
    after = agent_metrics.AGENT_OUTCOMES_TOTAL.labels(
        agent_id="metrics-agent", signal="accepted"
    )._value.get()
    assert after == before + 1
    metrics_text = generate_latest().decode()
    assert "hestia_agent_outcomes_total" in metrics_text

    state = asyncio.run(
        si.record_digest_run(
            "metrics-agent",
            "success",
            changed=True,
            now=datetime(2026, 12, 22, 10, 0, tzinfo=timezone.utc),
        )
    )
    assert state["last_status"] == "success"
    assert state["last_success_at"] == "2026-12-22T10:00:00+00:00"
    assert (
        agent_metrics.AGENT_DIGEST_SUCCESS.labels(agent_id="metrics-agent")._value.get()
        == 1
    )
    assert (
        agent_metrics.AGENT_DIGEST_LAST_SUCCESS_TIMESTAMP.labels(
            agent_id="metrics-agent"
        )._value.get()
        > 0
    )
    failed = asyncio.run(
        si.record_digest_run("metrics-agent", "failed", error="model offline")
    )
    assert failed["last_status"] == "failed"
    assert failed["last_error"] == "model offline"
    assert failed["last_success_at"] == "2026-12-22T10:00:00+00:00"
    assert (
        agent_metrics.AGENT_DIGEST_SUCCESS.labels(agent_id="metrics-agent")._value.get()
        == 0
    )
    metrics_text = generate_latest().decode()
    assert "hestia_agent_digest_runs_total" in metrics_text
    assert "hestia_agent_digest_success" in metrics_text


def test_record_digest_run_validation_and_fail_soft(monkeypatch, caplog):
    with pytest.raises(ValueError, match="agent_id"):
        asyncio.run(si.record_digest_run(" ", "success"))
    with pytest.raises(ValueError, match="status"):
        asyncio.run(si.record_digest_run("oracle", "running"))
    monkeypatch.setattr(
        si, "get_item", AsyncMock(side_effect=RuntimeError("clio down"))
    )
    monkeypatch.setattr(si, "put_item", AsyncMock())
    result = asyncio.run(si.record_digest_run("fail-soft-agent", "success"))
    assert result["last_status"] == "success"
    assert "could not record digest run for fail-soft-agent" in caplog.text


def test_summary_acceptance_history_lessons_digest_and_gauges(docs, monkeypatch):
    now = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)
    outcomes = [
        _outcome("oracle", "accepted", "2026-12-20", "a"),
        _outcome("oracle", "correct", "2026-12-21", "b"),
        _outcome("oracle", "rejected", "2026-12-21", "c"),
        _outcome("oracle", "incorrect", "2026-12-21", "d"),
        _outcome("oracle", "qa_pass", "2026-12-21", "e"),
    ]
    monkeypatch.setattr(si, "list_outcomes", AsyncMock(return_value=outcomes))
    docs[(AGENT_LESSONS_APP, "oracle")] = {
        "agent_id": "oracle",
        "lessons": [_lesson("a"), _lesson("b"), _lesson("c", status="retired")],
    }
    docs[(si.DIGEST_STATE_APP, "oracle")] = {
        "agent_id": "oracle",
        "last_run_at": "2026-12-22T05:00:00+00:00",
        "last_status": "success",
        "last_success_at": "2026-12-22T05:00:00+00:00",
        "last_error": "",
    }
    docs[(si.DIGEST_STATE_APP, si.DIGEST_JOB_AGENT)] = {
        "agent_id": si.DIGEST_JOB_AGENT,
        "last_run_at": "2026-12-22T05:00:00+00:00",
        "last_status": "success",
        "last_success_at": "2026-12-22T05:00:00+00:00",
        "last_error": "",
    }

    summary = asyncio.run(si.build_agent_summary(now=now))

    assert summary["agent_count"] == 1
    agent = summary["agents"][0]
    assert agent["agent_id"] == "oracle"
    assert agent["accepted"] == 2
    assert agent["rejected"] == 2
    assert agent["feedback_total"] == 4
    assert agent["acceptance_rate"] == 0.5
    assert agent["total_outcomes"] == 5
    assert [point["date"] for point in agent["history"]] == [
        "2026-12-20",
        "2026-12-21",
    ]
    assert agent["history"][0]["acceptance_rate"] == 1.0
    assert agent["history"][1]["acceptance_rate"] == round(1 / 3, 4)
    assert agent["lesson_count"] == 2
    assert agent["retired_lesson_count"] == 1
    assert agent["total_lessons"] == 3
    assert agent["lesson_cap"] == MAX_LESSONS
    assert agent["lesson_set_over_cap"] is False
    assert agent["digest_success"] is True
    assert agent["digest_last_status"] == "success"
    assert agent["digest_stale"] is False
    assert summary["digest_job"]["stale"] is False
    assert summary["alerts"] == []
    assert summary["errors"] == []

    assert (
        agent_metrics.AGENT_ACCEPTANCE_RATE.labels(agent_id="oracle")._value.get()
        == 0.5
    )
    assert (
        agent_metrics.AGENT_LESSON_COUNT.labels(
            agent_id="oracle", status="active"
        )._value.get()
        == 2
    )
    assert (
        agent_metrics.AGENT_LESSON_COUNT.labels(
            agent_id="oracle", status="retired"
        )._value.get()
        == 1
    )
    assert (
        agent_metrics.AGENT_LESSON_SET_SIZE.labels(agent_id="oracle")._value.get() == 3
    )
    assert (
        agent_metrics.AGENT_LESSON_SET_CAP.labels(agent_id="oracle")._value.get()
        == MAX_LESSONS
    )
    metrics_text = generate_latest().decode()
    for name in (
        "hestia_agent_acceptance_rate",
        "hestia_agent_lesson_count",
        "hestia_agent_lesson_set_size",
        "hestia_agent_lesson_set_cap",
    ):
        assert name in metrics_text


def test_summary_fails_soft_and_empty(docs, monkeypatch):
    monkeypatch.setattr(
        si, "list_outcomes", AsyncMock(side_effect=RuntimeError("outcomes down"))
    )
    monkeypatch.setattr(si, "query_items", AsyncMock(side_effect=RuntimeError("down")))
    monkeypatch.setattr(si, "get_item", AsyncMock(side_effect=RuntimeError("down")))
    summary = asyncio.run(
        si.build_agent_summary(
            ["oracle"], now=datetime(2026, 12, 22, tzinfo=timezone.utc)
        )
    )
    assert summary["errors"] == ["outcomes unavailable"]
    assert summary["agent_count"] == 1
    agent = summary["agents"][0]
    assert agent["acceptance_rate"] is None
    assert agent["lesson_count"] == 0
    assert agent["digest_success"] is False
    assert agent["digest_last_status"] == "never"


def test_alerts_for_stale_failed_digest_and_over_cap(docs, monkeypatch):
    now = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)
    outcomes = [_outcome("oracle", "accepted", "2026-12-21", "a")]
    monkeypatch.setattr(si, "list_outcomes", AsyncMock(return_value=outcomes))
    docs[(AGENT_LESSONS_APP, "oracle")] = {
        "agent_id": "oracle",
        "lessons": [_lesson(f"l{i}") for i in range(MAX_LESSONS + 1)],
    }
    docs[(si.DIGEST_STATE_APP, "oracle")] = {
        "agent_id": "oracle",
        "last_run_at": "2026-12-20T05:00:00+00:00",
        "last_status": "failed",
        "last_success_at": "2026-12-20T05:00:00+00:00",
        "last_error": "model offline",
    }
    docs[(si.DIGEST_STATE_APP, si.DIGEST_JOB_AGENT)] = {
        "agent_id": si.DIGEST_JOB_AGENT,
        "last_run_at": "2026-12-20T05:00:00+00:00",
        "last_status": "failed",
        "last_success_at": "2026-12-20T05:00:00+00:00",
        "last_error": "digest crashed",
    }

    summary = asyncio.run(si.build_agent_summary(now=now))
    alerts = {alert["kind"]: alert for alert in summary["alerts"]}
    assert alerts["digest_stopped"]["agent_id"] == si.DIGEST_JOB_AGENT
    assert alerts["digest_failed"]["agent_id"] == si.DIGEST_JOB_AGENT
    assert alerts["agent_digest_failed"]["agent_id"] == "oracle"
    assert alerts["agent_digest_stopped"]["agent_id"] == "oracle"
    cap = alerts["lesson_set_over_cap"]
    assert cap["agent_id"] == "oracle"
    assert cap["value"] == MAX_LESSONS + 1
    assert cap["limit"] == MAX_LESSONS
    assert summary["agents"][0]["lesson_set_over_cap"] is True


def test_alerts_for_never_run_job(docs, monkeypatch):
    monkeypatch.setattr(si, "list_outcomes", AsyncMock(return_value=[]))
    summary = asyncio.run(
        si.build_agent_summary([], now=datetime(2026, 12, 22, tzinfo=timezone.utc))
    )
    assert [alert["kind"] for alert in summary["alerts"]] == ["digest_stopped"]
    assert summary["alerts"][0]["value"] is None


def test_alert_check_pushes_new_alerts_and_records_state(docs, monkeypatch):
    summary = {
        "alerts": [
            {
                "kind": "digest_stopped",
                "agent_id": si.DIGEST_JOB_AGENT,
                "severity": "warning",
                "message": "stale",
            },
            {
                "kind": "lesson_set_over_cap",
                "agent_id": "oracle",
                "severity": "critical",
                "message": "over cap",
                "value": 21,
                "limit": 20,
            },
        ]
    }
    monkeypatch.setattr(si, "build_agent_summary", AsyncMock(return_value=summary))
    notify = AsyncMock()
    monkeypatch.setattr(si, "send_notification", notify)
    now = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)

    result = asyncio.run(si.check_agent_self_improvement_and_notify(now=now))

    assert result["pushed"] == 2
    assert len(result["new"]) == 2
    assert notify.await_count == 2
    state = docs[(si.ALERT_STATE_APP, si.ALERT_STATE_ID)]
    assert state["active"] == [
        "digest_stopped:__digest_job__",
        "lesson_set_over_cap:oracle",
    ]

    # Same alerts remain active -> no new pushes.
    result = asyncio.run(si.check_agent_self_improvement_and_notify(now=now))
    assert result["pushed"] == 0
    assert result["new"] == []

    # Alerts cleared -> recovered list.
    monkeypatch.setattr(
        si, "build_agent_summary", AsyncMock(return_value={"alerts": []})
    )
    result = asyncio.run(si.check_agent_self_improvement_and_notify(now=now))
    assert result["pushed"] == 0
    assert result["recovered"] == [
        "digest_stopped:__digest_job__",
        "lesson_set_over_cap:oracle",
    ]
    assert docs[(si.ALERT_STATE_APP, si.ALERT_STATE_ID)]["active"] == []

    # Push failure is fail-soft.
    monkeypatch.setattr(si, "build_agent_summary", AsyncMock(return_value=summary))
    monkeypatch.setattr(
        si, "send_notification", AsyncMock(side_effect=RuntimeError("push down"))
    )
    result = asyncio.run(si.check_agent_self_improvement_and_notify(now=now))
    assert result["pushed"] == 0
    assert len(result["alerts"]) == 2

    # Outer failure is fail-soft.
    monkeypatch.setattr(
        si, "build_agent_summary", AsyncMock(side_effect=RuntimeError("boom"))
    )
    result = asyncio.run(si.check_agent_self_improvement_and_notify(now=now))
    assert result["error"] == "boom"


def test_digest_records_digest_run_and_job_state(monkeypatch):
    recorded = []
    job_recorded = []

    async def fake_record(agent_id, status, *, changed=False, error=None):
        recorded.append((agent_id, status, changed, error))

    async def fake_job(status, *, processed=0, changed=0, error=None):
        job_recorded.append((status, processed, changed, error))

    monkeypatch.setattr(si, "record_digest_run", fake_record)
    monkeypatch.setattr(si, "record_digest_job_run", fake_job)
    monkeypatch.setattr(
        digest,
        "_digest_lessons_for_agent",
        AsyncMock(return_value={"agent_id": "oracle", "changed": True, "error": None}),
    )
    result = asyncio.run(digest.digest_lessons_for_agent("oracle"))
    assert result["changed"] is True
    assert recorded == [("oracle", "success", True, None)]
    asyncio.run(digest.digest_lessons_for_agent("oracle", dry_run=True))
    assert len(recorded) == 1

    monkeypatch.setattr(
        digest,
        "_digest_lessons_for_agent",
        AsyncMock(
            return_value={"agent_id": "oracle", "changed": False, "error": "failed"}
        ),
    )
    asyncio.run(digest.digest_lessons_for_agent("oracle"))
    assert recorded[-1] == ("oracle", "failed", False, "failed")

    monkeypatch.setattr(
        digest,
        "list_outcomes",
        AsyncMock(return_value=[_outcome("oracle", "accepted", "2026-12-21", "a")]),
    )
    asyncio.run(digest.run_lessons_digests(["oracle"]))
    assert job_recorded and job_recorded[-1][0] == "success"


def test_self_improvement_routes(client, admin_headers, monkeypatch):
    summary = {"agent_count": 1, "agents": [], "alerts": []}
    with patch(
        "src.main.build_agent_summary", AsyncMock(return_value=summary)
    ) as build:
        response = client.get(
            "/api/v1/agent-self-improvement/summary",
            headers=admin_headers,
            params={"agents": "oracle, code-analyst"},
        )
    assert response.status_code == 200
    assert response.json() == summary
    build.assert_awaited_once_with(["oracle", "code-analyst"])

    with patch(
        "src.main.build_agent_summary", AsyncMock(side_effect=ValueError("bad"))
    ):
        assert (
            client.get(
                "/api/v1/agent-self-improvement/summary", headers=admin_headers
            ).status_code
            == 400
        )

    with patch(
        "src.main.check_agent_self_improvement_and_notify",
        AsyncMock(return_value={"pushed": 0, "alerts": []}),
    ) as check:
        response = client.post(
            "/api/v1/agent-self-improvement/alerts/check", headers=admin_headers
        )
    assert response.status_code == 200
    check.assert_awaited_once()

    monkeypatch.setattr(settings, "api_key", "internal-secret")
    with patch(
        "src.main.check_agent_self_improvement_and_notify",
        AsyncMock(return_value={"pushed": 0, "alerts": []}),
    ) as check:
        response = client.post(
            "/api/v1/internal/agent-self-improvement/alerts/check",
            headers={"X-API-Key": "internal-secret"},
        )
    assert response.status_code == 200
    check.assert_awaited_once()
    assert (
        client.post("/api/v1/internal/agent-self-improvement/alerts/check").status_code
        == 401
    )
