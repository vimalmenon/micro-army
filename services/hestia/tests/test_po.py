"""Tests for the AI Product Owner endpoints (/po/backlog, /po/wiki)."""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import auth.dependencies
from athena_client import UpstreamError
from po import _prioritize_nearly_done_epics


class TestPoBacklog:
    def test_backlog_exposes_deletable_flag(self, client):
        items = [
            {
                "identifier": "COM-10",
                "title": "Backlog",
                "state": "Backlog",
                "priority": 0,
                "parent": "COM-99",
            },
            {
                "identifier": "COM-11",
                "title": "Todo",
                "state": "Todo",
                "priority": 0,
                "parent": "COM-99",
            },
            {
                "identifier": "COM-12",
                "title": "Ready",
                "state": "Ready",
                "priority": 0,
                "parent": "COM-99",
            },
            {
                "identifier": "COM-13",
                "title": "In Progress",
                "state": "In Progress",
                "priority": 0,
                "parent": "COM-99",
            },
            {
                "identifier": "COM-14",
                "title": "Blocked",
                "state": "Blocked",
                "priority": 0,
                "parent": "COM-99",
            },
            {
                "identifier": "COM-15",
                "title": "Done",
                "state": "Done",
                "priority": 0,
                "parent": "COM-99",
            },
            {
                "identifier": "COM-16",
                "title": "Canceled",
                "state": "Canceled",
                "priority": 0,
                "parent": "COM-99",
            },
            {
                "identifier": "COM-17",
                "title": "Archived",
                "state": "Archived",
                "priority": 0,
                "parent": "COM-99",
            },
            {
                "identifier": "COM-18",
                "title": "No parent",
                "state": "Backlog",
                "priority": 0,
                "parent": None,
            },
            {
                "identifier": "COM-19",
                "title": "Has child",
                "state": "Backlog",
                "priority": 0,
                "parent": "COM-99",
            },
            {
                "identifier": "COM-20",
                "title": "Child",
                "state": "Todo",
                "priority": 0,
                "parent": "COM-19",
            },
        ]
        with patch("sophia_routes.get_backlog", new=AsyncMock(return_value=items)):
            resp = client.get("/po/backlog")

        assert resp.status_code == 200
        assert {
            item["identifier"]: item["deletable"] for item in resp.json()["items"]
        } == {
            "COM-10": True,
            "COM-11": True,
            "COM-12": True,
            "COM-13": False,
            "COM-14": False,
            "COM-15": False,
            "COM-16": False,
            "COM-17": False,
            "COM-18": False,
            "COM-19": False,
            "COM-20": True,
        }

    def test_returns_backlog(self, client):
        items = [
            {
                "identifier": "COM-127",
                "title": "S1.1 — Linear backlog reader",
                "state": "Backlog",
                "priority": 2,
                "parent": "COM-122",
                "url": "u",
            }
        ]
        with patch("sophia_routes.get_backlog", new=AsyncMock(return_value=items)):
            resp = client.get("/po/backlog")

        assert resp.status_code == 200
        body = resp.json()
        assert body["items"][0]["identifier"] == "COM-127"
        assert body["items"][0]["parent"] == "COM-122"

    def test_backlog_response_exposes_lifecycle_v2_fields(self, client):
        item = {
            "identifier": "COM-7050",
            "title": "Lifecycle story",
            "state": "In Review",
            "parent": "COM-1784",
            "created_by": "elara",
            "acceptance_criteria": "- criterion one\n- criterion two",
            "started_at": "2026-12-20T23:00:00Z",
            "completed_at": None,
            "picked_at": "2026-12-20T23:00:00Z",
            "finished_at": None,
            "labels": ["profile:admin"],
        }
        with patch("sophia_routes.get_backlog", new=AsyncMock(return_value=[item])):
            resp = client.get("/po/backlog")

        assert resp.status_code == 200
        [story] = resp.json()["items"]
        assert story["acceptance_criteria"] == "- criterion one\n- criterion two"
        assert story["parent"] == "COM-1784"
        assert story["state"] == "In Review"
        assert story["created_by"] == "elara"
        assert story["picked_at"] == "2026-12-20T23:00:00Z"
        assert story["finished_at"] is None

    def test_backlog_response_omits_descriptions_and_keeps_list_fields(self, client):
        fields = {
            "title": "Backlog story",
            "state": "Done",
            "priority": 2,
            "parent": "COM-600",
            "labels": ["profile:admin"],
            "url": "https://example.com/story",
            "created_by": "elara",
            "created_at": "2026-12-01T00:00:00Z",
            "started_at": "2026-12-05T08:00:00Z",
            "completed_at": "2026-12-10T09:30:00Z",
            "grooming_started_at": "2026-12-02T00:00:00Z",
            "grooming_completed_at": "2026-12-03T00:00:00Z",
            "picked_by_agent": "homelab",
            "finished_by_agent": "macbook",
        }
        items = [
            {
                **fields,
                "identifier": f"COM-{i}",
                "description": "x" * 2000,
                "qa_findings": "Internal review",
            }
            for i in range(1, 501)
        ]
        backlog = AsyncMock(return_value=items)
        with patch("sophia_routes.get_backlog", new=backlog):
            resp = client.get("/po/backlog")

        backlog.assert_awaited_once_with(compact=True)
        assert resp.status_code == 200
        assert len(resp.content) < 300_000
        result = resp.json()["items"]
        assert {item["identifier"] for item in result} == {
            item["identifier"] for item in items
        }
        for item in result:
            assert "description" not in item
            assert "qa_findings" not in item
            assert {key: item[key] for key in fields} == fields
            assert item["deletable"] is False

    def test_backlog_compact_gzip_negotiation(self, client):
        items = [
            {
                "identifier": f"COM-{i}",
                "title": f"Backlog story {i}",
                "state": "Backlog",
                "labels": ["profile:admin"],
                "created_at": "2026-12-01T00:00:00Z",
            }
            for i in range(5860)
        ]
        with patch("sophia_routes.get_backlog", new=AsyncMock(return_value=items)):
            compressed = client.get("/po/backlog", headers={"Accept-Encoding": "gzip"})
            uncompressed = client.get(
                "/po/backlog", headers={"Accept-Encoding": "identity"}
            )

        assert compressed.status_code == uncompressed.status_code == 200
        assert compressed.headers["content-encoding"] == "gzip"
        assert int(compressed.headers["content-length"]) < 250_000
        assert "content-encoding" not in uncompressed.headers
        assert compressed.json() == uncompressed.json()

    def test_backlog_exposes_epic_groupings(self, client):
        items = [
            {"identifier": "COM-122", "title": "Epic", "parent": None},
            {"identifier": "COM-127", "title": "Story", "parent": "COM-122"},
            {"identifier": "COM-1", "title": "Orphan", "parent": None},
        ]
        with patch("sophia_routes.get_backlog", new=AsyncMock(return_value=items)):
            resp = client.get("/po/backlog")

        assert resp.status_code == 200
        body = resp.json()
        epic = next(epic for epic in body["epics"] if epic["identifier"] == "COM-122")
        assert epic["stories"] == ["COM-127"]
        assert body["orphans"] == ["COM-1"]

    def test_backlog_exposes_main_story_grouping(self, client):
        items = [
            {"identifier": "MAIN-A", "title": "Main A", "parent": None},
            {
                "identifier": "A-1",
                "title": "Child 1",
                "parent": "MAIN-A",
                "state": "Done",
                "priority": 1,
            },
            {
                "identifier": "A-2",
                "title": "Child 2",
                "parent": "MAIN-A",
                "state": "In Progress",
                "priority": 2,
            },
            {"identifier": "ORPHAN", "title": "Standalone", "parent": None},
        ]
        with patch("sophia_routes.get_backlog", new=AsyncMock(return_value=items)):
            resp = client.get("/po/backlog")

        assert resp.status_code == 200
        body = resp.json()
        assert {"epics", "orphans", "items"} <= body.keys()
        main_stories = body["main_stories"]
        assert isinstance(main_stories, list)
        assert len(main_stories) == 1
        main_story = main_stories[0]
        assert main_story["identifier"] == "MAIN-A"
        assert main_story["total_children"] == 2
        assert main_story["done_children"] == 1
        assert main_story["started"] is True
        assert [
            (child["identifier"], child["priority"]) for child in main_story["children"]
        ] == [("A-1", 1), ("A-2", 2)]

    def test_backlog_rejects_mutation_methods(self, client):
        for method in ("post", "put", "patch", "delete"):
            assert getattr(client, method)("/po/backlog").status_code == 405

    def test_backlog_serializes_dates(self, client):
        items = [
            {
                "identifier": "COM-128",
                "title": "S1.2 — Serialize dates",
                "state": "Done",
                "priority": 1,
                "parent": "COM-122",
                "url": "u",
                "created_at": "2026-12-01T00:00:00Z",
                "started_at": "2026-12-05T08:00:00Z",
                "completed_at": "2026-12-10T09:30:00Z",
            }
        ]
        with patch("sophia_routes.get_backlog", new=AsyncMock(return_value=items)):
            resp = client.get("/po/backlog")

        assert resp.status_code == 200
        body = resp.json()
        assert body["items"][0]["created_at"] == "2026-12-01T00:00:00Z"
        assert body["items"][0]["started_at"] == "2026-12-05T08:00:00Z"
        assert body["items"][0]["completed_at"] == "2026-12-10T09:30:00Z"

    def test_upstream_error_returns_502(self, client):
        with patch(
            "sophia_routes.get_backlog",
            new=AsyncMock(side_effect=UpstreamError("boom")),
        ):
            resp = client.get("/po/backlog")

        assert resp.status_code == 502


class TestPoWiki:
    def test_writes_wiki_article(self, client):
        with patch("sophia_routes.put_wiki_article", new=AsyncMock(return_value={})):
            resp = client.post(
                "/po/wiki",
                json={"id": "product/roadmap", "title": "Roadmap", "content": "x"},
            )

        assert resp.status_code == 200
        body = resp.json()
        assert body["id"] == "product/roadmap"
        assert body["updated"] is True

    def test_upstream_error_returns_502(self, client):
        with patch(
            "sophia_routes.put_wiki_article",
            new=AsyncMock(side_effect=UpstreamError("boom")),
        ):
            resp = client.post(
                "/po/wiki", json={"id": "x", "title": "y", "content": "z"}
            )

        assert resp.status_code == 502


class TestPoAuth:
    def _configure(self, monkeypatch):
        monkeypatch.setattr(
            auth.dependencies.settings, "cognito_user_pool_id", "pool-123"
        )
        monkeypatch.setattr(
            auth.dependencies.settings, "cognito_app_client_id", "client-123"
        )

    def test_backlog_missing_token_401(self, client, monkeypatch):
        self._configure(monkeypatch)
        assert client.get("/po/backlog").status_code == 401

    def test_wiki_missing_token_401(self, client, monkeypatch):
        self._configure(monkeypatch)
        resp = client.post("/po/wiki", json={"id": "x", "title": "y", "content": "z"})
        assert resp.status_code == 401

    def test_backlog_admin_token_allowed(self, client, monkeypatch):
        self._configure(monkeypatch)
        claims = SimpleNamespace(cognito_groups=["Admin"])
        with (
            patch(
                "auth.dependencies.verifier.verify", new=AsyncMock(return_value=claims)
            ),
            patch("sophia_routes.get_backlog", new=AsyncMock(return_value=[])),
        ):
            resp = client.get("/po/backlog", headers={"Authorization": "Bearer t"})
        assert resp.status_code == 200


class TestPoSuggestNext:
    def test_returns_suggestion(self, client):
        snapshot = {
            "recommendation": "Pick COM-149 next",
            "backlog": [
                {
                    "identifier": "COM-149",
                    "title": "S1.1",
                    "priority": 2,
                    "epic": "COM-146",
                    "agent": None,
                }
            ],
            "focus_mapped": True,
            "backlog_truncated": True,
            "total_available": 7,
            "computed_at": datetime.now(timezone.utc).isoformat(),
        }
        with patch(
            "sophia_routes.load_suggest_snapshot",
            new=AsyncMock(return_value=snapshot),
        ):
            resp = client.post("/po/suggest-next")

        assert resp.status_code == 200
        body = resp.json()
        assert body["recommendation"] == "Pick COM-149 next"
        assert body["backlog"][0]["identifier"] == "COM-149"
        assert body["backlog_truncated"] is True
        assert body["total_available"] == 7
        assert body["stale"] is False

    def test_missing_snapshot_returns_empty(self, client):
        with patch(
            "sophia_routes.load_suggest_snapshot",
            new=AsyncMock(return_value=None),
        ):
            resp = client.post("/po/suggest-next")

        assert resp.status_code == 200
        body = resp.json()
        assert body["recommendation"] == ""
        assert body["backlog"] == []
        assert body["backlog_truncated"] is False
        assert body["total_available"] == 0
        assert body["computed_at"] is None
        assert body["stale"] is True


class TestPoSuggestImprovements:
    def test_returns_improvements(self, client):
        with patch(
            "sophia_routes.suggest_improvements",
            new=AsyncMock(
                return_value={
                    "improvements": [
                        {"title": "Add X", "description": "", "priority": 3}
                    ]
                }
            ),
        ):
            resp = client.post("/po/suggest-improvements")

        assert resp.status_code == 200
        assert resp.json()["improvements"] == [
            {"title": "Add X", "description": "", "priority": 3, "planning_benefit": ""}
        ]

    def test_upstream_error_502(self, client):
        with patch(
            "sophia_routes.suggest_improvements",
            new=AsyncMock(side_effect=UpstreamError("boom")),
        ):
            resp = client.post("/po/suggest-improvements")

        assert resp.status_code == 502


class TestPoWikiDrift:
    def test_returns_findings(self, client):
        with patch(
            "sophia_routes.detect_drift", new=AsyncMock(return_value={"findings": "x"})
        ):
            resp = client.post("/po/wiki/drift")

        assert resp.status_code == 200
        assert resp.json()["findings"] == "x"

    def test_502(self, client):
        with patch(
            "sophia_routes.detect_drift",
            new=AsyncMock(side_effect=UpstreamError("boom")),
        ):
            resp = client.post("/po/wiki/drift")

        assert resp.status_code == 502


class TestPoCreateStory:
    def test_creates(self, client):
        with patch(
            "sophia_routes.create_story",
            new=AsyncMock(return_value={"identifier": "COM-157", "url": "u"}),
        ) as create_mock:
            resp = client.post(
                "/po/create-story",
                json={
                    "title": "New",
                    "description": "d",
                    "priority": 2,
                    "profile": "vimalmenon",
                },
            )

        assert resp.status_code == 200
        assert resp.json()["identifier"] == "COM-157"
        assert create_mock.await_args.args[-2] == "vimalmenon"
        assert create_mock.await_args.args[-1] == []

    def test_profile_is_optional(self, client):
        with patch(
            "sophia_routes.create_story",
            new=AsyncMock(return_value={"identifier": "COM-158", "url": "u"}),
        ) as create_mock:
            resp = client.post("/po/create-story", json={"title": "New"})

        assert resp.status_code == 200
        create_mock.assert_awaited_once()
        assert create_mock.await_args.args[-2] is None
        assert create_mock.await_args.args[-1] == []

    def test_rejects_an_unknown_profile(self, client):
        with patch("sophia_routes.create_story", new=AsyncMock()) as create_mock:
            resp = client.post(
                "/po/create-story", json={"title": "New", "profile": "mobile"}
            )

        assert resp.status_code == 422
        create_mock.assert_not_awaited()

    def test_502(self, client):
        with patch(
            "sophia_routes.create_story",
            new=AsyncMock(side_effect=UpstreamError("boom")),
        ):
            resp = client.post(
                "/po/create-story", json={"title": "New", "profile": "admin"}
            )

        assert resp.status_code == 502


class TestPoDecision:
    def test_decision(self, client):
        result = {"decision": "denied", "title": "X", "identifier": None}
        with patch("sophia_routes.decide", new=AsyncMock(return_value=result)):
            resp = client.post(
                "/po/decision", json={"title": "X", "decision": "denied"}
            )

        assert resp.status_code == 200
        assert resp.json()["decision"] == "denied"

    def test_502(self, client):
        with patch(
            "sophia_routes.decide", new=AsyncMock(side_effect=UpstreamError("boom"))
        ):
            resp = client.post(
                "/po/decision", json={"title": "X", "decision": "approved"}
            )

        assert resp.status_code == 502


class TestPoNextDecision:
    def test_decision(self, client):
        result = {
            "decision": "approved",
            "title": "COM-127 — X",
            "identifier": "COM-127",
        }
        with patch("sophia_routes.decide_next", new=AsyncMock(return_value=result)):
            resp = client.post(
                "/po/next-story/decision",
                json={"identifier": "COM-127", "title": "X", "decision": "approved"},
            )
        assert resp.status_code == 200
        assert resp.json()["identifier"] == "COM-127"


class TestPoDigest:
    def test_digest(self, client):
        result = {"next": "n", "improvements": "i", "drift": "d"}
        with patch("sophia_routes.digest", new=AsyncMock(return_value=result)):
            resp = client.post("/po/digest")

        assert resp.status_code == 200
        assert resp.json() == result

    def test_502(self, client):
        with patch(
            "sophia_routes.digest", new=AsyncMock(side_effect=UpstreamError("boom"))
        ):
            resp = client.post("/po/digest")

        assert resp.status_code == 502


class TestPoDuplicates:
    def test_returns_suggestions(self, client):
        result = {
            "suggestions": [
                {
                    "identifier": "COM-1",
                    "title": "Build scope update API",
                    "state": "Backlog",
                    "priority": 3,
                    "url": "u",
                    "score": 0.9,
                }
            ]
        }
        with patch(
            "sophia_routes.find_duplicate_stories",
            new=AsyncMock(return_value=result),
        ):
            resp = client.post(
                "/po/duplicates",
                json={"title": "Add scope update API", "description": ""},
            )

        assert resp.status_code == 200
        assert resp.json()["suggestions"][0]["identifier"] == "COM-1"

    def test_upstream_error_returns_502(self, client):
        with patch(
            "sophia_routes.find_duplicate_stories",
            new=AsyncMock(side_effect=UpstreamError("boom")),
        ):
            resp = client.post(
                "/po/duplicates",
                json={"title": "Add scope update API", "description": ""},
            )

        assert resp.status_code == 502


def _epic_story(identifier, parent=None, state="Ready"):
    return {"identifier": identifier, "parent": parent, "state": state}


class TestPrioritizeNearlyDoneEpics:
    def test_com_1012_near_done_beats_com_126(self):
        active = [
            _epic_story("COM-126-X", "COM-126"),
            _epic_story("COM-1012-X", "COM-1012"),
        ]
        backlog = [
            *active,
            *[_epic_story(f"COM-126-D{i}", "COM-126", "Done") for i in range(20)],
            *[_epic_story(f"COM-126-T{i}", "COM-126", "Todo") for i in range(13)],
            *[_epic_story(f"COM-1012-D{i}", "COM-1012", "Done") for i in range(16)],
        ]

        assert _prioritize_nearly_done_epics(active, backlog) == active[::-1]

    def test_tie_break_higher_done_count_first_when_open_equal(self):
        active = [_epic_story("A-X", "A"), _epic_story("B-X", "B")]
        backlog = [
            *active,
            *[_epic_story(f"A-D{i}", "A", "Done") for i in range(2)],
            *[_epic_story(f"B-D{i}", "B", "Done") for i in range(4)],
        ]

        assert _prioritize_nearly_done_epics(active, backlog) == active[::-1]

    def test_tie_break_higher_completion_ratio_first_when_open_and_done_equal(self):
        active = [_epic_story("A-X", "A"), _epic_story("B-X", "B")]
        backlog = [
            *active,
            _epic_story("A-D", "A", " done "),
            _epic_story("A-C", "A", "Canceled"),
            _epic_story("B-D", "B", "Done"),
            _epic_story("B", "B", "Todo"),
            None,
        ]

        assert _prioritize_nearly_done_epics(active, backlog) == active[::-1]

    def test_parentless_stories_keep_stable_existing_order(self):
        active = [_epic_story("P-2"), _epic_story("P-1")]

        assert _prioritize_nearly_done_epics(active, []) == active

    def test_started_main_child_precedence_preserved(self):
        active = [_epic_story("N-X", "N"), _epic_story("S-X", "S")]
        backlog = [
            _epic_story("S-SIB", "S", "In Progress"),
            _epic_story("S-D", "S", "Done"),
            _epic_story("N-T", "N", "Todo"),
            *[_epic_story(f"N-D{i}", "N", "Done") for i in range(9)],
        ]

        assert _prioritize_nearly_done_epics(active, backlog) == active[::-1]
