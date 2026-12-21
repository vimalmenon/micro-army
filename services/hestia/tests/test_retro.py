"""Scaffold tests for the daily retro module (COM-2242)."""

import asyncio
from collections.abc import Callable
from datetime import date, datetime
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
import retro
from config import settings
from fastapi import HTTPException
from fastapi.testclient import TestClient
from src import main

RETRO_DAILY_PATH = "/internal/retro/daily"
CLIO_STORY_APP = "story"
CLIO_CREATED_AT = "2026-12-17T09:00:00+00:00"
CLIO_UPDATED_AT = "2026-12-18T09:00:00+00:00"


def build_clio_issue(
    identifier: str = "COM-1",
    *,
    app: str = CLIO_STORY_APP,
    created_at: str = CLIO_CREATED_AT,
    updated_at: str = CLIO_UPDATED_AT,
    **overrides: Any,
) -> dict[str, Any]:
    """Build a Clio-shaped issue with app, id/identifier, and ISO timestamps.

    Overrides merge on top of the snake_case defaults, including created_at
    and updated_at via keyword arguments.
    """
    issue: dict[str, Any] = {
        "app": app,
        "id": identifier,
        "identifier": identifier,
        "title": f"Story {identifier}",
        "state": "Grooming",
        "priority": 2,
        "labels": [],
        "created_at": created_at,
        "updated_at": updated_at,
    }
    issue.update(overrides)
    return issue


def build_clio_issues(
    identifiers: list[str] | tuple[str, ...] = ("COM-1", "COM-2"),
    **overrides: Any,
) -> list[dict[str, Any]]:
    return [build_clio_issue(identifier, **overrides) for identifier in identifiers]


@pytest.fixture
def clio_issue_factory() -> Callable[..., dict[str, Any]]:
    return build_clio_issue


@pytest.fixture
def clio_issue() -> dict[str, Any]:
    return build_clio_issue("COM-1")


@pytest.fixture
def clio_issues() -> list[dict[str, Any]]:
    return build_clio_issues(("COM-1", "COM-2", "COM-3"))


@pytest.fixture(autouse=True)
def isolate_hestia_api_key(monkeypatch):
    """Isolate both configured Hestia keys per test."""
    monkeypatch.delenv("HESTIA_API_KEY", raising=False)
    monkeypatch.setattr(settings, "api_key", "")


def test_retro_module_exposes_entry_point():
    assert callable(retro.build_retro_report)
    assert callable(retro.run_retro_daily)
    assert issubclass(retro.RetroAuthError, PermissionError)


@pytest.mark.parametrize(
    ("expected_key", "api_key"),
    [
        pytest.param(None, None, id="both-missing"),
        pytest.param("expected-key", None, id="provided-key-missing"),
        pytest.param(None, "expected-key", id="environment-key-missing"),
    ],
)
def test_run_retro_daily_raises_when_api_key_missing(
    monkeypatch, expected_key, api_key
):
    if expected_key is not None:
        monkeypatch.setenv("HESTIA_API_KEY", expected_key)
    fetch_issues = AsyncMock()
    fetch_history = AsyncMock()
    fetch_comments = AsyncMock()

    with pytest.raises(retro.RetroAuthError, match="HESTIA_API_KEY"):
        asyncio.run(
            retro.run_retro_daily(
                api_key=api_key,
                fetch_issues=fetch_issues,
                fetch_history=fetch_history,
                fetch_comments=fetch_comments,
            )
        )

    fetch_issues.assert_not_awaited()
    fetch_history.assert_not_awaited()
    fetch_comments.assert_not_awaited()


@pytest.mark.parametrize("api_key", ["wrong-key", "wrong-\u00e9"])
def test_run_retro_daily_raises_when_api_key_invalid(monkeypatch, api_key):
    monkeypatch.setenv("HESTIA_API_KEY", "expected-key")
    fetch_issues = AsyncMock()

    with pytest.raises(retro.RetroAuthError, match="HESTIA_API_KEY"):
        asyncio.run(retro.run_retro_daily(api_key=api_key, fetch_issues=fetch_issues))

    fetch_issues.assert_not_awaited()


def test_run_retro_daily_with_valid_api_key_awaits_fetchers_and_returns_no_data(
    monkeypatch,
):
    monkeypatch.setenv("HESTIA_API_KEY", "expected-key")
    fetch_issues = AsyncMock(return_value=[])
    fetch_history = AsyncMock(return_value=[])
    fetch_comments = AsyncMock(return_value=[])

    result = asyncio.run(
        retro.run_retro_daily(
            api_key="expected-key",
            day="2026-12-18",
            fetch_issues=fetch_issues,
            fetch_history=fetch_history,
            fetch_comments=fetch_comments,
        )
    )

    fetch_issues.assert_awaited_once()
    fetch_history.assert_awaited_once()
    fetch_comments.assert_awaited_once()
    assert result["day"] == "2026-12-18"
    assert result["line"] == "no data"
    assert result["went_well"] == result["went_wrong"] == []


def test_run_retro_daily_accepts_settings_api_key(monkeypatch):
    monkeypatch.setattr(settings, "api_key", "svc-key")
    result = asyncio.run(
        retro.run_retro_daily(
            api_key="svc-key",
            fetch_issues=AsyncMock(return_value=[]),
            fetch_history=AsyncMock(return_value=[]),
            fetch_comments=AsyncMock(return_value=[]),
        )
    )
    assert result["day"] == date.today().isoformat()


@pytest.mark.parametrize("changed", [True, False])
def test_run_retro_daily_scopes_default_fetchers(monkeypatch, changed):
    monkeypatch.setenv("HESTIA_API_KEY", "expected-key")
    day = "2026-12-18"
    issues = [
        {"identifier": "COM-1", "started_at": day if changed else "2026-12-17"},
        {"identifier": "COM-2", "created_at": "2026-12-17"},
    ]
    with (
        patch.object(
            retro.mnemosyne_client, "get_backlog", AsyncMock(return_value=issues)
        ) as backlog,
        patch.object(
            retro.mnemosyne_client, "get_issue_history", AsyncMock(return_value=[])
        ) as history,
        patch.object(
            retro.mnemosyne_client, "get_issue_comments", AsyncMock(return_value=[])
        ) as comments,
    ):
        asyncio.run(retro.run_retro_daily(api_key="expected-key", day=day))

    backlog.assert_awaited_once_with()
    if changed:
        history.assert_awaited_once_with(identifiers=["COM-1"])
        comments.assert_awaited_once_with(identifiers=["COM-1"])
    else:
        history.assert_not_awaited()
        comments.assert_not_awaited()


def test_issues_changed_on_includes_only_matching_lifecycle_and_qa_dates():
    day = date(2026, 12, 18)
    issues = [
        {"identifier": "COM-1", "grooming_completed_at": "2026-12-18T10:00:00Z"},
        {"identifier": "COM-2", "completed_at": "2026-12-18"},
        {"identifier": "COM-3", "qa_reviewed_at": day},
        {"identifier": "COM-4", "completed_at": "2026-12-17"},
        {"identifier": "COM-5", "grooming_completed_at": "invalid"},
        {"identifier": "COM-6", "qa_reviewed_at": None},
    ]

    assert retro.issues_changed_on(issues, day) == ["COM-1", "COM-2", "COM-3"]
    assert retro.issues_changed_on(issues, "invalid") == []


def test_build_retro_report_counts_qa_and_rework_without_synthetic_bullets():
    day = "2026-12-18"
    issues = [
        {
            "identifier": "COM-1",
            "title": "Ship retro",
            "qa_verdict": "pass",
            "qa_reviewer": "analyst",
            "qa_evidence": "https://example.com/qa",
            "qa_reviewed_at": day,
        },
        {
            "identifier": "COM-2",
            "qa_verdict": "fail",
            "qa_reviewed_at": day,
            "qa_findings": "Missing evidence. " + "x" * 200,
        },
        {"identifier": "COM-3", "qa_verdict": "fail", "qa_reviewed_at": day},
        {"identifier": "COM-4", "qa_verdict": "pass", "qa_reviewed_at": "2026-12-17"},
    ]
    history = [
        {
            "issue_id": "COM-2",
            "field": "state",
            "old_value": "In Review",
            "new_value": "In Progress",
            "at": f"{day}T10:00:00Z",
        }
    ]
    timestamps = [{"identifier": "COM-5", "qa_verdict": "pass", "qa_reviewed_at": day}]

    report = retro.build_retro_report(issues, history, day=day, timestamps=timestamps)

    assert report["went_well"] == []
    assert report["went_wrong"] == ["COM-2: Missing evidence. " + "x" * 200]
    assert report["rework"] == 1
    assert (report["qa_pass"], report["qa_fail"]) == (2, 2)
    assert [
        (entry["identifier"], entry["reviewer_present"], entry["evidence_present"])
        for entry in report["qa_results"]
    ] == [
        ("COM-1", True, True),
        ("COM-2", False, False),
        ("COM-3", False, False),
        ("COM-5", False, False),
    ]


@pytest.fixture
def retro_api_key(monkeypatch):
    key = "internal-secret"
    monkeypatch.setattr(settings, "api_key", key)
    monkeypatch.setenv("HESTIA_API_KEY", key)
    return key


@pytest.mark.parametrize("created_id", ["retro-2026-12-18", "stored-retro-2026-12-18"])
def test_persist_retro_story_puts_payload_by_app_and_id_and_logs_creation(created_id):
    payload = {
        "title": "Retro \u2014 2026-12-18",
        "labels": ["retro:daily"],
        "description": "metrics",
        "created_at": "2026-12-18T00:00:00+00:00",
        "updated_at": "2026-12-18T00:00:00+00:00",
    }
    created = {"id": created_id, **payload}
    with (
        patch.object(
            main.clio_client, "put_item", new=AsyncMock(return_value=created)
        ) as put,
        patch.object(main.logger, "info") as info,
    ):
        identifier = asyncio.run(
            main.persist_retro_story("retro", "retro-2026-12-18", payload)
        )

    assert identifier == created_id
    put.assert_awaited_once_with("retro", "retro-2026-12-18", **payload)
    info.assert_called_once_with(
        "created daily retro story %s in app %s", created_id, "retro"
    )


def test_persist_retro_story_falls_back_to_requested_id_when_response_missing_id():
    payload = {"title": "x"}
    requested_id = "retro-2026-12-18"
    with (
        patch.object(
            main.clio_client, "put_item", new=AsyncMock(return_value={})
        ) as put,
        patch.object(main.logger, "info") as info,
    ):
        identifier = asyncio.run(
            main.persist_retro_story("retro", requested_id, payload)
        )

    assert identifier == requested_id
    put.assert_awaited_once_with("retro", requested_id, **payload)
    info.assert_called_once_with(
        "created daily retro story %s in app %s", requested_id, "retro"
    )


def test_persist_retro_story_propagates_put_item_errors():
    with (
        patch.object(
            main.clio_client,
            "put_item",
            new=AsyncMock(side_effect=RuntimeError("clio down")),
        ),
        patch.object(main.logger, "info") as info,
    ):
        with pytest.raises(RuntimeError, match="clio down"):
            asyncio.run(
                main.persist_retro_story("retro", "retro-2026-12-18", {"title": "x"})
            )

    info.assert_not_called()


def test_retro_daily_route_registered_post_only(app):
    (route,) = [route for route in app.routes if route.path == RETRO_DAILY_PATH]
    assert route.methods == {"POST"}
    assert route.tags == ["internal"]
    assert not any(route.path == "/api/v1/internal/retro/daily" for route in app.routes)


def test_retro_daily_requires_api_key_returns_401_missing_and_invalid(
    client: TestClient, retro_api_key
):
    with patch("src.main.retro.run_retro_daily", new=AsyncMock()) as run:
        assert client.post(RETRO_DAILY_PATH).status_code == 401
        assert (
            client.post(RETRO_DAILY_PATH, headers={"X-API-Key": "wrong"}).status_code
            == 401
        )
        assert (
            client.post(
                RETRO_DAILY_PATH, headers={"HESTIA_API_KEY": "wrong"}
            ).status_code
            == 401
        )
    run.assert_not_awaited()


def test_require_retro_daily_auth_raises_http_exception_with_pytest_raises(
    retro_api_key,
):
    from src.main import require_retro_daily_auth

    with pytest.raises(HTTPException) as missing:
        asyncio.run(require_retro_daily_auth(x_api_key=None, hestia_api_key=None))
    assert missing.value.status_code == 401

    with pytest.raises(HTTPException) as invalid:
        asyncio.run(require_retro_daily_auth(x_api_key="wrong", hestia_api_key=None))
    assert invalid.value.status_code == 401

    assert (
        asyncio.run(
            require_retro_daily_auth(x_api_key=retro_api_key, hestia_api_key=None)
        )
        is None
    )


@pytest.mark.parametrize("header", ["X-API-Key", "HESTIA_API_KEY"])
def test_retro_daily_valid_key_awaits_runner_and_returns_result(
    client: TestClient, retro_api_key, header
):
    result = {"day": "2026-12-18", "line": "no data"}
    story = {"action": "created", "identifier": "COM-1"}
    with (
        patch(
            "src.main.retro.run_retro_daily", new=AsyncMock(return_value=result)
        ) as run,
        patch.object(
            main, "create_daily_retro_story", AsyncMock(return_value=story)
        ) as create,
    ):
        response = client.post(RETRO_DAILY_PATH, headers={header: retro_api_key})
    assert response.status_code == 200
    assert response.json() == {**result, "story": story}
    run.assert_awaited_once_with(api_key=retro_api_key)
    create.assert_awaited_once_with(day=date(2026, 12, 18), report=result)


def test_retro_daily_runner_failure_returns_502(client: TestClient, retro_api_key):
    with patch(
        "src.main.retro.run_retro_daily",
        new=AsyncMock(side_effect=RuntimeError("boom")),
    ):
        response = client.post(RETRO_DAILY_PATH, headers={"X-API-Key": retro_api_key})
    assert response.status_code == 502
    assert response.json() == {"detail": "boom"}


def test_build_clio_issue_helper_includes_clio_required_fields_and_iso_timestamps():
    issue = build_clio_issue("COM-42", state="In Review", priority=1)

    assert issue["app"] == "story"
    assert issue["id"] == issue["identifier"] == "COM-42"
    assert issue["created_at"] == CLIO_CREATED_AT
    assert issue["updated_at"] == CLIO_UPDATED_AT
    assert datetime.fromisoformat(issue["created_at"]).utcoffset() is not None
    assert datetime.fromisoformat(issue["updated_at"]).utcoffset() is not None
    assert issue["state"] == "In Review"
    assert issue["priority"] == 1
    assert all(
        key == key.lower() and "-" not in key and " " not in key for key in issue
    )
    assert issue["labels"] == []


def test_clio_issue_fixtures_return_reusable_clio_shaped_issues(
    clio_issue: dict[str, Any],
    clio_issue_factory: Callable[..., dict[str, Any]],
    clio_issues: list[dict[str, Any]],
):
    assert clio_issue["app"] == "story"
    assert clio_issue["id"] == "COM-1"
    assert {"created_at", "updated_at"} <= clio_issue.keys()

    completed_at = "2026-12-18T10:00:00+00:00"
    issue = clio_issue_factory("COM-9", completed_at=completed_at)
    assert issue["id"] == "COM-9"
    assert issue["completed_at"] == completed_at
    assert [issue["identifier"] for issue in clio_issues] == ["COM-1", "COM-2", "COM-3"]


def test_build_clio_issues_supports_custom_identifiers_and_overrides():
    created_at = "2026-12-15T09:00:00+00:00"
    updated_at = "2026-12-16T09:00:00+00:00"
    issues = build_clio_issues(
        ["COM-7", "COM-8"],
        app="story",
        state="Ready",
        created_at=created_at,
        updated_at=updated_at,
    )

    assert [issue["id"] for issue in issues] == ["COM-7", "COM-8"]
    for issue in issues:
        assert issue["app"] == "story"
        assert issue["state"] == "Ready"
        assert issue["created_at"] == created_at
        assert issue["updated_at"] == updated_at
        assert datetime.fromisoformat(issue["created_at"]).utcoffset() is not None
        assert datetime.fromisoformat(issue["updated_at"]).utcoffset() is not None
    assert issues[0]["labels"] is not issues[1]["labels"]
