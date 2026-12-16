"""Tests for shared code-marker constants."""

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
