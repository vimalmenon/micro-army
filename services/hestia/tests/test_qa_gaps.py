"""Tests for QA gap identification, register persistence and triage (COM-55)."""

import asyncio
from copy import deepcopy
from datetime import datetime, timezone
from unittest.mock import AsyncMock

import issue_client
import po
import pytest
import qa_gaps
from athena_client import UpstreamError as ClioUpstreamError
from qa_gap_models import QaGap


BASE = "/api/v1/qa/gaps"


@pytest.fixture
def gaps_store(monkeypatch):
    store = {}

    async def query(app, *args, **kwargs):
        return [
            deepcopy(item) for (doc_app, _), item in store.items() if doc_app == app
        ]

    async def put(app, id_, **fields):
        assert "id" not in fields and "app" not in fields
        store[(app, id_)] = {"app": app, "id": id_, **deepcopy(fields)}
        return deepcopy(store[(app, id_)])

    monkeypatch.setattr(qa_gaps, "query_items", query)
    monkeypatch.setattr(qa_gaps, "put_item", put)
    return store


def _story(
    identifier, *, state="Backlog", description="", acceptance_criteria=None, specs=None
):
    story = {
        "identifier": identifier,
        "title": f"Story {identifier}",
        "state": state,
        "description": description,
    }
    if acceptance_criteria is not None:
        story["acceptance_criteria"] = acceptance_criteria
    if specs is not None:
        story["specs"] = specs
    return story


def _catalog():
    return [
        {
            "key": "analytics",
            "name": "Analytics",
            "status": "live",
            "routes": ["/analytics"],
            "api_endpoints": ["GET /api/v1/analytics"],
            "docs_title": None,
        },
        {
            "key": "billing",
            "name": "Billing",
            "status": "live",
            "routes": ["/billing"],
            "api_endpoints": ["GET /api/v1/billing"],
            "docs_title": "Billing guide",
        },
    ]


def test_scan_story_gaps_flags_missing_ac_and_untested_edge_cases():
    stories = [
        _story("COM-1", description="No criteria here"),
        _story(
            "COM-2",
            description="Handle invalid input and timeouts gracefully.",
            acceptance_criteria="Given invalid input, when submitted, then an error is shown.",
        ),
        _story(
            "COM-3",
            description="## Test Plan\nCover invalid input and timeouts.",
            acceptance_criteria="Handles error states",
        ),
        _story("COM-4", state="Done", description="No criteria needed"),
    ]

    findings = qa_gaps.scan_story_gaps(stories)

    by_category = {}
    for finding in findings:
        by_category.setdefault(finding["category"], []).append(finding["subject_id"])
    assert by_category == {
        "missing_acceptance_criteria": ["COM-1"],
        "untested_edge_case": ["COM-2"],
    }


def test_run_gap_scan_flags_all_four_categories_and_never_files_stories(
    gaps_store, monkeypatch
):
    stories = [
        _story("COM-10", description="Missing criteria"),
        _story(
            "COM-11",
            description="Handle empty payloads and invalid ids.",
            acceptance_criteria="Given bad ids, then return 400.",
        ),
    ]
    monkeypatch.setattr(po, "get_backlog", AsyncMock(return_value=stories))
    import feature_catalog

    monkeypatch.setattr(
        feature_catalog, "build_feature_catalog", AsyncMock(return_value=_catalog())
    )
    # Seed QA business-logic docs: one mismatched endpoint + one unknown feature.
    gaps_store[(qa_gaps.QA_BUSINESS_LOGIC_APP, "doc-1")] = {
        "app": qa_gaps.QA_BUSINESS_LOGIC_APP,
        "id": "doc-1",
        "feature": "billing",
        "api_endpoints": ["GET /api/v1/billing", "GET /api/v1/missing"],
    }
    gaps_store[(qa_gaps.QA_BUSINESS_LOGIC_APP, "doc-2")] = {
        "app": qa_gaps.QA_BUSINESS_LOGIC_APP,
        "id": "doc-2",
        "feature": "ghost-flow",
    }
    create_story = AsyncMock()
    create_issue = AsyncMock()
    monkeypatch.setattr(po, "create_story", create_story)
    monkeypatch.setattr(issue_client, "create_issue", create_issue)

    result = asyncio.run(
        qa_gaps.run_gap_scan(now=datetime(2026, 12, 26, 12, 0, tzinfo=timezone.utc))
    )

    assert result["created"] == 5
    assert result["by_category"] == {
        "missing_acceptance_criteria": 1,
        "untested_edge_case": 1,
        "undocumented_business_flow": 1,
        "business_logic_mismatch": 2,
    }
    assert result["errors"] == []
    categories = {item["category"] for item in result["items"]}
    assert categories == set(qa_gaps.CATEGORIES)
    # Register-only: nothing auto-files stories.
    create_story.assert_not_awaited()
    create_issue.assert_not_awaited()
    # Scan state persisted separately; register findings persisted under qa-gaps.
    stored = [
        item for (app, _), item in gaps_store.items() if app == qa_gaps.GAP_REGISTER_APP
    ]
    assert len(stored) == 5
    assert all(item["status"] == "open" for item in stored)
    assert (qa_gaps.GAP_SCAN_STATE_APP, qa_gaps.GAP_SCAN_STATE_ID) in gaps_store


def test_rescan_dedupes_and_dismissed_gap_is_suppressed(gaps_store, monkeypatch):
    stories = [_story("COM-20", description="No criteria")]
    monkeypatch.setattr(po, "get_backlog", AsyncMock(return_value=stories))
    import feature_catalog

    monkeypatch.setattr(
        feature_catalog, "build_feature_catalog", AsyncMock(return_value=[])
    )

    first = asyncio.run(qa_gaps.run_gap_scan())
    gap = first["items"][0]
    assert first["created"] == 1 and gap["seen_count"] == 1

    second = asyncio.run(qa_gaps.run_gap_scan())
    assert second["created"] == 0
    assert second["updated"] == 1
    again = second["items"][0]
    assert again["id"] == gap["id"]
    assert again["seen_count"] == 2

    dismissed = asyncio.run(
        qa_gaps.triage_gap(gap["id"], "dismiss", note="duplicate of COM-999")
    )
    assert dismissed["status"] == "dismissed"

    third = asyncio.run(qa_gaps.run_gap_scan())
    assert third["suppressed"] == 1
    assert third["total"] == 0
    stored = gaps_store[(qa_gaps.GAP_REGISTER_APP, gap["id"])]
    assert stored["status"] == "dismissed"
    assert stored["triage_note"] == "duplicate of COM-999"


def test_triage_validation_and_history(gaps_store):
    finding = qa_gaps._finding(
        category="untested_edge_case",
        title="Gap title",
        description="desc",
        subject_type="story",
        subject_id="COM-30",
    )
    gap = asyncio.run(qa_gaps.upsert_gap(finding))

    with pytest.raises(qa_gaps.QaGapValidationError):
        asyncio.run(qa_gaps.triage_gap(gap["id"], "dismiss", note=""))
    with pytest.raises(qa_gaps.QaGapValidationError):
        asyncio.run(qa_gaps.triage_gap(gap["id"], "nope"))
    with pytest.raises(qa_gaps.QaGapNotFoundError):
        asyncio.run(qa_gaps.triage_gap("gap-missing", "accept"))

    accepted = asyncio.run(
        qa_gaps.triage_gap(
            gap["id"], "accept", note="will cover in next sprint", actor="po"
        )
    )
    assert accepted["status"] == "accepted"
    assert accepted["triage_note"] == "will cover in next sprint"
    assert accepted["triaged_by"] == "po"
    assert accepted["history"][-1]["action"] == "accept"

    reopened = asyncio.run(qa_gaps.triage_gap(gap["id"], "reopen", note="revisit"))
    assert reopened["status"] == "open"
    assert len(reopened["history"]) == 2


def test_list_gaps_filters_and_paginates(gaps_store):
    for idx, (category, severity) in enumerate(
        [
            ("missing_acceptance_criteria", "medium"),
            ("undocumented_business_flow", "medium"),
            ("untested_edge_case", "high"),
        ]
    ):
        asyncio.run(
            qa_gaps.upsert_gap(
                qa_gaps._finding(
                    category=category,
                    severity=severity,
                    title=f"Gap {idx}",
                    subject_type="story",
                    subject_id=f"COM-{idx}",
                )
            )
        )

    listed = asyncio.run(qa_gaps.list_gaps(category="untested_edge_case"))
    assert listed["total"] == 1
    assert listed["items"][0]["title"] == "Gap 2"

    all_gaps = asyncio.run(qa_gaps.list_gaps(limit=2, offset=1))
    assert all_gaps["total"] == 3
    assert len(all_gaps["items"]) == 2


def test_gap_model_round_trips_and_rejects_unknown_category():
    model = QaGap(category="missing_acceptance_criteria", title="x")
    assert model.id.startswith("gap-")
    with pytest.raises(Exception):
        QaGap(category="not-a-category", title="x")


def test_routes_require_admin(client, non_admin_headers):
    for method, path in [
        ("GET", BASE),
        ("POST", f"{BASE}/scan"),
        ("GET", f"{BASE}/gap-1"),
        ("POST", f"{BASE}/gap-1/triage"),
    ]:
        response = client.request(method, path, headers=non_admin_headers)
        assert response.status_code == 403, (method, path)


def test_list_and_scan_routes(client, admin_headers, monkeypatch):
    gap = {
        "id": "gap-1",
        "fingerprint": "fp",
        "category": "untested_edge_case",
        "severity": "medium",
        "title": "Gap 1",
        "status": "open",
    }
    listing = AsyncMock(return_value={"items": [gap], "total": 1})
    monkeypatch.setattr("src.main.list_qa_gaps", listing)
    response = client.get(
        BASE, params={"category": "untested_edge_case"}, headers=admin_headers
    )
    assert response.status_code == 200
    assert response.json()["total"] == 1
    listing.assert_awaited_once()

    scanner = AsyncMock(
        return_value={
            "scanned_at": "2026-12-26T12:00:00+00:00",
            "created": 0,
            "updated": 0,
            "suppressed": 0,
            "total": 0,
            "by_category": {},
            "errors": [],
            "items": [],
        }
    )
    monkeypatch.setattr("src.main.run_qa_gap_scan", scanner)
    response = client.post(f"{BASE}/scan", headers=admin_headers)
    assert response.status_code == 200
    scanner.assert_awaited_once()


def test_triage_route_maps_errors(client, admin_headers, monkeypatch):
    updated = {
        "id": "gap-1",
        "fingerprint": "fp",
        "category": "untested_edge_case",
        "severity": "medium",
        "title": "Gap 1",
        "status": "accepted",
    }
    handler = AsyncMock(return_value=updated)
    monkeypatch.setattr("src.main.triage_qa_gap", handler)
    response = client.post(
        f"{BASE}/gap-1/triage",
        json={"action": "accept", "note": "ok", "actor": "po"},
        headers=admin_headers,
    )
    assert response.status_code == 200
    assert response.json()["status"] == "accepted"
    handler.assert_awaited_once_with("gap-1", "accept", "ok", "po")

    monkeypatch.setattr(
        "src.main.triage_qa_gap",
        AsyncMock(side_effect=qa_gaps.QaGapNotFoundError("gap-1")),
    )
    response = client.post(
        f"{BASE}/gap-1/triage", json={"action": "accept"}, headers=admin_headers
    )
    assert response.status_code == 404

    monkeypatch.setattr(
        "src.main.triage_qa_gap",
        AsyncMock(side_effect=qa_gaps.QaGapValidationError("dismiss needs note")),
    )
    response = client.post(
        f"{BASE}/gap-1/triage", json={"action": "dismiss"}, headers=admin_headers
    )
    assert response.status_code == 400

    monkeypatch.setattr(
        "src.main.triage_qa_gap", AsyncMock(side_effect=ClioUpstreamError("down"))
    )
    response = client.post(
        f"{BASE}/gap-1/triage", json={"action": "accept"}, headers=admin_headers
    )
    assert response.status_code == 502


def test_get_route_404_and_502(client, admin_headers, monkeypatch):
    monkeypatch.setattr("src.main.get_qa_gap", AsyncMock(return_value=None))
    response = client.get(f"{BASE}/gap-1", headers=admin_headers)
    assert response.status_code == 404
    monkeypatch.setattr(
        "src.main.get_qa_gap", AsyncMock(side_effect=ClioUpstreamError("clio down"))
    )
    response = client.get(f"{BASE}/gap-1", headers=admin_headers)
    assert response.status_code == 502
