import inspect
from datetime import datetime, timedelta

import pytest

import models

FIXED_ISO = "2026-12-19T05:08:42+00:00"
EXISTING_ISO = "2026-12-18T09:00:00+00:00"


def test_compute_grooming_timestamps_annotations():
    signature = inspect.signature(models.compute_grooming_timestamps, eval_str=True)

    assert {name: param.annotation for name, param in signature.parameters.items()} == {
        "previous_state": str | None,
        "new_state": str,
        "grooming_started_at": str | None,
        "grooming_completed_at": str | None,
    }
    assert signature.return_annotation == dict[str, str]


def test_entering_grooming_sets_start_timestamp(monkeypatch):
    monkeypatch.setattr(models, "_now", lambda: FIXED_ISO)

    updates = models.compute_grooming_timestamps("Todo", "Grooming", None, None)

    assert updates == {"grooming_started_at": FIXED_ISO}
    assert datetime.fromisoformat(
        updates["grooming_started_at"]
    ).utcoffset() == timedelta(0)


@pytest.mark.parametrize("grooming_completed_at", [None, EXISTING_ISO])
def test_leaving_grooming_sets_completion_timestamp(monkeypatch, grooming_completed_at):
    monkeypatch.setattr(models, "_now", lambda: FIXED_ISO)

    updates = models.compute_grooming_timestamps(
        "Grooming", "Done", None, grooming_completed_at
    )

    assert updates == {"grooming_completed_at": FIXED_ISO}


def test_unrelated_transition_returns_no_updates():
    assert models.compute_grooming_timestamps("Todo", "In Progress", None, None) == {}


@pytest.mark.parametrize("grooming_started_at", [None, EXISTING_ISO])
def test_grooming_to_grooming_returns_no_updates(grooming_started_at):
    assert (
        models.compute_grooming_timestamps(
            "Grooming", "Grooming", grooming_started_at, None
        )
        == {}
    )


def test_reentering_grooming_preserves_existing_start_timestamp():
    assert (
        models.compute_grooming_timestamps("Todo", "Grooming", EXISTING_ISO, None) == {}
    )
