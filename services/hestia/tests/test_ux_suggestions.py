import asyncio
import json
import re
from datetime import datetime, timedelta
from unittest.mock import AsyncMock

import design_suggest
import httpx
import po_status
import pytest
import ux_story_generator
import ux_suggestions as ux
from athena_client import UpstreamError

MIRROR = "/api/v1/ux/suggest-stories"
PO = "/po/ux-suggestions"


@pytest.fixture
def store(monkeypatch):
    items = {}

    async def save(app, key, **fields):
        assert app == ux.UX_SUGGESTIONS_APP
        assert "id" not in fields and "app" not in fields
        items[key] = {"app": app, "id": key, **fields}

    put = AsyncMock(side_effect=save)
    get = AsyncMock(side_effect=lambda app, key: items.get(key))
    monkeypatch.setattr(po_status, "put_item", put)
    monkeypatch.setattr(po_status, "get_item", get)
    monkeypatch.setattr(
        po_status, "_scan_app", AsyncMock(side_effect=lambda app: list(items.values()))
    )
    monkeypatch.setattr(po_status, "record_outcome", AsyncMock())
    return items, put, get


@pytest.mark.parametrize(
    ("severity", "priority"), [("high", 2), ("medium", 3), ("low", 4)]
)
def test_create_persists_canonical_suggestion(store, severity, priority):
    items, put, _ = store
    item = asyncio.run(
        ux.create_suggestion(
            "  Improve tab focus  ",
            "Focus the active tab",
            profile="vimalmenon",
            screen="articles",
            viewport="mobile",
            severity=severity,
            evidence_screenshot_ids=["shot-1"],
            component="Tabs",
            standard="Keyboard navigation",
        )
    )
    assert re.fullmatch(r"ux-[0-9a-f]{12}", item["id"])
    assert item == {
        "id": item["id"],
        "title": "Improve tab focus",
        "description": "Focus the active tab",
        "profile": "vimalmenon",
        "screen": "articles",
        "viewport": "mobile",
        "severity": severity,
        "evidence_screenshot_ids": ["shot-1"],
        "component": "Tabs",
        "standard": "Keyboard navigation",
        "priority": priority,
        "source": "UX Designer",
        "status": "open",
        "reason": "",
        "created_at": item["created_at"],
        "updated_at": item["created_at"],
        "created_identifier": None,
        "created_url": None,
        "accepted_by": "",
        "accepted_at": "",
        "dismissed_by": "",
        "dismissed_at": "",
        "verification_status": "",
        "verified": False,
        "verification": {},
        "verification_evidence_capture_ids": [],
        "verification_baseline_capture_id": "",
        "verification_post_capture_id": "",
        "verification_reason": "",
        "verification_story_id": "",
        "verification_updated_at": "",
    }
    assert datetime.fromisoformat(item["created_at"]).utcoffset() == timedelta(0)
    put.assert_awaited_once()
    assert items[item["id"]] == {"app": ux.UX_SUGGESTIONS_APP, **item}


def test_validation_never_reads_or_writes_clio(store):
    _, put, get = store
    with pytest.raises(ValueError, match="suggestion title is required"):
        asyncio.run(ux.create_ux_suggestion("  "))
    with pytest.raises(ValueError, match="profile"):
        asyncio.run(ux.create_ux_suggestion("Title", profile="unlisted"))
    with pytest.raises(ValueError, match="dismissal reason is required"):
        asyncio.run(ux.dismiss_suggestion("missing", reason=" \t "))
    get.assert_not_awaited()
    put.assert_not_awaited()


def test_list_filters_include_legacy_rows_and_exclude_extras(store):
    items, _, _ = store
    items.update(
        pending={
            "id": "pending",
            "status": " Pending ",
            "reason": "ignored",
            "extra": 1,
        },
        consumed={
            "id": "consumed",
            "status": "consumed",
            "profile": "completeautomate",
            "severity": "high",
            "consumed_at": "2026-01-01",
        },
        dismissed={
            "id": "dismissed",
            "status": "dismissed",
            "dismissal_reason": "Not useful",
            "profile": "unlisted",
        },
        no_id={"title": "Missing id"},
    )
    all_items = asyncio.run(ux.list_suggestions(status=None))
    assert [item["id"] for item in all_items] == ["consumed", "dismissed", "pending"]
    accepted, dismissed, pending = all_items
    assert (accepted["status"], accepted["accepted_at"], accepted["priority"]) == (
        "accepted",
        "2026-01-01",
        2,
    )
    assert (dismissed["profile"], dismissed["reason"]) == ("admin", "Not useful")
    assert (
        pending["status"] == "open"
        and pending["reason"] == ""
        and "extra" not in pending
    )
    assert asyncio.run(ux.list_ux_suggestions()) == [pending]
    assert asyncio.run(
        ux.list_ux_suggestions(status="accepted", profile="completeautomate")
    ) == [accepted]
    assert asyncio.run(ux.list_suggestions(status="accepted", profile="admin")) == []


@pytest.mark.parametrize("status_filter", ["all", " ALL ", "any", ""])
def test_list_all_suggestions_can_filter_by_profile(store, status_filter):
    items, _, _ = store
    statuses = {"open", "accepted", "dismissed"}
    items.update(
        {
            status: {"id": status, "status": status, "profile": "vimalmenon"}
            for status in statuses
        },
        other={"id": "other", "status": "accepted", "profile": "admin"},
    )
    all_items = asyncio.run(ux.list_suggestions(status=status_filter))
    assert {item["id"] for item in all_items} == statuses | {"other"}
    profile_items = asyncio.run(
        ux.list_ux_suggestions(status=status_filter, profile=" VIMALMENON ")
    )
    assert len(profile_items) == 3
    assert {item["status"] for item in profile_items} == statuses
    assert {item["profile"] for item in profile_items} == {"vimalmenon"}


def test_legacy_accept_is_idempotent_and_incomplete_accept_can_recover(
    store, monkeypatch
):
    items, put, _ = store
    items.update(
        legacy={
            "id": "legacy",
            "status": "consumed",
            "created_identifier": "COM-1",
            "url": "https://example.com/COM-1",
        },
        incomplete={"id": "incomplete", "title": "Fix focus", "status": "accepted"},
    )
    create = AsyncMock(return_value={"identifier": "COM-2"})
    monkeypatch.setattr("po.create_story", create)
    assert asyncio.run(ux.accept_suggestion("legacy")) == {
        "identifier": "COM-1",
        "url": "https://example.com/COM-1",
        "suggestion_id": "legacy",
    }
    create.assert_not_awaited()
    put.assert_not_awaited()
    assert (
        asyncio.run(ux.accept_suggestion("incomplete", actor="operator"))["identifier"]
        == "COM-2"
    )
    assert items["incomplete"]["accepted_by"] == "operator"


@pytest.mark.parametrize(
    "error", [httpx.ConnectError("offline"), json.JSONDecodeError("bad", "", 0)]
)
def test_dismissal_write_failure_is_upstream_error(store, error):
    items, put, _ = store
    items["s1"] = {"id": "s1", "status": "open"}
    put.side_effect = error
    with pytest.raises(UpstreamError, match="could not dismiss UX suggestion in Clio"):
        asyncio.run(ux.dismiss_ux_suggestion("s1", reason="Out of scope"))
    po_status.record_outcome.assert_not_awaited()


@pytest.mark.parametrize(
    ("title", "existing", "duplicate"),
    [
        ("Keyboard-focus", " KEYBOARD focus!", True),
        (
            "Improve keyboard focus navigation menus",
            "Fix keyboard navigation menus",
            True,
        ),
        (
            "Replace broken panel with this button",
            "Move the panel with this button",
            False,
        ),
        ("Improve keyboard focus navigation menus", "Fix keyboard navigation", False),
    ],
)
def test_title_dedupe_matches_apollo(title, existing, duplicate):
    assert ux.is_duplicate_title(title, [{"title": existing}]) is duplicate


@pytest.fixture
def screenshot_review(monkeypatch):
    screenshot = {
        "url": "http://example.com/image",
        "website": "https://www.completeautomate.com/pricing",
        "scene": "pricing",
        "viewport": "mobile",
    }
    monkeypatch.setattr(
        design_suggest, "get_screenshot", AsyncMock(return_value=screenshot)
    )
    monkeypatch.setattr(design_suggest, "get_article", AsyncMock(return_value={}))
    monkeypatch.setattr(
        design_suggest,
        "inject_active_lessons",
        AsyncMock(side_effect=lambda _, prompt, **kwargs: prompt),
    )
    response = httpx.Response(
        200, content=b"image", request=httpx.Request("GET", screenshot["url"])
    )
    http = AsyncMock()
    http.__aenter__.return_value.get = AsyncMock(return_value=response)
    monkeypatch.setattr(design_suggest.httpx, "AsyncClient", lambda **kwargs: http)
    vision = AsyncMock(
        return_value=json.dumps(
            [
                {"title": "Improve keyboard navigation"},
                {"title": "Reduce tooltip clutter"},
                {
                    "title": "Improve pricing contrast",
                    "description": "Use a darker text color",
                    "severity": "high",
                    "component": "Card",
                    "standard": "Contrast",
                },
                {"title": "IMPROVE PRICING CONTRAST!"},
            ]
        )
    )
    monkeypatch.setattr(design_suggest, "analyze_image", vision)
    return screenshot, vision


def test_design_dedupes_backlog_open_suggestions_and_batch(
    store, screenshot_review, monkeypatch
):
    items, put, _ = store
    items["other"] = {
        "id": "other",
        "title": "Reduce tooltip clutter",
        "profile": "completeautomate",
        "status": "open",
    }
    items["retired"] = {
        "id": "retired",
        "title": "Improve pricing contrast",
        "profile": "completeautomate",
        "status": "dismissed",
    }
    monkeypatch.setattr(
        "issue_client.get_backlog",
        AsyncMock(return_value=[{"title": "Improve keyboard navigation"}]),
    )
    result = asyncio.run(design_suggest.generate_suggestions("shot-1"))
    assert len(result["suggestions"]) == 1
    suggestion = result["suggestions"][0]
    assert suggestion == ux.normalize_ux_suggestion(items[suggestion["id"]])
    assert {
        key: suggestion[key]
        for key in (
            "profile",
            "screen",
            "viewport",
            "severity",
            "priority",
            "evidence_screenshot_ids",
            "component",
            "standard",
        )
    } == {
        "profile": "completeautomate",
        "screen": "pricing",
        "viewport": "mobile",
        "severity": "high",
        "priority": 2,
        "evidence_screenshot_ids": ["shot-1"],
        "component": "Card",
        "standard": "Contrast",
    }
    put.assert_awaited_once()


def test_design_keeps_unique_candidates_when_dependencies_fail(
    store, screenshot_review, monkeypatch, caplog
):
    _, put, _ = store
    screenshot, vision = screenshot_review
    screenshot["profile"] = "vimalmenon"
    vision.return_value = json.dumps([{"title": "Fix focus"}, {"title": "Fix focus!"}])
    error = UpstreamError("offline")
    monkeypatch.setattr("issue_client.get_backlog", AsyncMock(side_effect=error))
    monkeypatch.setattr(po_status, "_scan_app", AsyncMock(side_effect=error))
    put.side_effect = error
    result = asyncio.run(design_suggest.generate_suggestions("shot-1"))
    [candidate] = result["suggestions"]
    assert (candidate["title"], candidate["profile"], candidate["priority"]) == (
        "Fix focus",
        "vimalmenon",
        3,
    )
    assert "could not load backlog" in caplog.text
    assert "could not load open UX suggestions" in caplog.text
    assert "could not store UX suggestion" in caplog.text
    put.assert_awaited_once()


@pytest.mark.parametrize("duplicate_source", ["backlog", "open", None])
def test_scheduled_generator_dedupes_and_records_store_failure(
    store, monkeypatch, duplicate_source
):
    items, put, _ = store
    title = "UX: Improve keyboard focus"
    if duplicate_source == "open":
        items["existing"] = {
            "id": "existing",
            "title": "Improve keyboard focus",
            "status": "open",
        }
    backlog = (
        [{"title": "Improve keyboard focus"}] if duplicate_source == "backlog" else []
    )
    monkeypatch.setattr(
        ux_story_generator, "get_backlog", AsyncMock(return_value=backlog)
    )
    monkeypatch.setattr(ux_story_generator, "suggest_next", AsyncMock(return_value={}))
    monkeypatch.setattr(
        ux_story_generator,
        "generate_ux_candidate",
        AsyncMock(return_value={"title": title, "description": "", "priority": 4}),
    )
    monkeypatch.setattr(
        "scope_profiles.get_active_story_profile", AsyncMock(return_value="admin")
    )
    create_story = AsyncMock()
    monkeypatch.setattr("po.create_story", create_story)
    decision = AsyncMock()
    monkeypatch.setattr(ux_story_generator, "put_item", decision)
    put.side_effect = UpstreamError("offline")
    result = asyncio.run(ux_story_generator.run_ux_story_generation())
    assert result["created_identifier"] is None and "suggestion_id" not in result
    assert decision.call_args.kwargs["reason"] == result["reason"]
    create_story.assert_not_awaited()
    if duplicate_source:
        assert result["reason"].startswith("dedupe: ")
        put.assert_not_awaited()
    else:
        assert result["reason"] == "store failed: offline"
        assert put.call_args.kwargs["severity"] == "medium"


@pytest.mark.parametrize("root", [PO, MIRROR])
def test_routes_apply_verdicts_and_filter_results(
    client, admin_headers, store, monkeypatch, root
):
    items, put, _ = store
    for key in ("keep", "drop"):
        asyncio.run(
            ux.create_ux_suggestion(key, profile="vimalmenon", suggestion_id=key)
        )
    create = AsyncMock(
        return_value={"identifier": "COM-42", "url": "https://example.com/story"}
    )
    monkeypatch.setattr("po.create_story", create)
    action = "accept" if root == MIRROR else "create-story"
    accept = client.post(
        f"{root}/keep/{action}", headers=admin_headers, json={"accepted_by": "owner"}
    )
    assert accept.status_code == 200
    assert accept.json() == {
        "identifier": "COM-42",
        "url": "https://example.com/story",
        "suggestion_id": "keep",
    }
    retry = client.post(f"{root}/keep/{action}", headers=admin_headers)
    assert retry.json() == accept.json()
    create.assert_awaited_once_with(
        "keep", "Suggested by UX Designer", 3, profile="vimalmenon"
    )
    assert items["keep"]["accepted_by"] == "owner"
    assert items["keep"]["accepted_at"] == items["keep"]["updated_at"]
    assert items["keep"]["created_url"] == accept.json()["url"]

    dismiss = client.post(
        f"{root}/drop/dismiss",
        headers=admin_headers,
        json={"reason": "  Out of scope  "},
    )
    assert dismiss.status_code == 200
    assert dismiss.json()["reason"] == items["drop"]["reason"] == "Out of scope"
    assert (
        dismiss.json()["dismissed_by"]
        == items["drop"]["dismissed_by"]
        == "vimal.webs@gmail.com"
    )
    assert dismiss.json()["dismissed_at"] == items["drop"]["updated_at"]
    assert datetime.fromisoformat(
        dismiss.json()["dismissed_at"]
    ).utcoffset() == timedelta(0)
    assert put.await_count == 4

    assert client.get(root, headers=admin_headers).json() == {"items": []}
    filtered = client.get(
        root,
        headers=admin_headers,
        params={"status": "accepted", "profile": "vimalmenon"},
    )
    assert [item["id"] for item in filtered.json()["items"]] == ["keep"]
    all_statuses = client.get(
        root,
        headers=admin_headers,
        params={"status": "all", "profile": "vimalmenon"},
    )
    assert all_statuses.status_code == 200
    assert {item["status"] for item in all_statuses.json()["items"]} == {
        "accepted",
        "dismissed",
    }
    assert client.get(
        root, headers=admin_headers, params={"status": "accepted", "profile": "admin"}
    ).json() == {"items": []}


@pytest.mark.parametrize("root", [PO, MIRROR])
def test_routes_require_dismissal_reason_before_lookup(
    client, admin_headers, store, root
):
    _, put, get = store
    response = client.post(f"{root}/missing/dismiss", headers=admin_headers)
    assert response.status_code == 400
    assert response.json() == {"detail": "dismissal reason is required"}
    get.assert_not_awaited()
    put.assert_not_awaited()


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", MIRROR),
        ("POST", f"{MIRROR}/s1/accept"),
        ("POST", f"{MIRROR}/s1/dismiss"),
    ],
)
def test_mirror_requires_admin(client, non_admin_headers, method, path):
    assert client.request(method, path).status_code == 401
    assert client.request(method, path, headers=non_admin_headers).status_code == 403


def test_internal_generator_returns_saved_suggestion_id_only_on_success(
    client, headers, store, monkeypatch
):
    from config import settings

    monkeypatch.setattr(settings, "api_key", headers["X-API-Key"])
    items, _, _ = store
    monkeypatch.setattr(ux_story_generator, "put_item", AsyncMock())
    monkeypatch.setattr(ux_story_generator, "get_backlog", AsyncMock(return_value=[]))
    monkeypatch.setattr(ux_story_generator, "suggest_next", AsyncMock(return_value={}))
    monkeypatch.setattr(
        "scope_profiles.get_active_story_profile", AsyncMock(return_value="admin")
    )
    monkeypatch.setattr(
        ux_story_generator,
        "generate_ux_candidate",
        AsyncMock(
            side_effect=[
                {"title": "Improve focus", "description": "", "priority": 2},
                None,
            ]
        ),
    )
    path = "/api/v1/internal/ux-story-generator"
    response = client.post(path, headers=headers)
    assert response.status_code == 200
    body = response.json()
    assert body["created_identifier"] is None
    assert items[body["suggestion_id"]]["status"] == "open"
    assert client.post(path, headers=headers).json() == {
        "created_identifier": None,
        "reason": "suppress: no new UX improvement proposed",
    }
