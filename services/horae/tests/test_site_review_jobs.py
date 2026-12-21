import asyncio
from functools import partial
from pathlib import Path
from unittest.mock import AsyncMock

import dispatch
import httpx
import pytest
import registry
from cron_validation import validate_cron_expr, validate_target, validate_timezone

REVIEWS = (
    ("site-review-home", "site_review_home", "home.completeautomate.com"),
    ("site-review-vimalmenon", "site_review_vimalmenon", "vimalmenon.com"),
)
NAMES = [name for name, _, _ in REVIEWS]
CRON = "0 6 * * 1"
HK = "Asia/Hong_Kong"


def test_site_review_seeds() -> None:
    jobs = [
        job
        for job in registry.SEED_JOBS
        if job["name"].startswith("site-review-")
        or job["target"].startswith("site_review_")
    ]
    assert jobs == [
        {
            "name": name,
            "cron_expr": CRON,
            "timezone": HK,
            "enabled": True,
            "target_type": "service_command",
            "target": command,
            "reporting_medium": "none",
            "reporting_target": None,
            "last_run_at": None,
            "last_status": None,
            "last_duration_ms": None,
        }
        for name, command, _ in REVIEWS
    ]
    assert all(job["enabled"] is True for job in jobs)


def test_site_review_validation() -> None:
    assert validate_cron_expr(CRON) is None
    assert validate_timezone(HK) is None
    for _, command, _ in REVIEWS:
        assert validate_target("service_command", command) is None
    assert validate_target("service_command", "site_review_unknown")


@pytest.mark.parametrize("cron", ["61 6 * * 1", "not a cron", "0 6 * *"])
def test_site_review_rejects_invalid_cron(cron) -> None:
    assert validate_cron_expr(cron)


@pytest.mark.parametrize("name,command,site", REVIEWS)
def test_site_review_resolves_and_dispatches(monkeypatch, name, command, site) -> None:
    base_url = "http://hestia.microservices.svc.cluster.local:8000"
    monkeypatch.setattr(dispatch.settings, "hestia_svc_url", base_url)
    monkeypatch.setattr(dispatch.settings, "hestia_api_key", "secret")
    url = f"{base_url}/api/v1/internal/{name}"
    headers = {"X-API-Key": "secret"}
    assert dispatch.resolve_target("service_command", command) == ("POST", url, headers)

    job = next(job for job in registry.SEED_JOBS if job["name"] == name)
    body = {"site": site, "created": 2}
    requests: list[httpx.Request] = []

    def handle_request(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=body)

    monkeypatch.setattr(
        dispatch.httpx,
        "AsyncClient",
        partial(httpx.AsyncClient, transport=httpx.MockTransport(handle_request)),
    )
    result = asyncio.run(dispatch.run_dispatch(job))

    (request,) = requests
    assert request.method == "POST"
    assert str(request.url) == url
    assert request.headers.get_list("X-API-Key") == ["secret"]
    assert request.content == b""
    assert result["status"] == "success"
    assert result["body"] == body


def test_site_review_readme_schedule() -> None:
    readme = Path(__file__).resolve().parents[1] / "README.md"
    rows = [
        line
        for line in readme.read_text(encoding="utf-8").splitlines()
        if line.startswith("| `site-review-")
    ]
    assert rows == [f"| `{name}` | `{CRON}` | `{HK}` | `none` |" for name in NAMES]


def test_site_review_seeding_is_idempotent(monkeypatch) -> None:
    stored = {
        job["name"]: job for job in registry.SEED_JOBS if job["name"] not in NAMES
    }
    get_item = AsyncMock(side_effect=lambda app, name: stored.get(name))
    put_item = AsyncMock()
    monkeypatch.setattr(registry, "get_item", get_item)
    monkeypatch.setattr(registry, "put_item", put_item)

    assert asyncio.run(registry.seed_registry()) == NAMES
    assert [call.args for call in put_item.await_args_list] == [
        (registry.APP, name) for name in NAMES
    ]
    stored.update((call.args[1], call.kwargs) for call in put_item.await_args_list)

    assert asyncio.run(registry.seed_registry()) == []
    assert put_item.await_count == 2
