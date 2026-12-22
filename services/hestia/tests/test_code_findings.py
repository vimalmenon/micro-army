"""Tests for persisted code-analysis findings (COM-11668)."""

import asyncio
import hashlib
from unittest.mock import AsyncMock, patch

import pytest
from athena_client import UpstreamError
from fastapi import HTTPException

import code_findings
import sophia_routes
from code_findings import (
    CODE_FINDINGS_APP,
    RULE_CATALOG,
    fingerprint,
    list_findings,
    upsert_finding,
)
from code_findings_models import CodeFinding, CodeFindingListResponse


def _sample(**overrides):
    base = {
        "rule_id": "missing-pytest-gate",
        "category": "missing-test",
        "severity": "high",
        "repo": "micro-army",
        "unit_id": "services/hestia/src/code_findings.py",
        "file": "services/hestia/src/code_findings.py",
        "line": 42,
        "title": "Missing pytest gate",
        "evidence": "function has no test",
        "what_to_fix": "Add a targeted pytest test",
        "suggested_ticket_title": "Add pytest coverage for new helper",
        "suggested_ticket_description": "Cover the new helper with targeted tests.",
        "sweep_run_id": "sweep-1",
    }
    base.update(overrides)
    if "fingerprint" not in base:
        base["fingerprint"] = fingerprint(
            base["rule_id"],
            base["unit_id"],
            f"{base['file']}:{base['line']}",
        )
    return base


def test_fingerprint_is_stable_sha1_and_sensitive_to_inputs():
    first = fingerprint("rule-a", "unit-a", "file.py:10")
    assert first == fingerprint("rule-a", "unit-a", "file.py:10")
    assert len(first) == 40
    assert first == hashlib.sha1(b"rule-a:unit-a:file.py:10").hexdigest()
    assert first != fingerprint("rule-b", "unit-a", "file.py:10")
    assert first != fingerprint("rule-a", "unit-b", "file.py:10")
    assert first != fingerprint("rule-a", "unit-a", "file.py:11")


def test_rule_catalog_is_grounded_and_complete():
    assert code_findings.CODE_FINDINGS_APP == "code-findings"
    assert CODE_FINDINGS_APP == "code-findings"
    assert "coding-standards" in code_findings.RULE_CATALOG_SOURCE
    assert len(RULE_CATALOG) >= 6
    ids = [rule["rule_id"] for rule in RULE_CATALOG]
    assert len(ids) == len(set(ids))
    for rule in RULE_CATALOG:
        assert set(rule) == {"rule_id", "category", "severity", "description"}
        assert rule["category"] in code_findings.VALID_CATEGORIES
        assert rule["severity"] in code_findings.VALID_SEVERITIES
        assert rule["description"].strip()
    combined = " ".join(rule["description"].lower() for rule in RULE_CATALOG)
    for phrase in ("pytest", "ui/*", "unbounded", "todo/fixme", "duplicated", "dead"):
        assert phrase in combined


def test_finding_model_defaults_and_id_format():
    model = CodeFinding(**_sample())
    assert model.id.startswith("cf-")
    assert len(model.id) == 15
    assert model.status == "pending"
    assert model.created_identifier is None
    assert model.seen_count == 1
    assert CodeFindingListResponse(items=[model]).items[0].id == model.id


def test_upsert_inserts_new_and_dedupes_by_fingerprint():
    stored = []

    async def put(app, id_, **fields):
        item = {"app": app, "id": id_, **fields}
        stored.append(item)
        return item

    with (
        patch("code_findings.query_items", new=AsyncMock(return_value=[])) as query,
        patch("code_findings.put_item", new=AsyncMock(side_effect=put)) as put_mock,
        patch("code_findings._now", return_value="2026-01-01T00:00:00+00:00"),
    ):
        created = asyncio.run(upsert_finding(_sample()))
    query.assert_awaited_once_with(CODE_FINDINGS_APP)
    put_mock.assert_awaited_once()
    assert created["id"].startswith("cf-")
    assert created["fingerprint"] == _sample()["fingerprint"]
    assert created["seen_count"] == 1
    assert created["status"] == "pending"
    assert created["first_seen_at"] == created["last_seen_at"] == "2026-01-01T00:00:00+00:00"
    assert created["created_at"] == created["updated_at"]
    assert stored[0]["app"] == CODE_FINDINGS_APP

    existing = {"app": CODE_FINDINGS_APP, **created}
    updated_input = _sample(evidence="fresh evidence", title="Updated title", sweep_run_id="sweep-2")
    with (
        patch("code_findings.query_items", new=AsyncMock(return_value=[existing])),
        patch("code_findings.put_item", new=AsyncMock(return_value={})) as put_again,
        patch("code_findings._now", return_value="2026-01-02T00:00:00+00:00"),
    ):
        updated = asyncio.run(upsert_finding(updated_input))
    put_again.assert_awaited_once()
    assert updated["id"] == created["id"]
    assert updated["seen_count"] == 2
    assert updated["first_seen_at"] == "2026-01-01T00:00:00+00:00"
    assert updated["last_seen_at"] == "2026-01-02T00:00:00+00:00"
    assert updated["updated_at"] == "2026-01-02T00:00:00+00:00"
    assert updated["evidence"] == "fresh evidence"
    assert updated["title"] == "Updated title"
    assert updated["status"] == "pending"


def test_upsert_suppresses_dismissed_fingerprint():
    existing = {
        "app": CODE_FINDINGS_APP,
        "id": "cf-aaaaaaaaaaaa",
        "fingerprint": _sample()["fingerprint"],
        "rule_id": "missing-pytest-gate",
        "category": "missing-test",
        "severity": "high",
        "repo": "micro-army",
        "unit_id": "services/hestia/src/code_findings.py",
        "file": "services/hestia/src/code_findings.py",
        "line": 42,
        "status": "dismissed",
        "dismiss_reason": "intentional",
        "seen_count": 4,
        "first_seen_at": "2026-01-01T00:00:00+00:00",
        "last_seen_at": "2026-01-01T00:00:00+00:00",
        "created_at": "2026-01-01T00:00:00+00:00",
        "updated_at": "2026-01-01T00:00:00+00:00",
    }
    with (
        patch("code_findings.query_items", new=AsyncMock(return_value=[existing])),
        patch("code_findings.put_item", new=AsyncMock()) as put_mock,
    ):
        result = asyncio.run(upsert_finding(_sample()))
    put_mock.assert_not_awaited()
    assert result["id"] == "cf-aaaaaaaaaaaa"
    assert result["status"] == "dismissed"
    assert result["seen_count"] == 4
    assert result["dismiss_reason"] == "intentional"


def test_upsert_kwargs_and_anchor_computes_fingerprint():
    fields = _sample()
    expected = fields.pop("fingerprint")
    anchor = fields.pop("line")
    fields["file"] = "services/hestia/src/code_findings.py"
    fields["symbol_or_line_anchor"] = f"services/hestia/src/code_findings.py:{anchor}"
    with (
        patch("code_findings.query_items", new=AsyncMock(return_value=[])),
        patch("code_findings.put_item", new=AsyncMock(return_value={})),
    ):
        created = asyncio.run(upsert_finding(rule_id=fields["rule_id"], **{k: v for k, v in fields.items() if k != "rule_id"}))
    assert created["fingerprint"] == expected


def test_list_findings_filters_and_pagination():
    base = "2026-01-01T00:00:00+00:00"
    items = [
        {"app": CODE_FINDINGS_APP, "id": "cf-1", "status": "pending", "repo": "micro-army", "severity": "high", "category": "bug-risk", "last_seen_at": "2026-01-03T00:00:00+00:00"},
        {"app": CODE_FINDINGS_APP, "id": "cf-2", "status": "pending", "repo": "micro-army", "severity": "low", "category": "gap", "last_seen_at": "2026-01-02T00:00:00+00:00"},
        {"app": CODE_FINDINGS_APP, "id": "cf-3", "status": "approved", "repo": "micro-army", "severity": "high", "category": "bug-risk", "last_seen_at": "2026-01-01T00:00:00+00:00"},
        {"app": CODE_FINDINGS_APP, "id": "cf-4", "status": "pending", "repo": "web", "severity": "high", "category": "duplication", "last_seen_at": base},
    ]
    with patch("code_findings.query_items", new=AsyncMock(return_value=items)):
        all_items = asyncio.run(list_findings())
        assert all_items["total"] == 4
        assert [i["id"] for i in all_items["items"]] == ["cf-1", "cf-2", "cf-3", "cf-4"]

        by_status = asyncio.run(list_findings(status="pending"))
        assert by_status["total"] == 3
        assert {i["id"] for i in by_status["items"]} == {"cf-1", "cf-2", "cf-4"}

        combo = asyncio.run(list_findings(status="pending", repo="micro-army", severity="high", category="bug-risk"))
        assert combo["total"] == 1
        assert combo["items"][0]["id"] == "cf-1"

        page = asyncio.run(list_findings(status="pending", limit=1, offset=1))
        assert page["total"] == 3
        assert [i["id"] for i in page["items"]] == ["cf-2"]

        empty = asyncio.run(list_findings(repo="unknown"))
        assert empty == {"items": [], "total": 0}


def test_findings_route_shape_filters_and_path_registration():
    sample = _sample()
    fake = {
        "id": "cf-bbbbbbbbbbbb",
        **{k: v for k, v in sample.items()},
        "status": "pending",
        "created_identifier": None,
        "dismiss_reason": "",
        "first_seen_at": "2026-01-01T00:00:00+00:00",
        "last_seen_at": "2026-01-01T00:00:00+00:00",
        "created_at": "2026-01-01T00:00:00+00:00",
        "updated_at": "2026-01-01T00:00:00+00:00",
        "seen_count": 1,
    }
    assert any(
        getattr(route, "path", None) == "/api/v1/code/findings"
        and "GET" in getattr(route, "methods", set())
        for route in sophia_routes.router.routes
    )
    with patch(
        "sophia_routes.list_findings",
        new=AsyncMock(return_value={"items": [fake], "total": 1}),
    ) as mocked:
        response = asyncio.run(
            sophia_routes.code_list_findings(
                status="pending",
                repo="micro-army",
                severity="high",
                category="missing-test",
                limit=10,
                offset=0,
            )
        )
    mocked.assert_awaited_once_with(
        status="pending",
        repo="micro-army",
        severity="high",
        category="missing-test",
        limit=10,
        offset=0,
    )
    assert isinstance(response, CodeFindingListResponse)
    assert response.model_dump()["items"][0]["id"] == "cf-bbbbbbbbbbbb"
    assert response.model_dump()["items"][0]["fingerprint"] == sample["fingerprint"]


def test_findings_route_maps_upstream_error_to_502():
    with patch(
        "sophia_routes.list_findings",
        new=AsyncMock(side_effect=UpstreamError("clio down")),
    ):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(sophia_routes.code_list_findings())
    assert exc.value.status_code == 502
