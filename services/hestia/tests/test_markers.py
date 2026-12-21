"""Tests for shared code-marker constants and the scan response."""

from unittest.mock import patch

import code_analysis
import code_markers
import marker_scan


def test_marker_scan_uses_code_markers():
    assert marker_scan.MARKERS == code_markers.CODE_MARKERS


def test_code_analysis_gather_markers_combines_marker_groups():
    assert (
        code_analysis.GATHER_MARKERS
        == code_markers.CODE_MARKERS + code_markers.SUPPRESSION_MARKERS
    )


def test_suppression_markers():
    assert code_markers.SUPPRESSION_MARKERS == (
        "noqa",
        "ts-ignore",
        "eslint-disable",
        "type: ignore",
    )


def test_markers_remain_backward_compatible():
    assert code_markers.MARKERS == ("TODO", "FIXME", "HACK", "NotImplemented")


def test_marker_groups_are_nonempty_unique_tuples():
    for markers in (code_markers.MARKERS, code_markers.SUPPRESSION_MARKERS):
        assert isinstance(markers, tuple)
        assert markers
        assert len(set(markers)) == len(markers)


def test_marker_groups_are_disjoint():
    assert set(code_markers.MARKERS).isdisjoint(code_markers.SUPPRESSION_MARKERS)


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
    assert body["counts"] == {
        "real": 1,
        "suppressed": 1,
        "by_marker": {"TODO": 1, "FIXME": 0, "HACK": 0, "NotImplemented": 0},
        "by_suppression": {
            "noqa": 0,
            "ts-ignore": 1,
            "eslint-disable": 0,
            "type: ignore": 0,
        },
        "by_repo": {
            "micro-army": {"real": 1, "suppressed": 0},
            "web": {"real": 0, "suppressed": 1},
        },
    }


def test_markers_endpoint_fails_soft_on_scan_error(client, admin_headers):
    with patch("sophia_routes.scan_markers", side_effect=RuntimeError("boom")):
        response = client.get("/api/v1/code/markers", headers=admin_headers)

    assert response.status_code == 502
    assert response.json()["detail"] == "Code marker scan failed"
