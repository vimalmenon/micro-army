"""Tests for approve/dismiss actions on code findings (COM-11670)."""

import asyncio
import logging
from unittest.mock import AsyncMock, patch

import pytest
from athena_client import UpstreamError
from fastapi import HTTPException

import code_findings
import sophia_routes
from code_findings import CODE_FINDINGS_APP, fingerprint, upsert_finding
from sophia_models import CodeFindingApproveResponse, CodeFindingDismissRequest


def _finding(**overrides):
    base = {
        "app": CODE_FINDINGS_APP,
        "id": "cf-1234567890ab",
        "fingerprint": fingerprint("missing-pytest-gate", "unit-a", "file.py:10"),
        "rule_id": "missing-pytest-gate",
        "category": "missing-test",
        "severity": "high",
        "repo": "micro-army",
        "unit_id": "unit-a",
        "file": "file.py",
        "line": 10,
        "title": "Missing pytest gate",
        "evidence": "no test",
        "what_to_fix": "Add pytest test",
        "suggested_ticket_title": "Add pytest coverage for helper",
        "suggested_ticket_description": "Cover the helper with targeted pytest tests.",
        "status": "pending",
        "created_identifier": None,
        "dismiss_reason": "",
        "sweep_run_id": "sweep-1",
        "first_seen_at": "2026-01-01T00:00:00+00:00",
        "last_seen_at": "2026-01-01T00:00:00+00:00",
        "seen_count": 1,
        "created_at": "2026-01-01T00:00:00+00:00",
        "updated_at": "2026-01-01T00:00:00+00:00",
    }
    base.update(overrides)
    return base


def test_approve_creates_one_story_and_repeat_returns_same_identifier():
    stored = {_finding()["id"]: _finding()}
    create_story = AsyncMock(
        return_value={"identifier": "COM-4242", "url": "https://mnemosyne/COM-4242"}
    )

    async def put(app, id_, **fields):
        item = {"app": app, "id": id_, **fields}
        stored[id_] = item
        return item

    with (
        patch("code_findings.get_item", new=AsyncMock(side_effect=lambda app, id_: stored.get(id_))),
        patch("code_findings.put_item", new=AsyncMock(side_effect=put)) as put_mock,
        patch("po.create_story", new=create_story),
        patch("code_findings._now", return_value="2026-01-02T00:00:00+00:00"),
    ):
        first = asyncio.run(sophia_routes.code_approve_finding("cf-1234567890ab"))
        second = asyncio.run(sophia_routes.code_approve_finding("cf-1234567890ab"))

    assert isinstance(first, CodeFindingApproveResponse)
    assert first.identifier == "COM-4242"
    assert first.created_identifier == "COM-4242"
    assert first.status == "approved"
    assert second.identifier == "COM-4242"
    assert second.created_identifier == "COM-4242"
    create_story.assert_awaited_once()
    args = create_story.await_args
    assert args.args[0] == "Add pytest coverage for helper"
    assert args.args[1] == "Cover the helper with targeted pytest tests."
    assert args.kwargs.get("profile") == "admin"
    put_mock.assert_awaited_once()
    stored_item = stored["cf-1234567890ab"]
    assert stored_item["status"] == "approved"
    assert stored_item["created_identifier"] == "COM-4242"
    assert stored_item["updated_at"] == "2026-01-02T00:00:00+00:00"


def test_approve_upstream_failure_leaves_finding_pending_and_returns_retryable_error(caplog):
    stored = {_finding()["id"]: _finding()}

    with (
        patch("code_findings.get_item", new=AsyncMock(side_effect=lambda app, id_: stored.get(id_))),
        patch("code_findings.put_item", new=AsyncMock()) as put_mock,
        patch("po.create_story", new=AsyncMock(side_effect=UpstreamError("mnemosyne down"))),
        caplog.at_level(logging.ERROR),
    ):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(sophia_routes.code_approve_finding("cf-1234567890ab"))

    assert exc.value.status_code == 502
    put_mock.assert_not_awaited()
    assert stored["cf-1234567890ab"]["status"] == "pending"
    assert stored["cf-1234567890ab"]["created_identifier"] is None
    assert "code finding approve failed" in caplog.text


def test_approve_error_when_create_story_returns_no_identifier():
    stored = {_finding()["id"]: _finding()}
    with (
        patch("code_findings.get_item", new=AsyncMock(side_effect=lambda app, id_: stored.get(id_))),
        patch("code_findings.put_item", new=AsyncMock()) as put_mock,
        patch("po.create_story", new=AsyncMock(return_value={})),
    ):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(sophia_routes.code_approve_finding("cf-1234567890ab"))
    assert exc.value.status_code == 502
    put_mock.assert_not_awaited()
    assert stored["cf-1234567890ab"]["status"] == "pending"


def test_dismiss_sets_fields_and_next_upsert_suppresses_fingerprint():
    original = _finding()
    stored = {original["id"]: original}

    async def put(app, id_, **fields):
        item = {"app": app, "id": id_, **fields}
        stored[id_] = item
        return item

    with (
        patch("code_findings.get_item", new=AsyncMock(side_effect=lambda app, id_: stored.get(id_))),
        patch("code_findings.put_item", new=AsyncMock(side_effect=put)) as put_mock,
        patch("code_findings._now", return_value="2026-01-03T00:00:00+00:00"),
    ):
        result = asyncio.run(
            sophia_routes.code_dismiss_finding(
                "cf-1234567890ab", CodeFindingDismissRequest(reason="intentional pattern")
            )
        )

    assert result.status == "dismissed"
    assert result.dismiss_reason == "intentional pattern"
    assert result.updated_at == "2026-01-03T00:00:00+00:00"
    put_mock.assert_awaited_once()
    stored_item = stored["cf-1234567890ab"]
    assert stored_item["status"] == "dismissed"
    assert stored_item["dismiss_reason"] == "intentional pattern"

    # The next sweep sees the same fingerprint and gets suppressed (no write).
    incoming = _finding(evidence="fresh evidence", sweep_run_id="sweep-2")
    with (
        patch("code_findings.query_items", new=AsyncMock(return_value=[stored_item])),
        patch("code_findings.put_item", new=AsyncMock()) as upsert_put,
    ):
        suppressed = asyncio.run(upsert_finding(incoming))
    upsert_put.assert_not_awaited()
    assert suppressed["id"] == original["id"]
    assert suppressed["status"] == "dismissed"
    assert suppressed["seen_count"] == 1
    assert suppressed["dismiss_reason"] == "intentional pattern"


@pytest.mark.parametrize("action", ["approve", "dismiss"])
def test_unknown_finding_returns_404(action):
    with (
        patch("code_findings.get_item", new=AsyncMock(return_value=None)),
        patch("code_findings.query_items", new=AsyncMock(return_value=[])),
    ):
        with pytest.raises(HTTPException) as exc:
            if action == "approve":
                asyncio.run(sophia_routes.code_approve_finding("cf-missing"))
            else:
                asyncio.run(
                    sophia_routes.code_dismiss_finding(
                        "cf-missing", CodeFindingDismissRequest(reason="x")
                    )
                )
    assert exc.value.status_code == 404


def test_action_routes_are_registered():
    paths = {getattr(route, "path", None): getattr(route, "methods", set()) for route in sophia_routes.router.routes}
    assert "POST" in paths.get("/api/v1/code/findings/{finding_id}/approve", set())
    assert "POST" in paths.get("/api/v1/code/findings/{finding_id}/dismiss", set())
