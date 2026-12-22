import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from prometheus_client import generate_latest

import agent_skills
import code_analysis
import oracle
import po
import profile_guardrails as guardrails
from athena_client import UpstreamError

_REAL_CAPTURE = guardrails.capture_agent_run


def _skill(name, scope, *, scope_id="", profile_id="", skill_id=None, content="body"):
    return {
        "id": skill_id or name.lower().replace(" ", "-"),
        "name": name,
        "content": content,
        "scope": scope,
        "scope_id": scope_id,
        "profile_id": profile_id,
    }


def test_inheritance_chain_profile_to_oracle_po_apollo():
    chain = guardrails.build_inheritance_chain(
        " CompleteAutomate ",
        focus="Marketing growth",
        focus_feature="SEO",
        skills_by_agent={"oracle": [_skill("Oracle skill", "role", scope_id="oracle")]},
    )
    assert chain["chain"] == ["profile", "oracle", "product-owner", "code-analyst"]
    assert chain["profile"] == {
        "profile": "completeautomate",
        "label": "Complete Automate",
        "focus": "Marketing growth",
        "focus_feature": "SEO",
    }
    assert chain["oracle"]["inherited_from"] == ["profile"]
    assert chain["product-owner"]["inherited_from"] == ["profile", "oracle"]
    assert chain["code-analyst"]["inherited_from"] == [
        "profile",
        "oracle",
        "product-owner",
    ]
    for agent in ("oracle", "product-owner", "code-analyst"):
        assert chain[agent]["profile"] == "completeautomate"
        assert chain[agent]["focus"] == "Marketing growth"
        assert chain[agent]["focus_feature"] == "SEO"
    assert chain["oracle"]["skills"][0]["name"] == "Oracle skill"
    assert chain["code-analyst"]["repos"] == ["web"]
    assert "web/apps/completeautomate/src" in chain["code-analyst"]["app_paths"]
    assert any(
        "marketing" in rule.casefold() for rule in chain["code-analyst"]["conventions"]
    )


def test_scope_precedence_and_cross_profile_isolation():
    supplied = {
        "product-owner:profile:completeautomate": [
            _skill(
                "Conflict",
                "profile_role",
                scope_id="completeautomate",
                profile_id="completeautomate",
                content="profile+role wins",
            ),
            _skill(
                "Other profile",
                "profile",
                scope_id="vimalmenon",
                profile_id="vimalmenon",
                content="must not leak",
            ),
        ],
        "role": [
            _skill("Conflict", "role", scope_id="product-owner", content="role"),
            _skill("Role only", "role", scope_id="product-owner"),
        ],
        "profile": [
            _skill(
                "Conflict",
                "profile",
                scope_id="completeautomate",
                profile_id="completeautomate",
                content="profile",
            ),
            _skill(
                "Profile only",
                "profile",
                scope_id="completeautomate",
                profile_id="completeautomate",
            ),
        ],
        "shared": [
            _skill("Conflict", "shared", content="shared"),
            _skill("Shared only", "shared"),
        ],
    }
    resolved = asyncio.run(
        agent_skills.resolve_skills(
            "product-owner",
            "completeautomate",
            digest_run_id="run-1",
            kill_switch=False,
            supplied_scopes=supplied,
        )
    )
    assert [group["scope"] for group in resolved["groups"]] == list(agent_skills.SCOPES)
    assert [skill["name"] for skill in resolved["skills"]] == [
        "Conflict",
        "Role only",
        "Profile only",
        "Shared only",
    ]
    assert resolved["skills"][0]["content"] == "profile+role wins"
    assert all("must not leak" not in skill["content"] for skill in resolved["skills"])
    doc = asyncio.run(
        guardrails.record_agent_run(
            "product-owner",
            "completeautomate",
            focus="Marketing growth",
            focus_feature="SEO",
            skills=resolved["skills"],
            skills_resolved=resolved,
            run_id="precedence",
            persist=False,
        )
    )
    assert doc["skills_by_scope"] == {
        "profile": 1,
        "profile_role": 1,
        "role": 1,
        "shared": 1,
    }
    assert doc["mismatch"] is False and doc["cross_profile_leakage"] is False


def test_evaluate_run_inheritance_flags_mismatches_and_leakage():
    known = {
        "completeautomate": ["Marketing growth"],
        "vimalmenon": ["Personal portfolio"],
    }
    clean = guardrails.evaluate_run_inheritance(
        "completeautomate",
        focus="Marketing growth",
        skills=[
            _skill(
                "Own",
                "profile_role",
                scope_id="completeautomate",
                profile_id="completeautomate",
            ),
            _skill("Shared", "shared"),
        ],
        known_profile_focuses=known,
    )
    assert clean == {
        "mismatch": False,
        "reasons": [],
        "missing_focus": False,
        "cross_profile_leakage": False,
    }
    wrong_focus = guardrails.evaluate_run_inheritance(
        "completeautomate",
        focus="Personal portfolio",
        known_profile_focuses=known,
    )
    assert wrong_focus["reasons"] == ["cross_profile_focus"]
    assert wrong_focus["cross_profile_leakage"] is True
    wrong_profile = guardrails.evaluate_run_inheritance(
        "completeautomate",
        focus="Marketing growth",
        actual_profile="vimalmenon",
        expected_profile="admin",
    )
    assert wrong_profile["reasons"] == ["profile_mismatch"]
    wrong_skill = guardrails.evaluate_run_inheritance(
        "completeautomate",
        focus="Marketing growth",
        skills=[
            _skill(
                "Leak",
                "profile_role",
                scope_id="vimalmenon",
                profile_id="vimalmenon",
            )
        ],
    )
    assert wrong_skill["reasons"] == ["cross_profile_skill"]
    missing = guardrails.evaluate_run_inheritance("completeautomate", focus="  ")
    assert missing == {
        "mismatch": True,
        "reasons": ["missing_focus"],
        "missing_focus": True,
        "cross_profile_leakage": False,
    }


def test_record_agent_run_audit_fields_and_metrics():
    put = AsyncMock()
    resolved = {
        "skills": [
            _skill(
                "Own",
                "profile_role",
                scope_id="completeautomate",
                profile_id="completeautomate",
                skill_id="skill-1",
            ),
            _skill("Shared", "shared", skill_id="skill-2"),
        ],
        "kill_switch": {
            "global": False,
            "roles": ["product-owner"],
            "profiles": [],
            "profile_roles": [],
            "scopes": {},
            "reason": "maintenance",
        },
        "disabled_by": None,
    }
    with patch.object(guardrails, "put_item", put):
        doc = asyncio.run(
            guardrails.record_agent_run(
                "oracle",
                "completeautomate",
                focus="Marketing growth",
                focus_feature="SEO",
                focus_source="profile",
                skills_resolved=resolved,
                digest_run_id="run-1",
                run_id="run-1",
                prompt_snapshot_id="snap-1",
                now="2026-12-22T00:00:00Z",
            )
        )
    assert doc["id"] == "oracle:run-1"
    assert doc["agent_id"] == "oracle"
    assert doc["profile"] == doc["agent_profile"] == "completeautomate"
    assert doc["focus"] == "Marketing growth" and doc["focus_feature"] == "SEO"
    assert doc["inheritance_chain"] == [
        "profile",
        "oracle",
        "product-owner",
        "code-analyst",
    ]
    assert doc["skill_count"] == 2
    assert doc["skills_by_scope"] == {"profile_role": 1, "shared": 1}
    assert doc["skills"][0]["version"] == 1
    assert doc["kill_switch"]["disabled"] is True
    assert doc["kill_switch"]["roles"] == ["product-owner"]
    assert doc["kill_switch"]["state"]["role:product-owner"] == 1
    assert doc["mismatch"] is False and doc["mismatch_reasons"] == []
    assert doc["recorded_at"] == "2026-12-22T00:00:00Z"
    assert doc["recorded"] is True
    put.assert_awaited_once()
    assert put.await_args.args == ("agent-run-audit", "oracle:run-1")
    assert put.await_args.kwargs["prompt_snapshot_id"] == "snap-1"
    text = generate_latest().decode()
    assert "hestia_agent_runs_total" in text
    assert "hestia_skills_injected_total" in text
    assert "hestia_skill_kill_switch_disabled" in text
    assert "hestia_focus_inheritance_mismatches_total" in text


def test_record_agent_run_flags_leakage_and_store_failure_is_fail_soft(caplog):
    put = AsyncMock(side_effect=RuntimeError("clio down"))
    with patch.object(guardrails, "put_item", put):
        doc = asyncio.run(
            guardrails.record_agent_run(
                "code-analyst",
                "completeautomate",
                focus="Personal portfolio",
                skills=[
                    _skill(
                        "Leak",
                        "profile",
                        scope_id="vimalmenon",
                        profile_id="vimalmenon",
                    )
                ],
                known_profile_focuses={
                    "completeautomate": ["Marketing growth"],
                    "vimalmenon": ["Personal portfolio"],
                },
                expected_profile="admin",
                persist=True,
            )
        )
    assert doc["mismatch"] is True
    assert doc["mismatch_reasons"] == [
        "profile_mismatch",
        "cross_profile_focus",
        "cross_profile_skill",
    ]
    assert doc["cross_profile_leakage"] is True
    assert doc["recorded"] is False
    assert "guardrails: failed to record code-analyst audit" in caplog.text


def test_record_agent_run_validates_agent_and_resolves_context(monkeypatch):
    with pytest.raises(ValueError, match="agent_id"):
        asyncio.run(guardrails.record_agent_run("", "admin", persist=False))
    monkeypatch.setattr(
        guardrails.scope_profiles,
        "get_active_profile_focus",
        AsyncMock(
            return_value={
                "profile": "vimalmenon",
                "label": "Vimal Menon",
                "focus": "Portfolio growth",
                "focus_feature": "SEO",
            }
        ),
    )
    monkeypatch.setattr(
        guardrails.agent_skills,
        "resolve_skills",
        AsyncMock(return_value={"skills": [], "kill_switch": {}, "disabled_by": None}),
    )
    doc = asyncio.run(guardrails.record_agent_run("oracle", "", persist=False))
    assert doc["profile"] == "vimalmenon"
    assert doc["focus"] == "Portfolio growth"
    assert doc["focus_feature"] == "SEO"
    assert doc["focus_source"] == "profile"
    assert doc["mismatch"] is False


def test_record_agent_run_missing_focus_and_expected_profile_mismatch():
    doc = asyncio.run(
        guardrails.record_agent_run(
            "product-owner",
            "completeautomate",
            focus="",
            expected_profile="vimalmenon",
            skills_resolved={"skills": [], "kill_switch": {}, "disabled_by": None},
            persist=False,
        )
    )
    assert doc["mismatch"] is True
    assert doc["missing_focus"] is True
    assert doc["mismatch_reasons"] == ["profile_mismatch", "missing_focus"]


def test_capture_agent_run_timeout_and_error_are_fail_soft(monkeypatch):
    async def blocked(*_args, **_kwargs):
        await asyncio.Event().wait()

    warn = MagicMock()
    monkeypatch.setattr(guardrails, "capture_agent_run", _REAL_CAPTURE)
    monkeypatch.setattr(guardrails, "record_agent_run", blocked)
    monkeypatch.setattr(guardrails, "CAPTURE_TIMEOUT", 0.01)
    monkeypatch.setattr(guardrails.logger, "warning", warn)
    assert asyncio.run(guardrails.capture_agent_run("oracle", "admin")) is None
    assert warn.call_count == 1
    assert warn.call_args.args[0].startswith("guardrails: could not capture")
    assert warn.call_args.args[1:3] == ("oracle", "admin")


def test_list_run_audits_filters_sorts_limits_and_errors():
    rows = [
        {
            "id": "b",
            "agent_id": "oracle",
            "profile": "admin",
            "mismatch": False,
            "recorded_at": "2026-12-22T10:00:00Z",
        },
        {
            "id": "a",
            "agent_id": "oracle",
            "profile": "admin",
            "mismatch": True,
            "recorded_at": "2026-12-22T10:00:00Z",
        },
        {
            "id": "c",
            "agent_id": "product-owner",
            "profile": "admin",
            "mismatch": True,
            "recorded_at": "2026-12-23T10:00:00Z",
        },
        "invalid",
    ]
    query = AsyncMock(return_value=rows)
    with patch.object(guardrails, "query_items", query):
        items = asyncio.run(
            guardrails.list_run_audits(agent_id=" ORACLE ", profile_id="admin", limit=5)
        )
    assert [item["id"] for item in items] == ["a", "b"]
    query.assert_awaited_once_with("agent-run-audit", strict=True)
    with patch.object(guardrails, "query_items", AsyncMock(return_value=rows)):
        mismatched = asyncio.run(guardrails.list_run_audits(mismatch=True))
    assert [item["id"] for item in mismatched] == ["c", "a"]
    with pytest.raises(ValueError, match="limit"):
        asyncio.run(guardrails.list_run_audits(limit=0))
    with patch.object(
        guardrails, "query_items", AsyncMock(side_effect=RuntimeError("down"))
    ):
        with pytest.raises(UpstreamError, match="could not read agent run audit"):
            asyncio.run(guardrails.list_run_audits())


def test_build_guardrail_report_metrics_alerts_and_kill_switch():
    profiles = [
        {
            "name": "completeautomate",
            "label": "Complete Automate",
            "focus": "Marketing growth",
            "focus_feature": "SEO",
        },
        {"name": "admin", "label": "Admin", "in_scope": ["focus:Platform"]},
        {"name": "vimalmenon", "label": "Vimal Menon"},
        {"name": "orphan", "label": "Orphan"},
    ]
    focus_lookup = AsyncMock(
        side_effect=lambda profile: (
            {"active": "Portfolio growth", "features": {"Portfolio growth": "SEO"}}
            if profile == "vimalmenon"
            else {}
        )
    )
    runs = [
        {
            "id": "oracle:r1",
            "agent_id": "oracle",
            "profile": "completeautomate",
            "skills": [{"scope": "profile_role"}, {"scope": "role"}],
            "mismatch": False,
            "mismatch_reasons": [],
            "cross_profile_leakage": False,
            "recorded_at": "2026-12-22T10:00:00Z",
        },
        {
            "id": "code-analyst:r2",
            "agent_id": "code-analyst",
            "profile": "completeautomate",
            "skills": [{"scope": "shared"}],
            "mismatch": True,
            "mismatch_reasons": ["cross_profile_focus"],
            "cross_profile_leakage": True,
            "recorded_at": "2026-12-22T11:00:00Z",
        },
        {
            "id": "product-owner:r3",
            "agent_id": "product-owner",
            "profile": "vimalmenon",
            "skills": [{"scope": "profile"}],
            "mismatch": True,
            "mismatch_reasons": ["missing_focus"],
            "cross_profile_leakage": False,
            "recorded_at": "2026-12-22T09:00:00Z",
        },
    ]
    kill = {
        "global": False,
        "roles": ["product-owner"],
        "profiles": ["vimalmenon"],
        "profile_roles": [],
        "reason": "maintenance",
    }
    with patch.object(guardrails.focus_areas, "list_focus_areas", focus_lookup):
        report = asyncio.run(
            guardrails.build_guardrail_report(
                profiles=profiles,
                runs=runs,
                kill_switch=kill,
                now="2026-12-22T12:00:00Z",
            )
        )
    statuses = {row["profile"]: row for row in report["profiles"]}
    assert statuses["completeautomate"]["focus"] == "Marketing growth"
    assert statuses["admin"]["focus"] == "Platform"
    assert statuses["vimalmenon"]["focus"] == "Portfolio growth"
    assert statuses["vimalmenon"]["source"] == "focus_area"
    assert statuses["vimalmenon"]["focus_feature"] == "SEO"
    assert statuses["orphan"]["missing_focus"] is True
    assert [alert["kind"] for alert in report["alerts"]] == [
        "cross_profile_leakage",
        "missing_focus",
    ]
    leak, missing = report["alerts"]
    assert leak["profile"] == "completeautomate"
    assert leak["severity"] == "critical"
    assert leak["run_ids"] == ["code-analyst:r2"]
    assert leak["reasons"] == ["cross_profile_focus"]
    assert missing["profile"] == "orphan" and missing["severity"] == "warning"
    metrics = report["metrics"]
    assert metrics["runs_per_profile"] == {
        "completeautomate": 2,
        "vimalmenon": 1,
    }
    assert metrics["focus_inheritance_mismatches"] == 2
    assert metrics["mismatches_by_profile"] == {
        "completeautomate": 1,
        "vimalmenon": 1,
    }
    assert metrics["mismatches_by_reason"] == {
        "cross_profile_focus": 1,
        "missing_focus": 1,
    }
    assert metrics["skills_injected_per_scope"] == {
        "profile": 1,
        "profile_role": 1,
        "role": 1,
        "shared": 1,
    }
    assert metrics["kill_switch"]["disabled"] is True
    assert metrics["kill_switch"]["state"]["global"] == 0
    assert metrics["kill_switch"]["state"]["role:product-owner"] == 1
    assert metrics["kill_switch"]["state"]["profile:vimalmenon"] == 1
    assert [run["id"] for run in report["recent_runs"]] == [
        "code-analyst:r2",
        "oracle:r1",
        "product-owner:r3",
    ]
    assert report["warnings"] == []
    assert report["checked_at"] == "2026-12-22T12:00:00Z"
    text = generate_latest().decode()
    assert "hestia_profile_focus_missing" in text
    assert "hestia_profile_guardrail_alerts" in text


def test_build_guardrail_report_loads_fail_soft(monkeypatch):
    monkeypatch.setattr(
        guardrails.scope_profiles,
        "list_profiles",
        AsyncMock(side_effect=RuntimeError("profiles down")),
    )
    monkeypatch.setattr(
        guardrails,
        "list_run_audits",
        AsyncMock(side_effect=RuntimeError("runs down")),
    )
    monkeypatch.setattr(
        guardrails.agent_skills,
        "get_skill_kill_switch",
        AsyncMock(side_effect=RuntimeError("kill down")),
    )
    report = asyncio.run(guardrails.build_guardrail_report())
    assert report["profiles"] == []
    assert report["alerts"] == []
    assert report["warnings"] == [
        "profiles unavailable",
        "runs unavailable",
        "kill_switch unavailable",
    ]
    assert report["metrics"]["kill_switch"]["disabled"] is False


def test_emit_guardrail_alerts_and_check_wrapper(monkeypatch, caplog):
    report = {
        "alerts": [
            {
                "kind": "missing_focus",
                "profile": "orphan",
                "severity": "warning",
                "message": "Profile 'orphan' has no focus set.",
            },
            {
                "kind": "cross_profile_leakage",
                "profile": "completeautomate",
                "severity": "critical",
                "message": "Leak.",
            },
        ]
    }
    send = AsyncMock(side_effect=[None, RuntimeError("push down")])
    monkeypatch.setattr(guardrails, "send_notification", send)
    result = asyncio.run(guardrails.emit_guardrail_alerts(report))
    assert result == {
        "pushed": 1,
        "failed": 1,
        "errors": ["completeautomate"],
    }
    assert "guardrails: alert push failed" in caplog.text
    assert send.await_count == 2

    build = AsyncMock(return_value=report)
    emit = AsyncMock(return_value={"pushed": 2, "failed": 0, "errors": []})
    monkeypatch.setattr(guardrails, "build_guardrail_report", build)
    monkeypatch.setattr(guardrails, "emit_guardrail_alerts", emit)
    checked = asyncio.run(guardrails.check_profile_guardrails(notify=True))
    assert checked["notifications"]["pushed"] == 2


def test_routes_guardrails_and_agent_runs(client, admin_headers, monkeypatch):
    report = {
        "profiles": [],
        "metrics": {},
        "alerts": [],
        "recent_runs": [],
        "warnings": [],
        "checked_at": "2026-12-22T12:00:00Z",
    }
    run = {
        "id": "oracle:r1",
        "agent_id": "oracle",
        "profile": "completeautomate",
        "focus": "Marketing",
        "mismatch": False,
    }
    build = AsyncMock(return_value=report)
    list_runs = AsyncMock(return_value=[run])
    monkeypatch.setattr("src.main.build_guardrail_report", build)
    monkeypatch.setattr("src.main.list_run_audits", list_runs)
    response = client.get("/api/v1/profile-guardrails", headers=admin_headers)
    assert response.status_code == 200
    assert response.json()["checked_at"] == "2026-12-22T12:00:00Z"
    build.assert_awaited_once()

    response = client.get(
        "/api/v1/agent-runs",
        headers=admin_headers,
        params={"agent_id": "oracle", "profile_id": "completeautomate", "limit": 10},
    )
    assert response.status_code == 200
    assert response.json()["items"][0]["id"] == "oracle:r1"
    list_runs.assert_awaited_once_with(
        agent_id="oracle", profile_id="completeautomate", mismatch=None, limit=10
    )
    assert (
        client.get(
            "/api/v1/agent-runs", headers=admin_headers, params={"limit": 201}
        ).status_code
        == 422
    )

    build.side_effect = UpstreamError("down")
    assert (
        client.get("/api/v1/profile-guardrails", headers=admin_headers).status_code
        == 502
    )
    list_runs.side_effect = ValueError("bad")
    assert client.get("/api/v1/agent-runs", headers=admin_headers).status_code == 400
    list_runs.side_effect = UpstreamError("down")
    assert client.get("/api/v1/agent-runs", headers=admin_headers).status_code == 502


def test_guardrail_routes_require_admin(client, non_admin_headers):
    assert (
        client.get("/api/v1/profile-guardrails", headers=non_admin_headers).status_code
        == 403
    )
    assert (
        client.get("/api/v1/agent-runs", headers=non_admin_headers).status_code == 403
    )


def test_oracle_focus_hook_records_inherited_focus():
    capture = AsyncMock(return_value=None)
    with (
        patch("oracle.list_guidelines", new=AsyncMock(return_value=[])),
        patch("oracle.list_decisions", new=AsyncMock(return_value=[])),
        patch(
            "oracle._get_focus_state",
            new=AsyncMock(return_value={"focused": [], "defocused": []}),
        ),
        patch(
            "oracle.get_active_profile", new=AsyncMock(return_value="completeautomate")
        ),
        patch(
            "oracle.get_active_focus_area",
            new=AsyncMock(return_value="Marketing growth"),
        ),
        patch("oracle.get_backlog", new=AsyncMock(return_value=[])),
        patch(
            "oracle.rollup_story_features",
            new=AsyncMock(side_effect=RuntimeError("no rollup")),
        ),
        patch.object(guardrails, "capture_agent_run", capture),
    ):
        result = asyncio.run(oracle.oracle_focus())
    assert result["active_profile"] == "completeautomate"
    capture.assert_awaited_once_with(
        "oracle",
        "completeautomate",
        focus="Marketing growth",
        focus_source="profile",
        run_id=None,
    )


def test_po_hook_records_profile_focus_on_empty_pick():
    capture = AsyncMock(return_value=None)
    context = {
        "profile": "vimalmenon",
        "exists": True,
        "focus": "Portfolio growth",
        "focus_feature": "SEO",
        "in_scope": [],
        "out_of_scope": [],
    }
    with (
        patch(
            "po._active_profile_context_fail_soft", new=AsyncMock(return_value=context)
        ),
        patch("po.get_backlog", new=AsyncMock(return_value=[])),
        patch("po._load_story_features_fail_soft", new=AsyncMock(return_value={})),
        patch("po._active_profile_feature_set", new=AsyncMock(return_value=set())),
        patch.object(guardrails, "capture_agent_run", capture),
    ):
        result = asyncio.run(po.suggest_next())
    assert result["total_available"] == 0
    capture.assert_awaited_once_with(
        "product-owner",
        "vimalmenon",
        focus="Portfolio growth",
        focus_feature="SEO",
        focus_source="profile",
    )


def test_apollo_hook_records_profile_focus_and_expected_story_profile():
    capture = AsyncMock(return_value=None)
    context = {
        "profile": "admin",
        "label": "Admin",
        "focus": "Platform growth",
        "focus_feature": "Admin",
        "repos": ("web", "micro-army"),
        "app_paths": ("web/apps/admin/src",),
        "conventions": (),
        "primary_repo": "web",
    }
    with (
        patch(
            "code_analysis.issue_client.get_issue",
            new=AsyncMock(
                return_value={
                    "title": "[completeautomate] Other profile story",
                    "description": "d",
                    "labels": [],
                }
            ),
        ),
        patch(
            "code_analysis._active_code_context", new=AsyncMock(return_value=context)
        ),
        patch.object(guardrails, "capture_agent_run", capture),
    ):
        result = asyncio.run(code_analysis.analyze_story("COM-1"))
    assert result["profile_mismatch"] is True
    capture.assert_awaited_once_with(
        "code-analyst",
        "admin",
        focus="Platform growth",
        focus_feature="Admin",
        focus_source="profile",
        expected_profile="completeautomate",
    )
