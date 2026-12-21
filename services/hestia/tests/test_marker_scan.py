import asyncio
from copy import deepcopy
from unittest.mock import AsyncMock, MagicMock, patch

import marker_scan
import pytest
from code_markers import MARKERS, SUPPRESSION_MARKERS

SUPPRESSION_SAMPLES = {
    "noqa": (".py", "value = 1  # noqa: E501", "# TODO fix me  # noqa: E501"),
    "type: ignore": (
        ".py",
        "value: int = 1  # type: ignore",
        "# FIXME fix me  # type: ignore",
    ),
    "ts-ignore": (".ts", "// @ts-ignore", "// TODO fix me  // @ts-ignore"),
    "eslint-disable": (
        ".ts",
        "// eslint-disable-next-line",
        "// HACK fix me  // eslint-disable-next-line",
    ),
}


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


@pytest.mark.parametrize("marker", MARKERS)
def test_scan_detects_each_marker(tmp_path, marker):
    repo = tmp_path / "micro-army"
    repo.mkdir()
    text = (
        "# NotImplemented here"
        if marker == "NotImplemented"
        else (f"# {marker} needs attention")
    )
    (repo / "sample.py").write_text(f"{text}\n")

    assert marker_scan.scan_markers(str(tmp_path)) == [
        {
            "repo": "micro-army",
            "file": "micro-army/sample.py",
            "line": 1,
            "marker": marker,
            "text": text,
        }
    ]


@pytest.mark.parametrize("token", SUPPRESSION_MARKERS)
def test_scan_detects_each_suppression_without_a_marker(tmp_path, token):
    suffix, text, _ = SUPPRESSION_SAMPLES[token]
    repo = tmp_path / "micro-army"
    repo.mkdir()
    (repo / f"sample{suffix}").write_text(f"{text}\n")

    assert marker_scan.scan_markers(str(tmp_path)) == []
    assert marker_scan.scan_suppressions(str(tmp_path)) == [
        {
            "repo": "micro-army",
            "file": f"micro-army/sample{suffix}",
            "line": 1,
            "marker": token,
            "text": text,
        }
    ]


@pytest.mark.parametrize("token", SUPPRESSION_MARKERS)
def test_scan_suppresses_markers_on_the_same_line(tmp_path, token):
    suffix, _, text = SUPPRESSION_SAMPLES[token]
    repo = tmp_path / "micro-army"
    repo.mkdir()
    (repo / f"sample{suffix}").write_text(f"{text}\n")

    assert marker_scan.scan_markers(str(tmp_path)) == []
    (suppression,) = marker_scan.scan_suppressions(str(tmp_path))
    assert (suppression["marker"], suppression["line"]) == (token, 1)


def test_scan_distinguishes_suppressed_and_visible_markers(tmp_path):
    repo = tmp_path / "micro-army"
    repo.mkdir()
    (repo / "mixed.py").write_text(
        "# TODO suppressed by noqa  # noqa\n"
        "# FIXME real finding\n"
        "# HACK suppressed by type ignore  # type: ignore\n"
        "# NotImplemented visible\n"
        "# noqa\n"
    )

    markers = marker_scan.scan_markers(str(tmp_path))
    assert len(markers) == 2
    assert {(item["marker"], item["line"]) for item in markers} == {
        ("FIXME", 2),
        ("NotImplemented", 4),
    }

    suppressions = marker_scan.scan_suppressions(str(tmp_path))
    assert len(suppressions) == 3
    assert {(item["marker"], item["line"]) for item in suppressions} == {
        ("noqa", 1),
        ("type: ignore", 3),
        ("noqa", 5),
    }


def test_scan_does_not_suppress_markers_on_adjacent_lines(tmp_path):
    repo = tmp_path / "micro-army"
    repo.mkdir()
    (repo / "sample.py").write_text(
        "# noqa\n# TODO real finding\n# FIXME also real\n# noqa\n"
    )

    markers = marker_scan.scan_markers(str(tmp_path))
    assert {(item["marker"], item["line"]) for item in markers} == {
        ("TODO", 2),
        ("FIXME", 3),
    }


def test_scan_matches_only_whole_word_markers(tmp_path):
    repo = tmp_path / "micro-army"
    repo.mkdir()
    (repo / "sample.py").write_text("# TODOs only\n# TODO standalone\n")

    markers = marker_scan.scan_markers(str(tmp_path))
    assert [(item["marker"], item["line"]) for item in markers] == [("TODO", 2)]


def test_build_marker_counts_initializes_all_marker_repo_groups():
    counts = marker_scan.build_marker_counts([], [])

    assert counts["real"] == counts["suppressed"] == 0
    assert list(counts["by_marker"]) == list(MARKERS)
    assert counts["by_marker"] == dict.fromkeys(MARKERS, 0)
    assert list(counts["by_suppression"]) == list(SUPPRESSION_MARKERS)
    assert counts["by_suppression"] == dict.fromkeys(SUPPRESSION_MARKERS, 0)
    assert counts["by_repo"] == {
        "micro-army": {"real": 0, "suppressed": 0},
        "web": {"real": 0, "suppressed": 0},
    }


def test_build_marker_counts_counts_real_suppressed_by_marker_and_repo():
    markers = [
        {"repo": "micro-army", "marker": "TODO"},
        {"repo": "web", "marker": "FIXME"},
        {"repo": "micro-army", "marker": "TODO"},
    ]
    suppressions = [
        {"repo": "micro-army", "marker": "noqa"},
        {"repo": "web", "marker": "ts-ignore"},
        {"repo": "web", "marker": "ts-ignore"},
    ]
    original = deepcopy((markers, suppressions))

    assert marker_scan.build_marker_counts(markers, suppressions) == {
        "real": 3,
        "suppressed": 3,
        "by_marker": {"TODO": 2, "FIXME": 1, "HACK": 0, "NotImplemented": 0},
        "by_suppression": {
            "noqa": 1,
            "ts-ignore": 2,
            "eslint-disable": 0,
            "type: ignore": 0,
        },
        "by_repo": {
            "micro-army": {"real": 2, "suppressed": 1},
            "web": {"real": 1, "suppressed": 2},
        },
    }
    assert (markers, suppressions) == original


def test_build_marker_counts_handles_unknown_marker_and_repo():
    counts = marker_scan.build_marker_counts(
        [{"repo": "other", "marker": "NEW"}],
        [{"repo": "third", "marker": "skip-this"}],
    )

    assert counts["by_marker"]["NEW"] == 1
    assert counts["by_suppression"]["skip-this"] == 1
    assert counts["by_repo"]["other"] == {"real": 1, "suppressed": 0}
    assert counts["by_repo"]["third"] == {"real": 0, "suppressed": 1}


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
