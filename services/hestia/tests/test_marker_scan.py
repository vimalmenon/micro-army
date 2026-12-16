import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import marker_scan
import pytest
from code_markers import MARKERS, SUPPRESSION_MARKERS


def test_scan_returns_empty_when_repo_root_invalid():
    assert marker_scan.scan_markers("/nonexistent/path/xyz") == []


def test_scan_suppressions_returns_empty_when_repo_root_invalid():
    assert marker_scan.scan_suppressions("/nonexistent/path/xyz") == []


def test_scan_parses_grep_output(tmp_path):
    repo = tmp_path / "micro-army"
    repo.mkdir()
    (repo / "a.py").write_text("# TODO fix this\n")

    result = marker_scan.scan_markers(str(tmp_path))

    assert any(m["marker"] == MARKERS[0] and m["file"].endswith("a.py") for m in result)
    assert all({"repo", "file", "line", "marker", "text"} <= m.keys() for m in result)


def test_scan_suppressions_parses_grep_output(tmp_path):
    micro_army = tmp_path / "micro-army"
    web = tmp_path / "web"
    micro_army.mkdir()
    web.mkdir()
    (micro_army / "a.py").write_text(
        "value = 1  # noqa: E501\nother: int = 1  # type: ignore\n"
    )
    (web / "b.ts").write_text("// @ts-ignore\n")

    result = marker_scan.scan_suppressions(str(tmp_path))

    assert {item["marker"] for item in result} >= {"noqa", "type: ignore", "ts-ignore"}
    assert all(item["marker"] in SUPPRESSION_MARKERS for item in result)
    assert all(
        {"repo", "file", "line", "marker", "text"} <= item.keys() for item in result
    )
    assert any(
        item["repo"] == "micro-army"
        and item["file"].endswith("a.py")
        and item["marker"] == "noqa"
        for item in result
    )
    assert any(
        item["repo"] == "micro-army"
        and item["file"].endswith("a.py")
        and item["marker"] == "type: ignore"
        for item in result
    )
    assert any(
        item["repo"] == "web"
        and item["file"].endswith("b.ts")
        and item["marker"] == "ts-ignore"
        for item in result
    )


def test_scan_markers_does_not_include_suppressions(tmp_path):
    repo = tmp_path / "micro-army"
    repo.mkdir()
    (repo / "a.py").write_text("# TODO fix\n# noqa\n")

    result = marker_scan.scan_markers(str(tmp_path))

    assert [item["marker"] for item in result] == ["TODO"]


def test_markers_endpoint_returns_markers_and_suppressions(client, admin_headers):
    marker = {
        "repo": "micro-army",
        "file": "a.py",
        "line": 1,
        "marker": "TODO",
        "text": "x",
    }
    suppression = {
        "repo": "web",
        "file": "b.ts",
        "line": 2,
        "marker": "ts-ignore",
        "text": "y",
    }
    with (
        patch("sophia_routes.scan_markers", return_value=[marker]),
        patch("sophia_routes.scan_suppressions", return_value=[suppression]),
    ):
        response = client.get("/api/v1/code/markers", headers=admin_headers)

    assert response.status_code == 200
    body = response.json()
    assert body["count"] == 1
    assert body["items"] == [marker]
    assert body["suppressions"] == [suppression]


def test_markers_endpoint_requires_admin(client, non_admin_headers):
    with patch("sophia_routes.scan_markers", return_value=[]):
        response = client.get("/api/v1/code/markers", headers=non_admin_headers)

    assert response.status_code == 403


def test_markers_endpoint_allows_admin(client, admin_headers):
    with (
        patch("sophia_routes.scan_markers", return_value=[]),
        patch("sophia_routes.scan_suppressions", return_value=[]),
    ):
        response = client.get("/api/v1/code/markers", headers=admin_headers)

    assert response.status_code == 200


def test_marker_story_title_format():
    marker = {"marker": MARKERS[0], "file": "x.py", "line": 5, "text": "t", "repo": "r"}

    assert marker_scan.marker_story_title(marker) == f"Resolve {MARKERS[0]} in x.py:5"


def test_dedupe_drops_existing():
    marker = {"marker": MARKERS[0], "file": "x.py", "line": 5, "text": "t", "repo": "r"}
    backlog = [{"title": marker_scan.marker_story_title(marker)}]

    assert marker_scan.dedupe_markers([marker], backlog) == []


def test_dedupe_normalizes_whitespace_case():
    marker = {"marker": MARKERS[0], "file": "x.py", "line": 5, "text": "t", "repo": "r"}
    title = marker_scan.marker_story_title(marker)
    backlog = [{"title": "  " + title.upper() + "  "}]

    assert marker_scan.dedupe_markers([marker], backlog) == []


def test_emit_creates_stories():
    m1 = {"marker": MARKERS[0], "file": "a.py", "line": 1, "text": "one", "repo": "r"}
    m2 = {"marker": MARKERS[1], "file": "b.py", "line": 2, "text": "two", "repo": "r"}
    scan_mock = MagicMock(return_value=[m1, m2])

    with (
        patch.object(marker_scan, "scan_markers", new=scan_mock),
        patch("po.create_story", new=AsyncMock(return_value={"identifier": "COM-9"})),
    ):
        result = asyncio.run(
            marker_scan.emit_marker_stories([], repo_root="x", limit=10)
        )

    assert result["scanned"] == 2
    assert len(result["created"]) == 2
    assert result["created"][0]["identifier"] == "COM-9"


def test_emit_skips_existing():
    marker = {
        "marker": MARKERS[0],
        "file": "a.py",
        "line": 1,
        "text": "one",
        "repo": "r",
    }
    backlog = [{"title": marker_scan.marker_story_title(marker)}]

    with (
        patch.object(marker_scan, "scan_markers", return_value=[marker]),
        patch("po.create_story", new=AsyncMock()),
    ):
        result = asyncio.run(marker_scan.emit_marker_stories(backlog))

    assert result["created"] == []
    assert result["skipped_existing"] == 1


def test_emit_fail_soft_per_create():
    marker = {
        "marker": MARKERS[0],
        "file": "a.py",
        "line": 1,
        "text": "one",
        "repo": "r",
    }

    with (
        patch.object(marker_scan, "scan_markers", return_value=[marker]),
        patch("po.create_story", new=AsyncMock(side_effect=Exception("boom"))),
    ):
        result = asyncio.run(marker_scan.emit_marker_stories([], limit=10))

    assert result["created"] == []
