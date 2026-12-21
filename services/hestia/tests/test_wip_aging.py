import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest

import sophia_routes
import wip_aging
from athena_client import UpstreamError
from wip_aging import build_wip_aging_report

NOW = datetime(2026, 12, 22, 12, tzinfo=timezone.utc)
PATH = "/po/wip-aging"


def test_filters_active_leaf_stories():
    stories = [
        {"identifier": state, "state": state}
        for state in ("Done", "Todo", "Ready", "In Review")
    ] + [
        {"identifier": "epic", "state": "In Progress"},
        {"identifier": "child", "parent": "epic", "state": " in progress "},
        {"identifier": "standalone", "state": "BLOCKED"},
        {"identifier": "", "state": "Blocked"},
    ]
    result = build_wip_aging_report(stories, now=NOW)
    assert [(item["identifier"], item["state"]) for item in result["items"]] == [
        ("child", "In Progress"),
        ("standalone", "Blocked"),
    ]


def test_empty_report():
    result = build_wip_aging_report([], now=NOW)
    assert result["items"] == []
    assert result["summary"] == {
        "total": 0,
        "in_progress": 0,
        "blocked": 0,
        "needs_attention": 0,
        "oldest_age_hours": None,
    }


@pytest.mark.parametrize("latest_state", [" blocked ", "In Progress", None])
def test_only_latest_parseable_state_change_can_supply_age(latest_state):
    latest_at = "2026-12-22T10:00:00Z"
    started = "2026-12-20T12:00:00Z"
    story = {"identifier": "A", "state": "Blocked", "started_at": started}
    history = [
        {"issue_id": "A", "field": "state", "new_value": latest_state, "at": latest_at},
        {
            "identifier": "A",
            "field": "state",
            "new_value": "Blocked",
            "at": "2026-12-22T11:00:00+02:00",
        },
        {
            "issue_id": "B",
            "field": "state",
            "new_value": "Todo",
            "at": NOW.isoformat(),
        },
        {
            "issue_id": "A",
            "field": "title",
            "new_value": "Todo",
            "at": NOW.isoformat(),
        },
        {"issue_id": "A", "field": "state", "new_value": "Todo", "at": "invalid"},
        None,
    ]
    item = build_wip_aging_report([story], history=history, now=NOW)["items"][0]
    expected = (
        (latest_at, "history", 2.0)
        if latest_state == " blocked "
        else (started, "started_at", 48.0)
    )
    assert (
        item["state_since"],
        item["state_since_source"],
        item["age_hours"],
    ) == expected


@pytest.mark.parametrize(
    ("state", "fields"),
    [
        ("In Progress", ("picked_at", "started_at", "updated_at", "created_at")),
        ("Blocked", ("updated_at", "picked_at", "started_at", "created_at")),
    ],
)
def test_fallback_timestamp_precedence(state, fields):
    stamp = "2026-12-21T06:00:00Z"
    story = {"identifier": "A", "state": state, **dict.fromkeys(fields, stamp)}
    for field in fields:
        item = build_wip_aging_report([story], now=NOW)["items"][0]
        assert (item["state_since"], item["state_since_source"]) == (stamp, field)
        story[field] = "not a timestamp"
    item = build_wip_aging_report([story], now=NOW)["items"][0]
    assert item["state_since"] is item["age_hours"] is item["age_days"] is None
    assert item["state_since_source"] == "unavailable"
    assert item["needs_attention"] is False


@pytest.mark.parametrize(
    "now", [NOW, NOW.replace(tzinfo=None), "2026-12-22T13:00:00+01:00"]
)
def test_age_and_state_specific_threshold_boundaries(now):
    stories = [
        {
            "identifier": "A",
            "state": "In Progress",
            "picked_at": "2026-12-22T10:00:00Z",
        },
        {
            "identifier": "B",
            "state": "Blocked",
            "updated_at": "2026-12-22T11:00:00+01:00",
        },
        {"identifier": "C", "state": "In Progress", "picked_at": "2026-12-22T10:00:30"},
        {"identifier": "D", "state": "Blocked", "updated_at": NOW + timedelta(hours=1)},
    ]
    result = build_wip_aging_report(
        stories, in_progress_hours=2, blocked_hours=1.5, now=now
    )
    assert result["generated_at"] == NOW.isoformat()
    assert result["thresholds"] == {"in_progress_hours": 2.0, "blocked_hours": 1.5}
    assert [
        (
            item["identifier"],
            item["age_hours"],
            item["age_days"],
            item["threshold_hours"],
            item["needs_attention"],
        )
        for item in result["items"]
    ] == [
        ("A", 2.0, 0.08, 2.0, True),
        ("B", 2.0, 0.08, 1.5, True),
        ("C", 1.99, 0.08, 2.0, False),
        ("D", 0.0, 0.0, 1.5, False),
    ]
    assert result["items"][-1]["state_since"] == "2026-12-22T13:00:00+00:00"


@pytest.mark.parametrize(
    "value", [-1, 8761, float("nan"), float("inf"), True, None, "invalid"]
)
@pytest.mark.parametrize("field", ["in_progress_hours", "blocked_hours"])
def test_rejects_invalid_thresholds(field, value):
    with pytest.raises(ValueError, match=field):
        build_wip_aging_report([], now=NOW, **{field: value})


def test_accepts_threshold_limits():
    result = build_wip_aging_report(
        [{"identifier": "A", "state": "Blocked", "updated_at": NOW}],
        in_progress_hours=8760,
        blocked_hours=0,
        now=NOW,
    )
    assert result["thresholds"] == {"in_progress_hours": 8760.0, "blocked_hours": 0.0}
    assert result["items"][0]["needs_attention"] is True


def test_rejects_invalid_sort_and_now():
    with pytest.raises(ValueError, match="sort"):
        build_wip_aging_report([], sort="newest", now=NOW)
    with pytest.raises(ValueError, match="now"):
        build_wip_aging_report([], now="")


@pytest.mark.parametrize(
    ("sort", "expected"),
    [
        ("needs_attention", ["F", "A", "B", "E", "D", "C", "G"]),
        ("age", ["F", "E", "A", "B", "D", "C", "G"]),
        ("state", ["A", "B", "D", "G", "F", "E", "C"]),
    ],
)
def test_sort_and_summary(sort, expected):
    stories = [
        {
            "identifier": identifier,
            "state": state,
            "created_at": NOW - timedelta(hours=age) if age is not None else None,
        }
        for identifier, state, age in [
            ("G", "Blocked", None),
            ("F", "In Progress", 50),
            ("E", "In Progress", 40),
            ("D", "Blocked", 20),
            ("C", "In Progress", 18),
            ("B", "Blocked", 25),
            ("A", "Blocked", 25),
        ]
    ]
    result = build_wip_aging_report(stories, sort=sort, now=NOW)
    assert result["sort"] == sort
    assert [item["identifier"] for item in result["items"]] == expected
    assert result["summary"] == {
        "total": 7,
        "in_progress": 3,
        "blocked": 4,
        "needs_attention": 3,
        "oldest_age_hours": 50.0,
    }


def test_story_metadata_and_agent_precedence():
    stories = [
        {
            "identifier": "A",
            "state": "In Progress",
            "title": "Ship report",
            "priority": 3,
            "url": "https://example.com/story/A",
            "picked_by_agent": "picker",
            "agent": "assigned",
            "finished_by_agent": "finisher",
        },
        {
            "identifier": "B",
            "state": "In Progress",
            "agent": "assigned",
            "finished_by_agent": "finisher",
        },
        {"identifier": "C", "state": "Blocked", "finished_by_agent": "finisher"},
    ]
    first, second, third = build_wip_aging_report(stories, now=NOW)["items"]
    assert (first["title"], first["priority"], first["url"]) == (
        "Ship report",
        3,
        "https://example.com/story/A",
    )
    assert [item["agent"] for item in (first, second, third)] == [
        "picker",
        "assigned",
        "finisher",
    ]
    assert second["title"] == ""


@pytest.fixture
def mock_sources(monkeypatch):
    backlog = AsyncMock(
        return_value=[
            {"identifier": "A", "state": " blocked ", "created_at": "2026-12-20"},
            {"identifier": "B", "state": "In Progress", "parent": "EPIC"},
            {"identifier": "EPIC", "state": "In Progress"},
            {"identifier": "C", "state": "Done"},
            {"state": "Blocked"},
        ]
    )
    history = AsyncMock(
        return_value=[
            {"identifier": "A", "field": "state", "new_value": "Blocked", "at": NOW}
        ]
    )
    monkeypatch.setattr(wip_aging, "get_backlog", backlog)
    monkeypatch.setattr(wip_aging.mnemosyne_client, "get_issue_history", history)
    return backlog, history


def test_async_fetches_history_for_active_stories_only(mock_sources):
    backlog, history = mock_sources
    result = asyncio.run(
        wip_aging.wip_aging_report(now=NOW, blocked_hours=0, sort="age")
    )
    backlog.assert_awaited_once_with()
    history.assert_awaited_once_with(identifiers=["A", "B"])
    assert result["sort"] == "age"
    assert result["summary"]["needs_attention"] == 1
    assert result["items"][0]["state_since_source"] == "history"


def test_async_history_failure_uses_fallback(mock_sources, caplog):
    _, history = mock_sources
    history.side_effect = UpstreamError("history unavailable")
    result = asyncio.run(wip_aging.wip_aging_report(now=NOW))
    assert result["items"][0]["state_since_source"] == "created_at"
    assert result["items"][0]["age_hours"] == 60.0
    assert "history unavailable" in caplog.text


def test_async_skips_history_without_active_stories(mock_sources):
    backlog, history = mock_sources
    backlog.return_value = [{"identifier": "A", "state": "Done"}]
    result = asyncio.run(wip_aging.wip_aging_report())
    history.assert_not_awaited()
    assert result["items"] == []


@pytest.fixture
def mock_report(monkeypatch):
    payload = build_wip_aging_report(
        [{"identifier": "A", "state": "Blocked", "updated_at": "2026-12-21T12:00:00Z"}],
        now=NOW,
    )
    report = AsyncMock(return_value=payload)
    monkeypatch.setattr(sophia_routes, "wip_aging_report", report)
    return report


@pytest.mark.parametrize(
    ("query", "in_progress", "blocked", "sort"),
    [
        ("", 48.0, 24.0, "needs_attention"),
        ("?in_progress_hours=2&blocked_hours=1.5&sort=age", 2.0, 1.5, "age"),
        ("?blocked_hours=0", 48.0, 0.0, "needs_attention"),
    ],
)
def test_route_forwards_options(
    client, headers, dev_mode_bypass, mock_report, query, in_progress, blocked, sort
):
    dev_mode_bypass()
    response = client.get(PATH + query, headers=headers)
    assert response.status_code == 200
    assert response.json() == mock_report.return_value
    mock_report.assert_awaited_once_with(
        in_progress_hours=in_progress, blocked_hours=blocked, sort=sort
    )


@pytest.mark.parametrize(
    ("error", "status"),
    [(ValueError("invalid threshold"), 422), (UpstreamError("backlog offline"), 502)],
)
def test_route_maps_report_errors(
    client, headers, dev_mode_bypass, mock_report, error, status
):
    dev_mode_bypass()
    mock_report.side_effect = error
    response = client.get(PATH, headers=headers)
    assert response.status_code == status
    assert response.json() == {"detail": str(error)}


@pytest.mark.parametrize(
    ("auth_fixture", "status"),
    [(None, 401), ("non_admin_headers", 403), ("admin_headers", 200)],
)
def test_route_requires_admin(
    client, _cognito_configured, mock_report, request, auth_fixture, status
):
    headers = request.getfixturevalue(auth_fixture) if auth_fixture else {}
    response = client.get(PATH, headers=headers)
    assert response.status_code == status
    if status == 200:
        mock_report.assert_awaited_once()
    else:
        mock_report.assert_not_awaited()
