"""Tests for agent self-improvement trend aggregation (COM-45)."""

import asyncio
from datetime import datetime, timezone
from unittest.mock import AsyncMock

import pytest

import agent_improvement_trends as trends
import agent_objectives
from athena_client import UpstreamError

NOW = datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)
BASE = "/api/v1/agent-self-improvement/trends"


def _outcome(agent_id, signal, timestamp, source_id="s1"):
    return {
        "agent_id": agent_id,
        "signal": signal,
        "timestamp": timestamp,
        "source": source_id,
        "evidence": "evidence",
        "id": f"{agent_id}:{timestamp}:{signal}",
    }


class TestBuckets:
    def test_day_week_month_bucket_starts(self):
        day_starts = trends._bucket_starts(NOW, "day", 3)
        assert [trends._bucket_label(s, "day") for s in day_starts] == [
            "2026-12-23",
            "2026-12-24",
            "2026-12-25",
        ]
        week_starts = trends._bucket_starts(NOW, "week", 3)
        assert [trends._bucket_label(s, "week") for s in week_starts] == [
            "2026-W50",
            "2026-W51",
            "2026-W52",
        ]
        month_starts = trends._bucket_starts(NOW, "month", 3)
        assert [trends._bucket_label(s, "month") for s in month_starts] == [
            "2026-10",
            "2026-11",
            "2026-12",
        ]

    def test_bucket_end_handles_december_month_rollover(self):
        start = datetime(2026, 12, 1, tzinfo=timezone.utc)
        assert trends._bucket_end(start, "month") == datetime(
            2027, 1, 1, tzinfo=timezone.utc
        )
        week = datetime(2026, 12, 21, tzinfo=timezone.utc)
        assert trends._bucket_end(week, "week") == datetime(
            2026, 12, 28, tzinfo=timezone.utc
        )

    def test_bucketize_groups_outcomes_lessons_objective_events(self):
        outcomes = [
            _outcome("seo", "accepted", "2026-12-25T09:00:00+00:00"),
            _outcome("seo", "rejected", "2026-12-25T10:00:00+00:00"),
            _outcome("seo", "correct", "2026-12-24T10:00:00+00:00"),
            _outcome("seo", "incorrect", "2026-12-24T11:00:00+00:00"),
            _outcome("seo", "accepted", "2026-01-01T00:00:00+00:00"),
        ]
        lessons = [
            {"id": "l1", "created_at": "2026-12-25T08:00:00+00:00"},
            {"id": "l2", "created_at": "2026-12-25T09:00:00+00:00"},
        ]
        events = [
            {
                "metric_key": "objective_met",
                "value": 2,
                "timestamp": "2026-12-25T09:30:00+00:00",
            },
            {
                "metric_key": "search_visibility_improvements",
                "value": 5,
                "timestamp": "2026-12-25T09:30:00+00:00",
            },
        ]
        buckets = trends._bucketize_agent(
            "seo", outcomes, lessons, events, unit="day", periods=3, now=NOW
        )
        assert len(buckets) == 3
        by_label = {b["label"]: b for b in buckets}
        today = by_label["2026-12-25"]
        assert today["accepted"] == 1
        assert today["rejected"] == 1
        assert today["success_total"] == 2
        assert today["success_rate"] == 0.5
        assert today["outcome_quality_score"] == 0.5
        assert today["suggestions_made"] == 2
        assert today["lessons_learned"] == 2
        assert today["lessons_cumulative"] == 2
        assert today["objectives_met"] == 2
        yesterday = by_label["2026-12-24"]
        assert yesterday["correct"] == 1
        assert yesterday["incorrect"] == 1
        assert yesterday["outcome_quality_score"] == 0.5
        assert by_label["2026-12-23"]["success_rate"] is None

    def test_bucketize_weeks_and_months(self):
        outcomes = [
            _outcome("seo", "accepted", "2026-12-25T09:00:00+00:00"),
            _outcome("seo", "accepted", "2026-10-15T09:00:00+00:00"),
        ]
        weeks = trends._bucketize_agent(
            "seo", outcomes, [], [], unit="week", periods=12, now=NOW
        )
        by_week = {b["label"]: b for b in weeks}
        assert by_week["2026-W52"]["suggestions_made"] == 1
        months = trends._bucketize_agent(
            "seo", outcomes, [], [], unit="month", periods=3, now=NOW
        )
        by_month = {b["label"]: b for b in months}
        assert by_month["2026-10"]["suggestions_made"] == 1
        assert by_month["2026-12"]["suggestions_made"] == 1
        assert len(months) == 3


class TestProfileFiltering:
    def test_enabled_agents_for_profile_matches_scope_keywords(self):
        enabled = trends.enabled_agents_for_profile(
            ["Complete Automate marketing website", "SEO", "content", "brand", "lead generation"]
        )
        assert "seo" in enabled
        assert "content-strategist" in enabled
        assert "marketing" in enabled
        assert "code-analyst" not in enabled

        admin = trends.enabled_agents_for_profile(
            ["platform maturity", "reliability", "security", "delivery automation"]
        )
        assert "code-analyst" in admin
        assert "quality-analyst" in admin

    def test_no_scope_entries_enables_every_candidate(self):
        assert trends.enabled_agents_for_profile([]) == sorted(
            agent_objectives.ROLE_CATALOG
        )
        assert trends.enabled_agents_for_profile(None, ["seo", "quality-assurance"]) == ["quality-assurance", "seo"]

    def test_ignores_route_param_focus_entries(self):
        enabled = trends.enabled_agents_for_profile(
            ["route:agents", "param:profile", "focus:seo"], ["seo", "quality-assurance"]
        )
        assert enabled == ["quality-assurance", "seo"]


class TestBuildTrends:
    def _patch_sources(self, monkeypatch, outcomes=None, lessons=None, events=None):
        monkeypatch.setattr(
            trends, "list_outcomes", AsyncMock(return_value=outcomes or [])
        )
        monkeypatch.setattr(trends, "query_items", AsyncMock(return_value=events or []))
        monkeypatch.setattr(
            trends,
            "list_lessons",
            AsyncMock(side_effect=lambda agent_id: (lessons or {}).get(agent_id, [])),
        )
        monkeypatch.setattr(
            trends,
            "get_effective_objectives",
            AsyncMock(
                side_effect=lambda agent_id, profile: {
                    "objectives": [{"text": f"{agent_id} objective", "source": "profile"}]
                }
            ),
        )
        monkeypatch.setattr(
            trends,
            "resolve_profile",
            AsyncMock(
                return_value=(
                    "completeautomate",
                    {"name": "completeautomate", "in_scope": ["SEO", "content", "brand"]},
                )
            ),
        )

    def test_build_trends_includes_lessons_objectives_suggestions_and_buckets(
        self, monkeypatch
    ):
        self._patch_sources(
            monkeypatch,
            outcomes=[
                _outcome("seo", "accepted", "2026-12-25T09:00:00+00:00", "s1"),
                _outcome("seo", "rejected", "2026-12-24T09:00:00+00:00", "s2"),
                _outcome("code-analyst", "accepted", "2026-12-25T09:00:00+00:00", "s3"),
            ],
            lessons={
                "seo": [
                    {
                        "id": "l1",
                        "text": "Improve titles",
                        "status": "active",
                        "created_at": "2026-12-25T08:00:00+00:00",
                        "hit_count": 3,
                    }
                ]
            },
            events=[
                {
                    "agent_id": "seo",
                    "metric_key": "search_visibility_improvements",
                    "value": 4,
                    "timestamp": "2026-12-25T09:00:00+00:00",
                }
            ],
        )
        result = asyncio.run(
            trends.build_improvement_trends(
                profile="completeautomate", range_name="weeks", now=NOW
            )
        )
        assert result["range"] == "weeks"
        assert result["bucket_unit"] == "week"
        assert result["period_count"] == 12
        assert result["profile"] == "completeautomate"
        # profile filter excludes code-analyst
        names = [item["agent_id"] for item in result["items"]]
        assert "seo" in names
        assert "code-analyst" not in names
        seo = next(i for i in result["items"] if i["agent_id"] == "seo")
        assert seo["success_rate"] == 0.5
        assert seo["outcome_quality_score"] == 0.5
        assert seo["role_metric"]["key"] == "search_visibility_improvements"
        assert seo["role_metric"]["value"] == 4
        assert seo["suggestion_count"] == 2
        assert seo["lessons"][0]["text"] == "Improve titles"
        assert seo["lessons"][0]["hit_count"] == 3
        assert seo["objectives_total"] == 1
        assert seo["objectives"][0]["text"] == "seo objective"
        assert seo["suggestions"][0]["signal"] == "accepted"
        assert len(seo["buckets"]) == 12
        week = next(b for b in seo["buckets"] if b["label"] == "2026-W52")
        assert week["accepted"] == 1
        assert week["rejected"] == 1

    def test_build_trends_without_profile_includes_all_candidates_and_fails_soft(
        self, monkeypatch
    ):
        monkeypatch.setattr(
            trends, "list_outcomes", AsyncMock(side_effect=Exception("clio down"))
        )
        monkeypatch.setattr(
            trends, "query_items", AsyncMock(side_effect=Exception("clio down"))
        )
        monkeypatch.setattr(
            trends,
            "list_lessons",
            AsyncMock(side_effect=Exception("lessons down")),
        )
        monkeypatch.setattr(
            trends,
            "get_effective_objectives",
            AsyncMock(side_effect=Exception("objectives down")),
        )
        result = asyncio.run(
            trends.build_improvement_trends(["seo", "quality-assurance"], range_name="days", now=NOW)
        )
        assert [i["agent_id"] for i in result["items"]] == ["quality-assurance", "seo"]
        assert result["range"] == "days"
        assert len(result["items"][0]["buckets"]) == 14
        assert "outcomes unavailable" in result["errors"]
        assert "performance events unavailable" in result["errors"]
        assert "lessons unavailable" in result["errors"]
        assert "objectives unavailable" in result["errors"]
        assert result["items"][0]["success_rate"] is None

    def test_build_trends_validates_range_and_deduplicates(self, monkeypatch):
        self._patch_sources(monkeypatch)
        with pytest.raises(ValueError, match="range"):
            asyncio.run(trends.build_improvement_trends(range_name="years"))
        result = asyncio.run(
            trends.build_improvement_trends(
                ["seo", "seo"], range_name="months", now=NOW
            )
        )
        assert [i["agent_id"] for i in result["items"]] == ["seo"]
        assert len(result["items"][0]["buckets"]) == 12

    def test_build_trends_discovered_agents_added(self, monkeypatch):
        self._patch_sources(
            monkeypatch,
            outcomes=[_outcome("marketing", "accepted", "2026-12-25T09:00:00Z")],
        )
        result = asyncio.run(
            trends.build_improvement_trends(["seo"], range_name="days", now=NOW)
        )
        assert sorted(i["agent_id"] for i in result["items"]) == ["marketing", "seo"]


class TestTrendRoutes:
    @pytest.mark.parametrize(
        "path",
        [
            BASE,
            f"{BASE}/seo",
        ],
    )
    def test_trends_require_admin(self, client, non_admin_headers, path):
        assert client.get(path, headers=non_admin_headers).status_code == 403

    def test_trends_route_passes_filters(self, client, admin_headers, monkeypatch):
        fetch = AsyncMock(
            return_value={
                "generated_at": "2026-12-25T12:00:00+00:00",
                "range": "days",
                "bucket_unit": "day",
                "period_count": 14,
                "profile": "admin",
                "enabled_agents": ["seo"],
                "agent_count": 1,
                "total": 1,
                "items": [{"agent_id": "seo", "buckets": []}],
                "errors": [],
            }
        )
        monkeypatch.setattr("src.main.build_improvement_trends", fetch)
        resp = client.get(
            BASE,
            headers=admin_headers,
            params={"agents": "seo, qa", "profile": "admin", "range": "days"},
        )
        assert resp.status_code == 200
        assert resp.json()["items"][0]["agent_id"] == "seo"
        fetch.assert_awaited_once_with(
            ["seo", "quality-assurance"], profile="admin", range_name="days"
        )

    def test_trends_route_errors(self, client, admin_headers, monkeypatch):
        monkeypatch.setattr(
            "src.main.build_improvement_trends",
            AsyncMock(side_effect=ValueError("bad range")),
        )
        assert client.get(BASE, headers=admin_headers).status_code == 400
        monkeypatch.setattr(
            "src.main.build_improvement_trends",
            AsyncMock(side_effect=UpstreamError("Clio down")),
        )
        assert client.get(BASE, headers=admin_headers).status_code == 502

    def test_single_agent_trend_route_returns_item(
        self, client, admin_headers, monkeypatch
    ):
        fetch = AsyncMock(
            return_value={
                "generated_at": "2026-12-25T12:00:00+00:00",
                "range": "weeks",
                "bucket_unit": "week",
                "period_count": 12,
                "profile": None,
                "enabled_agents": ["seo"],
                "agent_count": 1,
                "total": 1,
                "items": [{"agent_id": "seo", "buckets": []}],
                "errors": [],
            }
        )
        monkeypatch.setattr("src.main.build_improvement_trends", fetch)
        resp = client.get(f"{BASE}/seo", headers=admin_headers)
        assert resp.status_code == 200
        assert resp.json()["item"]["agent_id"] == "seo"
        fetch.assert_awaited_once_with(["seo"], profile=None, range_name="weeks")
