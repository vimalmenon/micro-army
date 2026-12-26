import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, patch

import dispatch
import httpx
import registry
from cron_validation import validate_cron_expr, validate_target, validate_timezone

NAME = "scope-allocation-proposal"
COMMAND = "scope_allocation_proposal"
PATH = "/api/v1/internal/scope-allocation-proposal"
BASE_URL = "http://hestia.example/"
HK = "Asia/Hong_Kong"


def test_scope_allocation_proposal_seed() -> None:
    proposal_jobs = [job for job in registry.SEED_JOBS if job["name"] == NAME]
    assert len(registry.SEED_JOBS) == 24
    assert proposal_jobs == [
        {
            "name": NAME,
            "cron_expr": "0 5 * * *",
            "timezone": HK,
            "enabled": True,
            "target_type": "service_command",
            "target": COMMAND,
            "reporting_medium": "none",
            "reporting_target": None,
            "last_run_at": None,
            "last_status": None,
            "last_duration_ms": None,
        }
    ]
    assert proposal_jobs[0]["enabled"] is True
    assert {
        job["name"]: (job["cron_expr"], job["timezone"])
        for job in registry.SEED_JOBS
        if job["name"] != NAME
    } == {
        "story-classifier": ("0 */12 * * *", HK),
        "scope-drift": ("0 6 * * *", HK),
        "scope-profile-health": ("30 6 * * *", HK),
        "backlog-cleanup": ("30 */6 * * *", HK),
        "grooming-pass": ("*/25 * * * *", HK),
        "mnemosyne-backup": ("0 3 * * *", HK),
        "mnemosyne-restore-check": ("0 4 * * 0", HK),
        "oracle-parameter-review": ("0 3 * * *", HK),
        "code-analysis-sweep": ("0 * * * *", HK),
        "qa-feature-scan": ("30 4 * * *", HK),
        "dependency-map-drift": ("0 7 * * *", HK),
        "site-review-home": ("0 6 * * 1", HK),
        "site-review-vimalmenon": ("0 6 * * 1", HK),
        "suggest-next-refresh": ("15 * * * *", HK),
        "ux-story-generator": ("0 */3 * * *", HK),
        "daily-digest": ("0 4 * * *", "UTC"),
        "agent-self-improvement-daily": ("0 2 * * *", HK),
        "agent-self-improvement-alerts": ("30 * * * *", HK),
        "health-alert-check": ("*/15 * * * *", HK),
        "story-finisher": ("*/15 * * * *", HK),
        "ai-po-digest": ("30 8 * * *", HK),
        "weight-check-reminder": ("15 6 * * 1", HK),
        "weekly-backup-check": ("0 10 * * 6", HK),
    }


def test_scope_allocation_proposal_validation() -> None:
    assert validate_cron_expr("0 5 * * *") is None
    assert validate_timezone(HK) is None
    assert validate_target("service_command", COMMAND) is None


def test_scope_allocation_proposal_resolves_and_dispatches(monkeypatch) -> None:
    monkeypatch.setattr(dispatch.settings, "hestia_svc_url", BASE_URL)
    monkeypatch.setattr(dispatch.settings, "hestia_api_key", "secret")
    url = f"{dispatch.settings.hestia_svc_url.rstrip('/')}{PATH}"
    headers = {"X-API-Key": "secret"}
    assert dispatch.resolve_target("service_command", COMMAND) == ("POST", url, headers)

    job = next(job for job in registry.SEED_JOBS if job["name"] == NAME)
    request = AsyncMock(return_value=httpx.Response(200, json={"proposals": []}))
    with patch("dispatch.httpx.AsyncClient") as client:
        client.return_value.__aenter__.return_value.request = request
        result = asyncio.run(dispatch.run_dispatch(job))

    request.assert_awaited_once_with("POST", url, headers=headers)
    assert result["status"] == "success"


def test_scope_allocation_proposal_seeding_is_idempotent(monkeypatch) -> None:
    stored = {job["name"]: job for job in registry.SEED_JOBS if job["name"] != NAME}
    get_item = AsyncMock(side_effect=lambda app, name: stored.get(name))
    put_item = AsyncMock()
    monkeypatch.setattr(registry, "get_item", get_item)
    monkeypatch.setattr(registry, "put_item", put_item)

    assert asyncio.run(registry.seed_registry()) == [NAME]
    put_item.assert_awaited_once()
    assert put_item.await_args.args == (registry.APP, NAME)
    stored[NAME] = put_item.await_args.kwargs

    assert asyncio.run(registry.seed_registry()) == []
    put_item.assert_awaited_once()


def test_scope_allocation_proposal_readme_schedule() -> None:
    readme = Path(__file__).resolve().parents[1] / "README.md"
    row = f"| `{NAME}` | `0 5 * * *` | `{HK}` | `none` |"
    assert row in readme.read_text(encoding="utf-8").splitlines()
