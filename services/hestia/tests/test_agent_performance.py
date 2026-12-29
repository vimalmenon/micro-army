"""Tests for Hestia agent performance metrics (COM-44)."""

import asyncio
from unittest.mock import AsyncMock

import pytest

import agent_objectives
import agent_performance as perf
from athena_client import UpstreamError

BASE = "/api/v1/agent-performance"


def _outcome(signal, agent_id="code-analyst", ts="2026-12-25T10:00:00+00:00"):
    return {
        "agent_id": agent_id,
        "signal": signal,
        "timestamp": ts,
        "source": "COM-1",
        "evidence": "evidence",
    }


class TestRoleMetrics:
    def test_role_metric_is_role_specific(self):
        seo = perf.role_metric_for("seo")
        code = perf.role_metric_for("code-analyst")
        ux = perf.role_metric_for("ux-designer")
        assert seo["key"] == "search_visibility_improvements"
        assert code["key"] == "code_quality_improvements"
        assert ux["key"] == "ux_improvements"
        # aliases resolve to canonical agents
        assert perf.role_metric_for("seo-agent")["key"] == seo["key"]
        assert perf.role_metric_for("apollo")["key"] == code["key"]

    def test_every_agent_has_a_metric(self):
        for agent_id in agent_objectives.ROLE_CATALOG:
            metric = perf.ROLE_PERFORMANCE_METRICS[agent_id]
            assert metric["key"]
            assert metric["label"]

    def test_unknown_and_empty_agent_raise(self):
        with pytest.raises(ValueError):
            perf.role_metric_for("does-not-exist")
        with pytest.raises(ValueError):
            perf.role_metric_for("   ")


class TestComputeMetrics:
    def test_success_rate_and_quality_score(self):
        outcomes = [
            _outcome("accepted"),
            _outcome("accepted"),
            _outcome("accepted"),
            _outcome("rejected"),
            _outcome("correct"),
            _outcome("correct"),
            _outcome("incorrect"),
            _outcome("some-other-signal"),
        ]
        result = perf.compute_agent_metrics("code-analyst", outcomes)
        assert result["agent_id"] == "code-analyst"
        assert result["accepted"] == 3
        assert result["rejected"] == 1
        assert result["correct"] == 2
        assert result["incorrect"] == 1
        assert result["success_total"] == 4
        assert result["success_rate"] == 0.75
        assert result["acceptance_rate"] == 0.75
        assert result["feedback_total"] == 7
        assert result["outcome_quality_score"] == round(5 / 7, 4)
        assert result["outcome_quality_score_percent"] == round(5 / 7 * 100, 2)
        assert result["outcome_quality"] == result["outcome_quality_score"]
        assert result["total_outcomes"] == 8
        assert result["metrics"]["success_rate"] == 0.75

    def test_no_feedback_has_none_rates(self):
        result = perf.compute_agent_metrics("quality-assurance", [])
        assert result["success_rate"] is None
        assert result["outcome_quality_score"] is None
        assert result["feedback_total"] == 0
        assert result["accepted"] == 0

    def test_lessons_applied_variants(self):
        by_times = perf.compute_agent_metrics(
            "seo",
            [],
            lessons=[
                {"status": "active", "times_applied": 2},
                {"status": "active", "applied_count": 3},
                {"status": "retired"},
            ],
        )
        assert by_times["lessons_applied"] == 5
        assert by_times["lessons_active"] == 2
        assert by_times["lessons_total"] == 3

        by_flag = perf.compute_agent_metrics(
            "seo", [], lessons=[{"applied": True}, {"applied": False}, "bad"]
        )
        assert by_flag["lessons_applied"] == 1

        by_active = perf.compute_agent_metrics(
            "seo",
            [],
            lessons=[{"status": "active"}, {"status": "retired"}],
        )
        assert by_active["lessons_applied"] == 1

    def test_objectives_met_variants(self):
        objectives = [
            {"text": "A", "met": True},
            {"text": "B", "status": "achieved"},
            {"text": "C", "status": "in_progress"},
            {"text": "D"},
        ]
        result = perf.compute_agent_metrics("seo", [], objectives=objectives)
        assert result["objectives_met"] == 2
        assert result["objectives_total"] == 4

        with_events = perf.compute_agent_metrics(
            "seo",
            [],
            objectives=[{"text": "A"}],
            performance_events=[
                {"metric_key": "objective_met", "value": 2},
                {"metric_key": "objective_achieved", "value": "bad"},
            ],
        )
        assert with_events["objectives_met"] == 3

    def test_role_specific_event_summing(self):
        events = [
            {"agent_id": "seo", "metric_key": "search_visibility_improvements", "value": 3},
            {"agent_id": "seo", "metric_key": "search_visibility_improvements", "value": 2},
            {"agent_id": "seo", "metric_key": "objective_met", "value": 1},
            {"agent_id": "seo", "metric_key": "other", "value": 9},
            {"agent_id": "seo", "metric_key": "search_visibility_improvements", "value": "bad"},
        ]
        result = perf.compute_agent_metrics(
            "seo", [], performance_events=events, profile="admin"
        )
        assert result["role_metric_key"] == "search_visibility_improvements"
        assert result["role_metric_value"] == 5
        assert result["role_metric"]["value"] == 5
        assert result["role_metric"]["label"] == "Search visibility improvements"
        assert result["profile"] == "admin"

    def test_role_value_supports_fractional_and_delta_alias(self):
        result = perf.compute_agent_metrics(
            "code-analyst",
            [],
            performance_events=[
                {"metric_key": "code_quality_improvements", "value": 1.5},
                {"metric_key": "code_quality_improvements", "delta": 2},
            ],
        )
        assert result["role_metric_value"] == 3.5


class TestRecordingEvents:
    def test_record_event_default_metric_and_persist(self, monkeypatch):
        put = AsyncMock(return_value={})
        monkeypatch.setattr(perf, "put_item", put)
        event = asyncio.run(
            perf.record_performance_event(
                "seo",
                value=3,
                profile="completeautomate",
                details={"url": "https://vimalmenon.com"},
                timestamp="2026-12-25T10:00:00+00:00",
            )
        )
        assert event["agent_id"] == "seo"
        assert event["metric_key"] == "search_visibility_improvements"
        assert event["value"] == 3
        assert event["profile"] == "completeautomate"
        assert event["timestamp"] == "2026-12-25T10:00:00+00:00"
        assert event["id"].startswith("seo#2026-12-25T10:00:00+00:00#")
        put.assert_awaited_once_with(
            "agent-performance", event["id"], **event
        )

    def test_record_event_alias_resolution_and_custom_objective_key(self, monkeypatch):
        monkeypatch.setattr(perf, "put_item", AsyncMock(return_value={}))
        event = asyncio.run(
            perf.record_performance_event("apollo", "objective_met", 1)
        )
        assert event["agent_id"] == "code-analyst"

    def test_record_event_validates_metric_and_value(self, monkeypatch):
        monkeypatch.setattr(perf, "put_item", AsyncMock(return_value={}))
        with pytest.raises(ValueError, match="unknown metric"):
            asyncio.run(perf.record_performance_event("seo", "wrong-key", 1))
        with pytest.raises(ValueError, match="numeric"):
            asyncio.run(perf.record_performance_event("seo", value="abc"))
        with pytest.raises(ValueError):
            asyncio.run(perf.record_performance_event("not-an-agent", value=1))

    def test_list_events_filters_and_fail_soft(self, monkeypatch):
        query = AsyncMock(
            return_value=[
                {"agent_id": "seo", "metric_key": "search_visibility_improvements", "profile": "a", "timestamp": "2026-12-25T09:00:00Z"},
                {"agent_id": "seo", "metric_key": "objective_met", "profile": "a", "timestamp": "2026-12-25T10:00:00Z"},
                {"agent_id": "code-analyst", "metric_key": "code_quality_improvements", "profile": "a", "timestamp": "2026-12-25T11:00:00Z"},
                "bad",
            ]
        )
        monkeypatch.setattr(perf, "query_items", query)
        items = asyncio.run(
            perf.list_performance_events(
                agent_id="seo", metric_key="search_visibility_improvements", profile="a"
            )
        )
        assert len(items) == 1
        assert items[0]["metric_key"] == "search_visibility_improvements"
        assert query.await_args.args[0] == "agent-performance"

        all_items = asyncio.run(perf.list_performance_events(agent_id="seo"))
        assert [i["timestamp"] for i in all_items] == [
            "2026-12-25T10:00:00Z",
            "2026-12-25T09:00:00Z",
        ]

        monkeypatch.setattr(
            perf, "query_items", AsyncMock(side_effect=Exception("clio down"))
        )
        assert asyncio.run(perf.list_performance_events()) == []


class TestBuildPerformance:
    def test_build_agent_performance_combines_sources(self, monkeypatch):
        monkeypatch.setattr(
            perf,
            "list_outcomes",
            AsyncMock(return_value=[_outcome("accepted"), _outcome("rejected")]),
        )
        monkeypatch.setattr(
            perf,
            "list_lessons",
            AsyncMock(return_value=[{"status": "active", "times_applied": 2}]),
        )
        monkeypatch.setattr(
            perf,
            "get_effective_objectives",
            AsyncMock(
                return_value={"objectives": [{"met": True}, {"met": False}]}
            ),
        )
        monkeypatch.setattr(
            perf,
            "list_performance_events",
            AsyncMock(
                return_value=[
                    {
                        "agent_id": "code-analyst",
                        "metric_key": "code_quality_improvements",
                        "value": 4,
                    }
                ]
            ),
        )
        result = asyncio.run(perf.build_agent_performance("code-analyst", "admin"))
        assert result["success_rate"] == 0.5
        assert result["lessons_applied"] == 2
        assert result["objectives_met"] == 1
        assert result["role_metric_value"] == 4
        assert result["profile"] == "admin"
        assert result["errors"] == []
        perf.get_effective_objectives.assert_awaited_once_with(
            "code-analyst", "admin"
        )

    def test_build_agent_performance_fails_soft_per_source(self, monkeypatch):
        monkeypatch.setattr(
            perf, "list_outcomes", AsyncMock(side_effect=Exception("no outcomes"))
        )
        monkeypatch.setattr(
            perf, "list_lessons", AsyncMock(side_effect=Exception("no lessons"))
        )
        monkeypatch.setattr(
            perf,
            "get_effective_objectives",
            AsyncMock(side_effect=Exception("no objectives")),
        )
        result = asyncio.run(perf.build_agent_performance("seo"))
        assert result["success_rate"] is None
        assert result["lessons_applied"] == 0
        assert result["objectives_met"] == 0
        assert set(result["errors"]) == {
            "outcomes unavailable",
            "lessons unavailable",
            "objectives unavailable",
        }

    def test_summary_defaults_to_all_roles_and_dedupes(self, monkeypatch):
        async def fake_build(agent_id, profile=None):
            return perf.compute_agent_metrics(agent_id, [], profile=profile)

        monkeypatch.setattr(perf, "build_agent_performance", fake_build)
        summary = asyncio.run(perf.build_performance_summary([], None))
        assert summary["agent_count"] == len(agent_objectives.ROLE_CATALOG)
        assert summary["total"] == len(summary["items"])
        assert {i["agent_id"] for i in summary["items"]} == set(
            agent_objectives.ROLE_CATALOG
        )

        selected = asyncio.run(
            perf.build_performance_summary(["seo", "seo-agent", "code-analyst"], "p")
        )
        assert [i["agent_id"] for i in selected["items"]] == ["seo", "code-analyst"]
        assert selected["profile"] == "p"

    def test_summary_survives_single_agent_failure(self, monkeypatch):
        async def fake_build(agent_id, profile=None):
            if agent_id == "seo":
                raise Exception("boom")
            return perf.compute_agent_metrics(agent_id, [], profile=profile)

        monkeypatch.setattr(perf, "build_agent_performance", fake_build)
        summary = asyncio.run(perf.build_performance_summary(["seo", "quality-assurance"]))
        seo = summary["items"][0]
        assert seo["agent_id"] == "seo"
        assert seo["errors"] == ["performance unavailable"]
        assert summary["items"][1]["agent_id"] == "quality-assurance"


class TestPerformanceRoutes:
    def _payload(self, agent_id="seo"):
        return perf.compute_agent_metrics(
            agent_id,
            [_outcome("accepted", agent_id=agent_id), _outcome("rejected", agent_id=agent_id)],
        )

    @pytest.mark.parametrize(
        "path",
        [
            BASE,
            "/api/v1/agents/performance",
            f"{BASE}/seo",
            "/api/v1/agents/performance/seo",
            f"{BASE}/seo/events",
        ],
    )
    def test_routes_require_admin(self, client, non_admin_headers, monkeypatch, path):
        assert client.get(path, headers=non_admin_headers).status_code == 403

    def test_list_agents_performance_endpoint(self, client, admin_headers, monkeypatch):
        fetch = AsyncMock(
            return_value={
                "generated_at": "2026-12-25T00:00:00+00:00",
                "profile": "admin",
                "agent_count": 1,
                "total": 1,
                "items": [self._payload()],
            }
        )
        monkeypatch.setattr("src.main.build_performance_summary", fetch)
        resp = client.get(
            BASE, headers=admin_headers, params={"agents": "seo", "profile": "admin"}
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["items"][0]["agent_id"] == "seo"
        assert data["items"][0]["role_metric_key"] == "search_visibility_improvements"
        fetch.assert_awaited_once_with(["seo"], "admin")

    def test_list_agents_performance_error(self, client, admin_headers, monkeypatch):
        monkeypatch.setattr(
            "src.main.build_performance_summary",
            AsyncMock(side_effect=UpstreamError("Clio down")),
        )
        assert client.get(BASE, headers=admin_headers).status_code == 502
        monkeypatch.setattr(
            "src.main.build_performance_summary",
            AsyncMock(side_effect=ValueError("bad")),
        )
        assert client.get(BASE, headers=admin_headers).status_code == 400

    def test_get_agent_performance_endpoint(self, client, admin_headers, monkeypatch):
        fetch = AsyncMock(return_value=self._payload("code-analyst"))
        monkeypatch.setattr("src.main.build_agent_performance", fetch)
        resp = client.get(
            f"{BASE}/code-analyst", headers=admin_headers, params={"profile": "admin"}
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["agent_id"] == "code-analyst"
        assert data["role_metric_key"] == "code_quality_improvements"
        assert data["success_rate"] == 0.5
        fetch.assert_awaited_once_with("code-analyst", "admin")

    def test_get_agent_performance_errors(self, client, admin_headers, monkeypatch):
        monkeypatch.setattr(
            "src.main.build_agent_performance",
            AsyncMock(side_effect=ValueError("unknown agent")),
        )
        assert client.get(f"{BASE}/nope", headers=admin_headers).status_code == 400
        monkeypatch.setattr(
            "src.main.build_agent_performance",
            AsyncMock(side_effect=UpstreamError("Clio down")),
        )
        assert client.get(f"{BASE}/seo", headers=admin_headers).status_code == 502

    def test_record_performance_event_endpoint(self, client, admin_headers, monkeypatch):
        record = AsyncMock(
            return_value={
                "id": "seo#2026-12-25T00:00:00+00:00#abcd1234",
                "agent_id": "seo",
                "metric_key": "search_visibility_improvements",
                "value": 2,
                "profile": "admin",
                "details": {"url": "https://vimalmenon.com"},
                "timestamp": "2026-12-25T00:00:00+00:00",
                "created_at": "2026-12-25T00:00:00+00:00",
            }
        )
        monkeypatch.setattr("src.main.record_performance_event", record)
        resp = client.post(
            f"{BASE}/seo/events",
            headers=admin_headers,
            json={
                "value": 2,
                "profile": "admin",
                "details": {"url": "https://vimalmenon.com"},
            },
        )
        assert resp.status_code == 200
        assert resp.json()["metric_key"] == "search_visibility_improvements"
        record.assert_awaited_once_with(
            "seo",
            metric_key=None,
            value=2,
            profile="admin",
            details={"url": "https://vimalmenon.com"},
            timestamp=None,
        )

    def test_record_performance_event_errors(self, client, admin_headers, monkeypatch):
        monkeypatch.setattr(
            "src.main.record_performance_event",
            AsyncMock(side_effect=ValueError("bad metric")),
        )
        assert (
            client.post(f"{BASE}/seo/events", headers=admin_headers, json={"value": 1}).status_code
            == 400
        )
        monkeypatch.setattr(
            "src.main.record_performance_event",
            AsyncMock(side_effect=UpstreamError("Clio down")),
        )
        assert (
            client.post(f"{BASE}/seo/events", headers=admin_headers, json={"value": 1}).status_code
            == 502
        )

    def test_list_events_endpoint(self, client, admin_headers, monkeypatch):
        fetch = AsyncMock(
            return_value=[
                {
                    "id": "seo#1",
                    "agent_id": "seo",
                    "metric_key": "search_visibility_improvements",
                    "value": 2,
                    "profile": "admin",
                    "details": {},
                    "timestamp": "2026-12-25T00:00:00+00:00",
                    "created_at": "2026-12-25T00:00:00+00:00",
                }
            ]
        )
        monkeypatch.setattr("src.main.list_performance_events", fetch)
        resp = client.get(
            f"{BASE}/seo/events",
            headers=admin_headers,
            params={"metric_key": "search_visibility_improvements", "profile": "admin"},
        )
        assert resp.status_code == 200
        assert resp.json()["count"] == 1
        assert resp.json()["items"][0]["value"] == 2
        fetch.assert_awaited_once_with(
            agent_id="seo",
            metric_key="search_visibility_improvements",
            profile="admin",
        )
        monkeypatch.setattr(
            "src.main.list_performance_events", AsyncMock(side_effect=ValueError("bad"))
        )
        assert client.get(f"{BASE}/seo/events", headers=admin_headers).status_code == 400
