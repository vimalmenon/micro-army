import asyncio
import re
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from profile_progress_chat import (
    FEED_APP,
    UnknownProfileError,
    answer_profile_progress_question,
    build_profile_progress_feed,
    generate_and_record_profile_progress_feed,
    get_latest_profile_progress_feed,
    get_profile_progress_answer,
    is_rollup_stale,
    list_profile_progress_feeds,
)

NOW = datetime(2026, 12, 22, 3, tzinfo=timezone.utc)
PROFILE = {"name": "vimalmenon", "in_scope": ["SEO", " route:Wiki", "focus:Wiki"]}
PR = "https://github.com/example/site/pull/23"
URL = "/api/v1/oracle/scope/profiles/{name}/progress"


@pytest.fixture
def rollup():
    return {
        "features": [
            {"feature": "SEO", "done": 3, "total": 5},
            {"feature": "Wiki", "done": 1, "total": 2},
        ],
        "unclassified": {"done": 1, "total": 2},
        "done_stories": 5,
        "total_stories": 9,
        "computed_at": "2026-12-22T02:55:00Z",
        "stale_after_minutes": 15,
    }


@pytest.fixture
def board():
    return [
        {
            "identifier": "COM-1",
            "title": "Search epic",
            "labels": ["epic", "profile:vimalmenon"],
            "url": "https://linear.app/example/issue/COM-1",
        },
        {
            "identifier": "COM-2",
            "title": "SEO metadata",
            "state": "done",
            "labels": [" Profile:VimalMenon "],
            "parent": "COM-1",
            "completed_at": "2026-12-21T11:00:00Z",
            "description": f"Shipped in ({PR})",
            "notes": [PR],
        },
        {
            "identifier": "COM-3",
            "title": "SEO redirects",
            "state": "Blocked",
            "parent": "COM-1",
            "blocked_by": "Content review",
            "specs": {"blocked_by": ["Content review", "COM-5"]},
        },
        {
            "identifier": "COM-4",
            "title": "[vimalmenon] Sitemap",
            "state": "Todo",
            "priority": 2,
        },
        {
            "identifier": "COM-5",
            "title": "Backfill metadata",
            "state": "Ready",
            "labels": ["profile:vimalmenon"],
            "priority": 1,
        },
        {
            "identifier": "COM-6",
            "title": "[vimalmenon] Not ours",
            "state": "Blocked",
            "labels": ["profile:completeautomate"],
            "parent": "COM-1",
        },
        {
            "identifier": "COM-7",
            "title": "[vimalmenon] Not shipped",
            "state": "Canceled",
        },
        {
            "identifier": "COM-8",
            "title": "[vimalmenon] Finished metadata",
            "state": "Done",
            "updated_at": "2026-12-22T09:00:00+08:00",
        },
    ]


def test_chat_counts_follow_scope_and_question(rollup):
    result = answer_profile_progress_question(
        " VimalMenon ", "What is the progress?", rollup, profile_doc=PROFILE, now=NOW
    )
    assert result["profile"] == "vimalmenon"
    assert result["grounded"] and result["rollup_available"]
    assert not result["rollup_stale"]
    assert "SEO 3/5" in result["answer"] and "Wiki" not in result["answer"]
    assert result["counts"] == {
        "done": 3,
        "total": 5,
        "features": rollup["features"][:1],
    }

    profile = {**PROFILE, "out_of_scope": ["Wiki"]}
    targeted = answer_profile_progress_question(
        "vimalmenon", "How is Wiki doing?", rollup, profile_doc=profile, now=NOW
    )
    assert targeted["counts"] == {
        "done": 1,
        "total": 2,
        "features": rollup["features"][1:],
    }
    overall = answer_profile_progress_question(
        "admin", "How's progress?", rollup, now=NOW
    )
    assert overall["counts"] == {"done": 5, "total": 9, "features": rollup["features"]}


def test_stale_counts_are_disclosed(rollup):
    cutoff = NOW + timedelta(minutes=10)
    assert not is_rollup_stale(rollup, cutoff)
    assert is_rollup_stale(rollup, cutoff + timedelta(microseconds=1))
    assert is_rollup_stale({"computed_at": "not a timestamp"}, NOW)
    assert is_rollup_stale({}, NOW)
    result = answer_profile_progress_question(
        "admin", "Status?", rollup, now=cutoff + timedelta(minutes=1)
    )
    assert result["grounded"] and result["rollup_stale"]
    assert "stale" in result["answer"]
    assert result["rollup_computed_at"] == rollup["computed_at"]


@pytest.mark.parametrize(
    "rollup", [None, {}, {"features": [{"feature": "SEO", "total": 5}]}]
)
def test_unavailable_rollup_does_not_report_counts(rollup):
    result = answer_profile_progress_question("p7", "Are 10 done?", rollup, now=NOW)
    assert not result["grounded"] and not result["rollup_available"]
    assert result["counts"] is None and result["citations"] == []
    assert result["error"] == "rollup_unavailable"
    assert not re.search(r"\d", result["answer"])


def test_chat_cites_stories_epics_prs_and_feed(rollup, board):
    feed = build_profile_progress_feed(
        "vimalmenon", rollup=rollup, backlog=board, now=NOW
    )
    result = answer_profile_progress_question(
        "vimalmenon", "SEO progress?", rollup, backlog=board, feed=feed, now=NOW
    )
    citations = result["citations"]
    assert any(c["kind"] == "story" and c["identifier"] == "COM-2" for c in citations)
    assert any(c["kind"] == "epic" and c["identifier"] == "COM-1" for c in citations)
    assert citations.count({"kind": "pr", "url": PR}) == 1
    assert result["feed"]["fingerprint"] == feed["fingerprint"]
    assert "Latest feed: Moved: COM-8, COM-2" in result["answer"]
    assert "5/9" not in result["answer"]  # Not the feed's older/unscoped counts.


def test_feed_filters_stories_and_fingerprints_content(rollup, board):
    feed = build_profile_progress_feed(
        " VimalMenon ", rollup=rollup, profile_doc=PROFILE, backlog=board, now=NOW
    )
    assert [row["identifier"] for row in feed["moved"]] == ["COM-8", "COM-2"]
    assert [row["identifier"] for row in feed["next"]] == ["COM-5", "COM-4"]
    (blocked,) = feed["blocked"]
    assert blocked["identifier"] == "COM-3"
    assert blocked["blocked_by"] == ["Content review", "COM-5"]
    assert feed["counts"]["features"] == rollup["features"][:1]
    assert "3/5" in feed["summary"] and not feed["rollup_stale"]
    assert {"kind": "pr", "url": PR} in feed["citations"]
    repeated = build_profile_progress_feed(
        "vimalmenon",
        rollup=rollup,
        profile_doc=PROFILE,
        backlog=board[::-1],
        now=NOW + timedelta(minutes=1),
    )
    assert repeated["generated_at"] != feed["generated_at"]
    assert repeated["fingerprint"] == feed["fingerprint"]
    missing = build_profile_progress_feed(
        "vimalmenon", rollup=None, backlog=board, now=NOW
    )
    assert not missing["rollup_available"] and missing["rollup_stale"]
    assert missing["counts"] is None and "unavailable" in missing["summary"]
    assert missing["moved"] == feed["moved"]


def test_chat_loads_contributing_stories_and_latest_feed(rollup, board):
    feed = build_profile_progress_feed(
        "vimalmenon", rollup=rollup, backlog=board, now=NOW
    )
    # The classifier returns light rows; the board supplies the PR and epic URL.
    story = {"identifier": "COM-2", "parent": "COM-1"}
    with (
        patch(
            "scope_profiles.get_profile", new=AsyncMock(return_value=PROFILE)
        ) as profile,
        patch(
            "feature_classifier.rollup_story_features",
            new=AsyncMock(return_value=rollup),
        ),
        patch("issue_client.get_backlog", new=AsyncMock(return_value=board)),
        patch(
            "feature_classifier.feature_stories", new=AsyncMock(return_value=[story])
        ) as features,
        patch("clio_client.query_items", new=AsyncMock(return_value=[feed])) as query,
    ):
        result = asyncio.run(
            get_profile_progress_answer(" VIMALmenon ", "SEO?", now=NOW)
        )
    profile.assert_awaited_once_with("vimalmenon")
    features.assert_awaited_once_with("SEO")
    query.assert_awaited_once_with(FEED_APP, id_prefix="vimalmenon-")
    assert result["counts"]["done"] == 3
    assert {"kind": "pr", "url": PR} in result["citations"]
    assert result["feed"] == feed


def test_unavailable_sources_and_builtin_profile_fallback():
    offline = AsyncMock(side_effect=RuntimeError("offline"))
    with (
        patch("scope_profiles.get_profile", new=offline),
        patch("feature_classifier.rollup_story_features", new=offline),
        patch("issue_client.get_backlog", new=offline),
    ):
        result = asyncio.run(get_profile_progress_answer("admin", "Progress?"))
    assert not result["grounded"] and result["profile"] == "admin"


def test_supplied_feature_map_uses_rollup_counts(rollup, board):
    with (
        patch("feature_classifier.feature_stories", new=AsyncMock()) as stories,
        patch("clio_client.query_items", new=AsyncMock()) as query,
    ):
        result = asyncio.run(
            get_profile_progress_answer(
                "vimalmenon",
                "SEO?",
                rollup=rollup,
                backlog=board,
                feature_map={"COM-4": "SEO"},
                profile_doc=PROFILE,
                include_feed=False,
                now=NOW,
            )
        )
    stories.assert_not_awaited()
    query.assert_not_awaited()
    assert result["counts"]["total"] == 5
    assert [c["identifier"] for c in result["citations"]] == ["COM-4"]


def test_unknown_profile_rejected_before_reading_sources():
    with (
        patch("scope_profiles.get_profile", new=AsyncMock(return_value=None)),
        patch("feature_classifier.rollup_story_features", new=AsyncMock()) as fetch,
    ):
        for call in (
            get_profile_progress_answer(" Ghost ", "Progress?"),
            generate_and_record_profile_progress_feed(" Ghost "),
            list_profile_progress_feeds(" Ghost "),
        ):
            with pytest.raises(UnknownProfileError, match="unknown profile 'ghost'"):
                asyncio.run(call)
    fetch.assert_not_awaited()


def test_feed_persists_lists_and_limits_results(rollup, board):
    with patch("clio_client.put_item", new=AsyncMock()) as put:
        feed = asyncio.run(
            generate_and_record_profile_progress_feed(
                "vimalmenon", rollup=rollup, backlog=board, profile_doc=PROFILE, now=NOW
            )
        )
    put.assert_awaited_once_with(
        FEED_APP, f"vimalmenon-{NOW.isoformat()}-{feed['fingerprint'][:8]}", **feed
    )
    older = {**feed, "generated_at": "2026-12-22T09:00:00+08:00"}
    other = {**feed, "profile": "vimalmenon-other", "generated_at": "2026-12-23T00:00Z"}
    with (
        patch("scope_profiles.get_profile", new=AsyncMock(return_value=None)),
        patch(
            "clio_client.query_items", new=AsyncMock(return_value=[older, other, feed])
        ),
    ):
        assert asyncio.run(list_profile_progress_feeds("VIMALMENON")) == [feed, older]
        assert asyncio.run(list_profile_progress_feeds("vimalmenon", limit=1)) == [feed]
        assert asyncio.run(get_latest_profile_progress_feed("vimalmenon")) == feed


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("POST", "/chat", {"question": "SEO?"}),
        ("GET", "/feed", None),
        ("POST", "/feed", None),
    ],
)
@pytest.mark.parametrize(
    ("auth", "status"), [("non_admin_headers", 403), ("admin_headers", 404)]
)
def test_routes_require_admin_and_reject_unknown_profile(
    client, request, auth, status, method, path, body
):
    url = URL.format(name="ghost") + path
    headers = request.getfixturevalue(auth)
    with patch(
        "scope_profiles.get_profile", new=AsyncMock(return_value=None)
    ) as profile:
        response = client.request(method, url, headers=headers, json=body)
    assert response.status_code == status
    if status == 403:
        profile.assert_not_awaited()
    else:
        assert response.json()["detail"] == "unknown profile 'ghost'"


def test_routes_chat_and_feed_round_trip(client, admin_headers, rollup, board):
    stored = []

    async def put(app, key, **fields):
        stored.append(dict(fields, app=app, id=key))

    url = URL.format(name="VimalMenon")
    with (
        patch("scope_profiles.get_profile", new=AsyncMock(return_value=PROFILE)),
        patch(
            "feature_classifier.rollup_story_features",
            new=AsyncMock(return_value=rollup),
        ),
        patch(
            "feature_classifier.feature_stories", new=AsyncMock(return_value=[board[1]])
        ),
        patch("issue_client.get_backlog", new=AsyncMock(return_value=board)),
        patch("clio_client.put_item", new=AsyncMock(side_effect=put)),
        patch("clio_client.query_items", new=AsyncMock(return_value=stored)),
    ):
        empty = client.get(url + "/feed", headers=admin_headers)
        assert empty.json() == {"profile": "vimalmenon", "items": [], "latest": None}
        recorded = client.post(url + "/feed", headers=admin_headers)
        history = client.get(url + "/feed?limit=1", headers=admin_headers)
        chat = client.post(
            url + "/chat", headers=admin_headers, json={"question": "SEO?"}
        )
        invalid = client.post(
            url + "/chat", headers=admin_headers, json={"question": ""}
        )
    assert recorded.status_code == history.status_code == chat.status_code == 200
    assert invalid.status_code == 422
    assert history.json()["items"] == stored
    assert chat.json()["feed"] == history.json()["latest"]
    assert chat.json()["counts"]["done"] == recorded.json()["counts"]["done"] == 3


def test_feed_route_does_not_claim_a_failed_write_succeeded(client, admin_headers):
    with (
        patch("scope_profiles.get_profile", new=AsyncMock(return_value=PROFILE)),
        patch(
            "feature_classifier.rollup_story_features", new=AsyncMock(return_value=None)
        ),
        patch("issue_client.get_backlog", new=AsyncMock(return_value=[])),
        patch(
            "clio_client.put_item",
            new=AsyncMock(side_effect=httpx.ConnectError("offline")),
        ),
    ):
        response = client.post(
            URL.format(name="vimalmenon") + "/feed", headers=admin_headers
        )
    assert response.status_code == 502
