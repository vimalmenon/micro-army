import asyncio
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import agent_lessons
import design_suggest
import designer_agent
import httpx
import po
import po_status
import pytest
import ux_guardrails as ux
import ux_story_generator
from athena_client import UpstreamError
from prometheus_client import REGISTRY
from src import main

NOW = datetime(2026, 12, 22, tzinfo=timezone.utc)
SUMMARY = "/api/v1/ux/summary"
CHECK = "/api/v1/ux/guardrails/alerts/check"
INTERNAL = "/api/v1/internal/ux-guardrails/alerts/check"
AUDITS = "/api/v1/ux/review-audits"


@pytest.fixture
def store(monkeypatch):
    items = {}

    async def put(app, key, **fields):
        items[app, key] = {"id": key, **deepcopy(fields)}
        return deepcopy(items[app, key])

    async def get(app, key):
        return deepcopy(items.get((app, key)))

    async def query(app):
        return [deepcopy(item) for (bucket, _), item in items.items() if bucket == app]

    monkeypatch.setattr(ux, "put_item", put)
    monkeypatch.setattr(ux, "get_item_strict", get)
    monkeypatch.setattr(ux, "query_items", query)
    return items


def suggestion(id_, profile="admin", status="open", **fields):
    return {"id": id_, "profile": profile, "status": status, **fields}


def coverage(mobile=0):
    return {
        "viewport_names": ["desktop", "mobile"],
        "captured_by_viewport": {"desktop": 2, "mobile": mobile},
        "total_screens": 2,
        "coverage_pct": (2 + mobile) * 25,
        "missing_by_viewport": (
            {"mobile": ["home", "about"][mobile:]} if mobile < 2 else {}
        ),
    }


@pytest.fixture
def sources(monkeypatch):
    reports = {"admin": coverage(), "vimalmenon": coverage(2)}
    suggestions = [
        suggestion("a", status="accepted", verification_status="verified"),
        suggestion("b", status="dismissed"),
        suggestion("c"),
        suggestion("v", profile="vimalmenon", status="accepted"),
    ]
    outcomes = []
    monkeypatch.setattr(
        ux.scope_profiles,
        "list_profiles",
        AsyncMock(return_value=[{"name": profile} for profile in reports]),
    )
    monkeypatch.setattr(
        ux.screenshot_client,
        "get_viewport_coverage",
        AsyncMock(side_effect=lambda profile: reports[profile]),
    )
    monkeypatch.setattr(
        ux.po_status, "list_suggestions", AsyncMock(return_value=suggestions)
    )
    monkeypatch.setattr(
        ux.agent_outcomes, "list_outcomes", AsyncMock(return_value=outcomes)
    )
    monkeypatch.setattr(
        ux.agent_lessons,
        "get_lesson_kill_switch",
        AsyncMock(
            return_value={"scopes": {"profile:admin": True, "role:writer": True}}
        ),
    )
    return reports, suggestions, outcomes


def test_summary_and_prometheus_metrics(store, sources):
    def sample(name, profile="admin", **labels):
        return REGISTRY.get_sample_value(name, {"profile": profile, **labels})

    metric = "hestia_ux_lessons_injected_total"
    before = sample(metric) or 0
    other = sample(metric, "vimalmenon") or 0
    ux.observe_ux_lessons_injected("admin", 2)
    result = asyncio.run(ux.build_ux_summary(now=NOW))
    admin, portfolio = result["profiles"]
    assert admin["profile"] == "admin"
    assert admin["coverage"] == {
        "coverage_pct": 50,
        "screens_covered": {"desktop": 2, "mobile": 0},
        "screens_total": {"desktop": 2, "mobile": 2},
        "missing_by_viewport": {"mobile": ["home", "about"]},
    }
    assert admin["suggestions"] == {
        "accepted": 1,
        "dismissed": 1,
        "open": 1,
        "total": 3,
        "acceptance_rate": 0.5,
        "verified": 1,
        "not_landed": 0,
        "inconclusive": 0,
    }
    assert admin["kill_switch"] == {
        "disabled": True,
        "profile": True,
        "role": False,
        "shared": False,
        "global": False,
        "scopes": {"profile:admin": True},
    }
    assert portfolio["suggestions"]["acceptance_rate"] == 1
    assert portfolio["kill_switch"]["disabled"] is False
    assert portfolio["lessons_injected"] == other
    assert admin["lessons_injected"] == sample(metric) == before + 2
    assert sample("hestia_ux_screens_covered_total", viewport="mobile") == 0
    assert sample("hestia_ux_screens_total_total", viewport="mobile") == 2
    assert sample("hestia_ux_coverage_pct", "vimalmenon") == 100
    assert sample("hestia_ux_suggestions", status="dismissed") == 1
    assert sample("hestia_ux_suggestion_acceptance_rate") == 0.5
    assert sample("hestia_ux_lesson_kill_switch") == 1
    assert result["alerts"] == []
    assert store[ux.UX_GUARDRAILS_STATE_APP, "state"]["coverage"] == {
        "admin": 50,
        "vimalmenon": 100,
    }


def test_alerts_and_notification_dedupe_through_recovery(store, sources, monkeypatch):
    reports, suggestions, outcomes = sources
    assert asyncio.run(ux.build_ux_summary(now=NOW))["alerts"] == []
    reports["vimalmenon"] = coverage(1)
    suggestions.append(
        suggestion(
            "shared-id",
            status="accepted",
            verification_status="not_landed",
            screen="home",
            viewport="mobile",
            created_identifier="COM-1",
        )
    )
    outcomes.extend(
        [
            {
                "signal": "suggestion_not_landed",
                "details": {"profile": "admin", "suggestion_id": "shared-id"},
            },
            {
                "signal": "suggestion_not_landed",
                "details": {
                    "profile": "vimalmenon",
                    "suggestion_id": "shared-id",
                    "screen": "portfolio",
                    "viewport": "desktop",
                    "story_id": "COM-2",
                },
            },
        ]
    )
    notify = AsyncMock(return_value={"sent": 1})
    monkeypatch.setattr(ux.push, "send_notification", notify)
    dashboard = asyncio.run(ux.build_ux_summary(now=NOW))
    drop = next(
        alert for alert in dashboard["alerts"] if alert["kind"] == "coverage_drop"
    )
    assert (drop["previous_pct"], drop["current_pct"], drop["delta"]) == (100, 75, -25)
    assert drop in dashboard["profiles"][1]["alerts"]
    assert ux.evaluate_ux_alerts(dashboard, {"vimalmenon": 100}) == dashboard["alerts"]
    first = asyncio.run(ux.check_ux_guardrails_and_notify(now=NOW))
    assert first["pushed"] == 3
    landed = [
        alert for alert in first["new"] if alert["kind"] == "suggestion_not_landed"
    ]
    assert [
        (a["profile"], a["suggestion_id"], a["screen"], a["viewport"], a["story_id"])
        for a in landed
    ] == [
        ("admin", "shared-id", "home", "mobile", "COM-1"),
        ("vimalmenon", "shared-id", "portfolio", "desktop", "COM-2"),
    ]
    second = asyncio.run(ux.check_ux_guardrails_and_notify(now=NOW))
    assert not second["new"] and second["pushed"] == 0
    assert notify.await_count == 3
    reports["vimalmenon"] = coverage(2)
    suggestions[-1]["verification_status"] = "verified"
    recovered = asyncio.run(ux.check_ux_guardrails_and_notify(now=NOW))
    assert recovered["recovered"] == [
        "coverage_drop:vimalmenon",
        "suggestion_not_landed:admin:shared-id",
    ]


def test_missing_sources_do_not_overwrite_coverage_or_fake_a_drop(
    store, sources, monkeypatch
):
    asyncio.run(ux.build_ux_summary(profiles=["admin"], now=NOW))
    for module, name in (
        (ux.screenshot_client, "get_viewport_coverage"),
        (ux.po_status, "list_suggestions"),
        (ux.agent_outcomes, "list_outcomes"),
        (ux.agent_lessons, "get_lesson_kill_switch"),
        (ux.scope_profiles, "list_profiles"),
    ):
        monkeypatch.setattr(
            module, name, AsyncMock(side_effect=UpstreamError("offline"))
        )
    result = asyncio.run(ux.build_ux_summary(now=NOW))
    assert [p["profile"] for p in result["profiles"]] == list(ux.STORY_PROFILES)
    assert result["profiles"][0]["coverage"]["coverage_pct"] is None
    assert result["profiles"][0]["suggestions"]["acceptance_rate"] is None
    assert not result["alerts"]
    assert store[ux.UX_GUARDRAILS_STATE_APP, "state"]["coverage"] == {"admin": 50}


def test_agents_propose_only_po_approval_creates_story(
    client, admin_headers, monkeypatch
):
    raw = {
        "title": "Reduce visual clutter",
        "priority": 1,
        "code": "patch",
        "create_story": True,
    }
    assert ux.BOUNDARY_FIELDS >= {"priority", "code", "create_story"}
    assert ux.enforce_ux_boundary(raw) == {"title": raw["title"]}
    candidate_model = AsyncMock(
        return_value='{"title":"Reduce visual clutter","priority":1,"affected_files":["x"]}'
    )
    monkeypatch.setattr(ux_story_generator, "generate_text", candidate_model)
    monkeypatch.setattr(
        ux_story_generator, "inject_active_lessons", AsyncMock(return_value="")
    )
    create_story = AsyncMock(return_value={"identifier": "COM-1"})
    monkeypatch.setattr(po, "create_story", create_story)
    candidate = asyncio.run(
        ux_story_generator.generate_ux_candidate("", "", [], profile="admin")
    )
    assert candidate == {"title": "UX: Reduce visual clutter", "description": ""}
    for prompt in (
        design_suggest.UX_PROMPT_CONTRACT,
        candidate_model.call_args.args[0],
    ):
        assert all(
            text in prompt.lower()
            for text in ("no priority", "no code-level", "no story creation")
        )
    assert '"priority"' not in candidate_model.call_args.args[0]
    create_story.assert_not_awaited()

    item = suggestion(
        "ux-1", profile="vimalmenon", title=candidate["title"], priority=3
    )
    monkeypatch.setattr(po_status, "_get_suggestion", AsyncMock(return_value=item))
    monkeypatch.setattr(po_status, "_put_suggestion", AsyncMock())
    monkeypatch.setattr(po_status, "record_outcome", AsyncMock())
    metric = "hestia_ux_suggestion_decisions_total"
    labels = {"profile": "vimalmenon", "status": "accepted"}
    before = REGISTRY.get_sample_value(metric, labels) or 0
    url = "/api/v1/ux/suggest-stories/ux-1/accept"
    assert client.post(url).status_code == 401
    assert client.post(url, headers=admin_headers).json()["identifier"] == "COM-1"
    create_story.assert_awaited_once_with(
        candidate["title"], "Suggested by UX Designer", 3, profile="vimalmenon"
    )
    assert REGISTRY.get_sample_value(metric, labels) == before + 1


def test_review_audit_preserves_profile_and_injected_lessons(store, monkeypatch):
    shot = {
        "id": "shot",
        "screen": "Dashboard",
        "scene": "ignored",
        "profile": "admin",
        "url": "http://a/shot",
    }
    monkeypatch.setattr(design_suggest, "get_screenshot", AsyncMock(return_value=shot))
    monkeypatch.setattr(
        design_suggest, "get_article", AsyncMock(return_value={"content": "standard"})
    )
    monkeypatch.setattr(
        agent_lessons,
        "lessons_for_agent",
        AsyncMock(
            side_effect=lambda *args, profile_id, **kw: [
                {"id": profile_id, "text": f"Lesson for {profile_id}"}
            ]
        ),
    )
    vision = AsyncMock(
        return_value='[{"title":"Improve legibility","severity":"low","priority":1,"code":"patch"}]'
    )
    monkeypatch.setattr(design_suggest, "analyze_image", vision)
    monkeypatch.setattr(
        design_suggest.issue_client, "get_backlog", AsyncMock(return_value=[])
    )
    listing = AsyncMock(return_value=[])
    monkeypatch.setattr(po_status, "list_suggestions", listing)
    monkeypatch.setattr(po_status, "put_item", AsyncMock())
    create_review = AsyncMock(return_value={"id": "review"})
    monkeypatch.setattr(designer_agent, "create_review", create_review)
    monkeypatch.setattr(
        designer_agent,
        "update_review",
        AsyncMock(return_value={"id": "review", "version": 2}),
    )
    create_story = AsyncMock()
    monkeypatch.setattr(po, "create_story", create_story)

    async def review_twice():
        first = await designer_agent.review_screenshot(shot, profile="vimalmenon")
        assert agent_lessons.get_last_injected_lessons("ux-designer", "admin") == []
        assert first["action"] == "created"
        # Replacing injection with a stub must not reuse this profile's previous lessons.
        monkeypatch.setattr(
            design_suggest,
            "inject_active_lessons",
            AsyncMock(side_effect=lambda _, prompt, **kw: prompt),
        )
        return await designer_agent.review_screenshot(
            shot,
            existing={"id": "review", "profile": "vimalmenon"},
            force=True,
            profile="vimalmenon",
        )

    with patch("design_suggest.httpx.AsyncClient") as client:
        client.return_value.__aenter__.return_value.get = AsyncMock(
            return_value=httpx.Response(
                200, content=b"image", request=httpx.Request("GET", shot["url"])
            )
        )
        assert asyncio.run(review_twice())["action"] == "updated"
    create_story.assert_not_awaited()
    create_review.assert_awaited_once()
    assert create_review.call_args.kwargs["profile"] == "vimalmenon"
    assert listing.call_args.kwargs["profile"] == "vimalmenon"
    assert "Lesson for vimalmenon" in vision.call_args_list[0].args[1]
    assert "Lesson for vimalmenon" not in vision.call_args_list[1].args[1]
    asyncio.run(ux.record_ux_review_audit("admin", now=NOW))
    updated, created = asyncio.run(ux.list_ux_review_audits("vimalmenon"))
    assert updated["action"] == "updated" and updated["lessons_used"] == []
    assert created["action"] == "created"
    assert (created["profile"], created["screen"], created["viewport"]) == (
        "vimalmenon",
        "Dashboard",
        "desktop",
    )
    assert created["review_id"] == "review" and created["screenshot_id"] == "shot"
    assert created["suggestion_ids"][0].startswith("ux-")
    assert created["lessons_used"] == ["vimalmenon"] and created["lesson_count"] == 1
    assert len(asyncio.run(ux.list_ux_review_audits(limit=2))) == 2
    assert asyncio.run(ux.list_ux_review_audits("admin"))[0]["profile"] == "admin"


def test_review_and_audit_reads_are_fail_soft(monkeypatch, caplog):
    async def stalled(*args, **kwargs):
        await asyncio.sleep(20)

    monkeypatch.setattr(ux, "put_item", stalled)
    monkeypatch.setattr(ux, "AUDIT_TIMEOUT", 0.01)
    monkeypatch.setattr(
        ux, "query_items", AsyncMock(side_effect=UpstreamError("offline"))
    )
    monkeypatch.setattr(
        designer_agent, "generate_suggestions", AsyncMock(return_value={})
    )
    monkeypatch.setattr(
        designer_agent, "create_review", AsyncMock(return_value={"id": "review"})
    )
    review = asyncio.run(
        designer_agent.review_screenshot({"id": "shot", "profile": "admin"})
    )
    assert review["action"] == "created" and review["review_id"] == "review"
    assert asyncio.run(ux.list_ux_review_audits()) == []
    assert "record_ux_review_audit failed" in caplog.text
    assert "list_ux_review_audits failed" in caplog.text


def test_guardrail_routes_success_and_auth(client, admin_headers, headers, monkeypatch):
    from config import settings

    monkeypatch.setattr(settings, "api_key", headers["X-API-Key"])
    monkeypatch.setattr(
        main, "build_ux_summary", AsyncMock(return_value={"profiles": []})
    )
    monkeypatch.setattr(
        main, "check_ux_guardrails_and_notify", AsyncMock(return_value={"pushed": 0})
    )
    audits = AsyncMock(return_value=[{"id": "audit"}])
    monkeypatch.setattr(main, "list_ux_review_audits", audits)
    for path in (SUMMARY, "/api/v1/ux/guardrails"):
        assert client.get(path).status_code == 401
        assert client.get(path, headers=admin_headers).json() == {"profiles": []}
    assert client.post(CHECK).status_code == 401
    assert client.post(CHECK, headers=headers).status_code == 401
    assert client.post(CHECK, headers=admin_headers).json() == {"pushed": 0}
    assert client.post(INTERNAL, headers=admin_headers).status_code == 401
    assert client.post(INTERNAL, headers=headers).json() == {"pushed": 0}
    assert client.get(AUDITS).status_code == 401
    assert (
        client.get(AUDITS, headers=admin_headers, params={"limit": 0}).status_code
        == 422
    )
    assert client.get(
        AUDITS, headers=admin_headers, params={"profile": "admin", "limit": 2}
    ).json() == {
        "audits": [{"id": "audit"}],
    }
    audits.assert_awaited_once_with(profile="admin", limit=2)


def test_guardrail_routes_forbid_non_admin(client, non_admin_headers):
    assert client.get(SUMMARY, headers=non_admin_headers).status_code == 403
    assert client.get(AUDITS, headers=non_admin_headers).status_code == 403
    assert client.post(CHECK, headers=non_admin_headers).status_code == 403


@pytest.mark.parametrize(
    ("error", "status"),
    [(ValueError("bad request"), 400), (UpstreamError("offline"), 502)],
)
def test_guardrail_routes_map_errors(client, admin_headers, monkeypatch, error, status):
    for name in (
        "build_ux_summary",
        "check_ux_guardrails_and_notify",
        "list_ux_review_audits",
    ):
        monkeypatch.setattr(main, name, AsyncMock(side_effect=error))
    for response in (
        client.get(SUMMARY, headers=admin_headers),
        client.get(AUDITS, headers=admin_headers),
        client.post(CHECK, headers=admin_headers),
    ):
        assert response.status_code == status
        assert response.json() == {"detail": str(error)}
