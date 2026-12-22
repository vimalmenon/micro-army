import asyncio
from datetime import datetime
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from agent_outcomes import outcome_id_for
from athena_client import UpstreamError
from po_status import (
    CAPTURE_STATUS_APP,
    UX_SUGGESTIONS_APP,
    SuggestionNotFoundError,
    SuggestionStateError,
    create_story_from_ux_suggestion,
    list_capture_status,
    list_ux_suggestions,
    normalize_capture_status,
    normalize_ux_suggestion,
)


class _Resp:
    def __init__(self, status_code, json_data=None, text=""):
        self.status_code = status_code
        self._json = json_data
        self.text = text

    def json(self):
        return self._json


@pytest.fixture
def clio_http():
    with patch("po_status.httpx.AsyncClient") as cls:
        yield cls.return_value.__aenter__.return_value


@pytest.mark.parametrize(
    ("last_run", "last_success", "failures", "status"),
    [
        ("2026-01-02", "2026-01-02", 0, "ok"),
        ("2026-01-02", "2026-01-01", 0, "warning"),
        ("2026-01-02", None, 0, "warning"),
        ("2026-01-02", "2026-01-02", 1, "failed"),
        (None, "2026-01-02", 0, "unknown"),
    ],
)
def test_capture_state(last_run, last_success, failures, status):
    assert normalize_capture_status(
        dict(last_run=last_run, last_success=last_success, failures=failures)
    ) == {
        "source": "unknown",
        "last_run": last_run,
        "last_success": last_success,
        "items_captured": 0,
        "failures": failures,
        "status": status,
    }


def test_capture_normalization_supports_legacy_names():
    item = normalize_capture_status({"id": " audit ", "captured": "12", "failed": "2"})
    assert (item["source"], item["items_captured"], item["failures"]) == (
        "audit",
        12,
        2,
    )
    assert normalize_capture_status({"source": " "})["source"] == "unknown"


@pytest.mark.parametrize(
    ("value", "expected"), [(True, 0), (-1, 0), ("NaN", 0), (6, 6)]
)
def test_capture_count_coercion(value, expected):
    item = normalize_capture_status({"items_captured": value, "failures": value})
    assert (item["items_captured"], item["failures"]) == (expected, expected)


def test_list_capture_status_scans_and_sorts(clio_http):
    clio_http.post = AsyncMock(
        return_value=_Resp(
            200,
            {"items": [{"id": "z"}, {"source": "a", "failed": 1}, None, {"id": "A"}]},
        )
    )
    items = asyncio.run(list_capture_status())
    assert [(item["source"], item["status"]) for item in items] == [
        ("A", "unknown"),
        ("a", "failed"),
        ("z", "unknown"),
    ]
    clio_http.post.assert_awaited_once()
    assert clio_http.post.call_args.args[0].endswith("/vimal/scan")
    assert clio_http.post.call_args.kwargs["json"] == {
        "filter_expression": "#app = :app_val",
        "expression_attr_names": {"#app": "app"},
        "expression_attr_values": {":app_val": CAPTURE_STATUS_APP},
        "limit": 200,
    }


def test_capture_scan_transport_failure(clio_http):
    clio_http.post = AsyncMock(side_effect=httpx.ConnectError("offline"))
    with pytest.raises(UpstreamError, match="offline"):
        asyncio.run(list_capture_status())


@pytest.mark.parametrize("list_items", [list_capture_status, list_ux_suggestions])
def test_scan_http_failure(clio_http, list_items):
    clio_http.post = AsyncMock(return_value=_Resp(500, text="Clio unavailable"))
    with pytest.raises(UpstreamError, match="returned 500"):
        asyncio.run(list_items())


@pytest.mark.parametrize("payload", [{}, {"items": None}])
def test_scan_without_item_list(clio_http, payload):
    clio_http.post = AsyncMock(return_value=_Resp(200, payload))
    assert asyncio.run(list_capture_status()) == []


def test_scan_invalid_payload(clio_http):
    clio_http.post = AsyncMock(return_value=_Resp(200, []))
    with pytest.raises(UpstreamError, match="invalid payload"):
        asyncio.run(list_capture_status())


def test_scan_invalid_json(clio_http):
    clio_http.post = AsyncMock(return_value=httpx.Response(200, text="not JSON"))
    with pytest.raises(UpstreamError, match="invalid JSON"):
        asyncio.run(list_capture_status())


def test_normalize_ux_suggestion_defaults_and_ignores_extra_fields():
    assert normalize_ux_suggestion({"id": " s1 ", "title": " ", "extra": 7}) == {
        "id": "s1",
        "title": "Untitled UX suggestion",
        "description": "",
        "profile": "admin",
        "screen": "",
        "viewport": "",
        "severity": "medium",
        "evidence_screenshot_ids": [],
        "component": "",
        "standard": "",
        "priority": 3,
        "source": "UX Designer",
        "created_at": "",
        "updated_at": "",
        "status": "open",
        "reason": "",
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


@pytest.mark.parametrize(
    ("value", "expected"), [(-2, 1), ("9", 4), (True, 3), ("2", 2), ("high", 3)]
)
def test_suggestion_priority_coercion(value, expected):
    assert normalize_ux_suggestion({"priority": value})["priority"] == expected


def test_list_ux_suggestions_filters_and_orders_open_items(clio_http):
    clio_http.post = AsyncMock(
        return_value=_Resp(
            200,
            {
                "items": [
                    {"id": "lower", "priority": 2, "created_at": "2026-03-01"},
                    {"id": "z", "priority": 1, "created_at": "2026-02-01"},
                    {"id": "old", "priority": 1, "created_at": "2026-01-01"},
                    {
                        "id": "a",
                        "priority": "1",
                        "created_at": "2026-02-01",
                        "status": " Pending ",
                    },
                    {"id": "done", "priority": 1, "status": "consumed"},
                    {"id": " ", "priority": 1},
                    None,
                ]
            },
        )
    )
    assert [item["id"] for item in asyncio.run(list_ux_suggestions(3))] == [
        "a",
        "z",
        "old",
    ]
    assert [item["id"] for item in asyncio.run(list_ux_suggestions())] == [
        "a",
        "z",
        "old",
        "lower",
    ]
    assert clio_http.post.call_args.kwargs["json"]["expression_attr_values"] == {
        ":app_val": UX_SUGGESTIONS_APP
    }
    assert clio_http.post.call_args.kwargs["json"]["limit"] == 200


@pytest.mark.parametrize(
    ("limit", "expected"), [(0, 1), (999, 25), ("abc", 5), (None, 5)]
)
def test_suggestion_limit_is_clamped(clio_http, limit, expected):
    clio_http.post = AsyncMock(
        return_value=_Resp(200, {"items": [{"id": f"s{i}"} for i in range(30)]})
    )
    assert len(asyncio.run(list_ux_suggestions(limit))) == expected


@pytest.fixture
def story_create():
    with patch("po.create_story", new_callable=AsyncMock) as create:
        create.return_value = {"identifier": "COM-777", "url": "https://linear.app/x"}
        yield create


@pytest.fixture
def suggestion_store():
    with (
        patch("po_status.get_item", new_callable=AsyncMock) as get,
        patch("po_status.put_item", new_callable=AsyncMock) as put,
    ):
        get.return_value = {
            "app": UX_SUGGESTIONS_APP,
            "id": "s1",
            "title": " Improve the panel ",
            "description": " Make errors actionable. ",
            "source": " Designer ",
            "status": " PENDING ",
            "priority": "9",
            "extra": "preserved",
        }
        yield get, put


def test_create_story_accepts_suggestion(story_create, suggestion_store):
    get, put = suggestion_store
    assert asyncio.run(create_story_from_ux_suggestion("s1")) == {
        "identifier": "COM-777",
        "url": "https://linear.app/x",
        "suggestion_id": "s1",
    }
    get.assert_awaited_once_with(UX_SUGGESTIONS_APP, "s1")
    story_create.assert_awaited_once_with(
        "Improve the panel",
        "Make errors actionable.\n\nSuggested by Designer",
        4,
        profile="admin",
    )
    put.assert_awaited_once()
    assert put.call_args.args == (UX_SUGGESTIONS_APP, "s1")
    fields = dict(put.call_args.kwargs)
    accepted_at = fields.pop("accepted_at")
    assert fields.pop("updated_at") == accepted_at
    assert datetime.fromisoformat(accepted_at).utcoffset().total_seconds() == 0
    assert fields == {
        "title": " Improve the panel ",
        "description": " Make errors actionable. ",
        "source": " Designer ",
        "status": "accepted",
        "priority": "9",
        "extra": "preserved",
        "created_identifier": "COM-777",
        "created_url": "https://linear.app/x",
        "url": "https://linear.app/x",
        "accepted_by": "admin",
    }


def test_create_story_uses_defaults_for_minimal_suggestion(
    story_create, suggestion_store
):
    get, put = suggestion_store
    get.return_value = {"source": " "}
    asyncio.run(create_story_from_ux_suggestion("s1"))
    story_create.assert_awaited_once_with(
        "Untitled UX suggestion", "Suggested by UX Designer", 3, profile="admin"
    )
    put.assert_awaited_once()


@pytest.mark.parametrize(
    ("item", "error", "message"),
    [
        (None, SuggestionNotFoundError, "not found"),
        ({"status": "dismissed"}, SuggestionStateError, "already dismissed"),
    ],
)
def test_create_story_rejects_missing_or_dismissed(
    story_create, suggestion_store, item, error, message
):
    get, put = suggestion_store
    get.return_value = item
    with pytest.raises(error, match=message):
        asyncio.run(create_story_from_ux_suggestion("s1"))
    story_create.assert_not_awaited()
    put.assert_not_awaited()


@pytest.mark.parametrize("error", [None, UpstreamError("story creation failed")])
def test_create_story_does_not_accept_on_create_failure(
    story_create, suggestion_store, error
):
    _, put = suggestion_store
    story_create.return_value = {}
    story_create.side_effect = error
    with pytest.raises(UpstreamError, match=str(error) if error else "no identifier"):
        asyncio.run(create_story_from_ux_suggestion("s1"))
    put.assert_not_awaited()


def test_create_story_reports_failed_acceptance_write(story_create, suggestion_store):
    _, put = suggestion_store
    put.side_effect = UpstreamError("write failed")
    with pytest.raises(UpstreamError, match="write failed"):
        asyncio.run(create_story_from_ux_suggestion("s1"))
    story_create.assert_awaited_once()


@pytest.mark.parametrize(
    ("response", "transport_error", "error", "message"),
    [
        (_Resp(404), None, SuggestionNotFoundError, "not found"),
        (_Resp(500), None, UpstreamError, "returned 500"),
        (_Resp(200, {"item": None}), None, UpstreamError, "invalid item"),
        (None, httpx.ConnectError("offline"), UpstreamError, "offline"),
    ],
)
def test_lookup_distinguishes_missing_from_clio_failure(
    clio_http, story_create, response, transport_error, error, message
):
    clio_http.get = AsyncMock(return_value=response, side_effect=transport_error)
    with pytest.raises(error, match=message):
        asyncio.run(create_story_from_ux_suggestion("s1"))
    assert clio_http.get.call_args.args[0].endswith("/vimal/item/ux-suggestions")
    assert clio_http.get.call_args.kwargs["params"] == {"id": "s1"}
    story_create.assert_not_awaited()


def test_create_story_reads_real_clio_response(clio_http, story_create):
    clio_http.get = AsyncMock(
        side_effect=[_Resp(200, {"item": {"title": "Clio title"}}), _Resp(404)]
    )
    clio_http.post = AsyncMock(return_value=_Resp(200, {"item": {}}))
    asyncio.run(create_story_from_ux_suggestion("s1"))
    story_create.assert_awaited_once_with(
        "Clio title", "Suggested by UX Designer", 3, profile="admin"
    )
    suggestion_write, outcome_write = clio_http.post.await_args_list
    written = suggestion_write.kwargs["json"]
    assert (written["app"], written["id"], written["status"]) == (
        UX_SUGGESTIONS_APP,
        "s1",
        "accepted",
    )
    outcome_doc = outcome_write.kwargs["json"]
    assert (outcome_doc["app"], outcome_doc["id"]) == (
        "agent-outcomes",
        outcome_id_for("ux-designer", "s1", "accepted"),
    )
    assert outcome_doc["agent_id"] == "ux-designer"
    assert outcome_doc["source"] == "s1"
    assert outcome_doc["signal"] == "accepted"
