"""Tests for phases.py (phase state machine)."""

from phases import PHASES, can_advance, can_go_back, is_valid_phase, next_phase


def test_next_phase():
    assert next_phase("idea") == "research"
    assert next_phase("research") == "outline"
    assert next_phase("ready") == "done"
    assert next_phase("done") is None
    assert next_phase("nonsense") is None


def test_can_advance():
    assert can_advance("idea") is True
    assert can_advance("ready") is True
    assert can_advance("done") is False


def test_can_go_back():
    assert can_go_back("research") is True
    assert can_go_back("idea") is False


def test_is_valid_phase():
    assert is_valid_phase("draft") is True
    assert is_valid_phase("nonsense") is False
    assert all(is_valid_phase(p) for p in PHASES)
