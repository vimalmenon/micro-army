import asyncio
import random
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import scope_allocation_job as saj
from scope_profiles import DEFAULT_ALLOCATIONS, _validate_allocations


def _story(title, created_at, **overrides):
    return {
        "title": title,
        "labels": [],
        "state": "Todo",
        "parent": None,
        "started_at": None,
        "created_at": created_at,
        **overrides,
    }


def test_attribution_prefix_label_and_unattributed():
    assert saj.attribute_profile(_story("[ADMIN] urgent", "bad")) == "admin"
    assert (
        saj.attribute_profile(_story("website work", "bad", labels=["vimalmenon.com"]))
        == "vimalmenon"
    )
    assert saj.attribute_profile(_story("neutral", "bad")) is None


def test_compute_signals_uses_strict_untouched_boundary():
    now = datetime(2026, 12, 15, tzinfo=timezone.utc)
    boundary = (now - timedelta(days=14)).isoformat()
    backlog = [
        _story("[admin] boundary", boundary),
        _story("[admin] older", (now - timedelta(days=15)).isoformat()),
        _story(
            "[admin] child",
            (now - timedelta(days=30)).isoformat(),
            parent="P-1",
        ),
    ]

    signals = asyncio.run(saj.compute_signals(backlog, now=now))

    assert signals["admin"] == {"open_volume": 2, "untouched_count": 1}


def test_propose_allocations_is_deterministic_and_moves_toward_pressure():
    current = dict(DEFAULT_ALLOCATIONS)
    signals = {
        "admin": {"open_volume": 8, "untouched_count": 8},
        "vimalmenon": {"open_volume": 1, "untouched_count": 0},
        "completeautomate": {"open_volume": 2, "untouched_count": 0},
    }

    first = saj.propose_allocations(current, signals, rng=random.Random(7))
    second = saj.propose_allocations(current, signals, rng=random.Random(7))

    assert first == second
    assert first["admin"] > current["admin"]
    assert first["vimalmenon"] < current["vimalmenon"]


def test_propose_allocations_clamps_and_validates():
    current = {"admin": 80, "vimalmenon": 10, "completeautomate": 10}
    signals = {
        "admin": {"open_volume": 0, "untouched_count": 0},
        "vimalmenon": {"open_volume": 8, "untouched_count": 8},
        "completeautomate": {"open_volume": 1, "untouched_count": 0},
    }

    proposed = saj.propose_allocations(current, signals, rng=random.Random(0))

    assert proposed["vimalmenon"] == 15
    assert _validate_allocations(proposed, current=current) == proposed


def test_run_proposal_job_skip_writes_audit_and_never_applies():
    put_item = AsyncMock(return_value={})
    set_allocations = AsyncMock()
    with patch(
        "scope_allocation_job.get_allocations",
        new=AsyncMock(return_value=dict(DEFAULT_ALLOCATIONS)),
    ), patch(
        "scope_allocation_job.get_backlog",
        new=AsyncMock(return_value=[]),
    ), patch(
        "scope_allocation_job.get_focus",
        new=AsyncMock(return_value=None),
    ), patch(
        "scope_allocation_job.put_item",
        new=put_item,
    ), patch(
        "scope_profiles.set_allocations",
        new=set_allocations,
    ):
        result = asyncio.run(saj.run_proposal_job())

    assert result["status"] == "skipped"
    assert put_item.await_args.args[0] == "scope-allocation-audit"
    assert put_item.await_args.kwargs["kind"] == "proposal-skip"
    set_allocations.assert_not_awaited()


def test_run_proposal_job_proposes_without_applying():
    put_item = AsyncMock(return_value={})
    set_allocations = AsyncMock()
    backlog = [_story("[admin] old", "2026-01-01T00:00:00+00:00")]
    with patch(
        "scope_allocation_job.get_allocations",
        new=AsyncMock(return_value=dict(DEFAULT_ALLOCATIONS)),
    ), patch(
        "scope_allocation_job.get_backlog",
        new=AsyncMock(return_value=backlog),
    ), patch(
        "scope_allocation_job.get_focus",
        new=AsyncMock(return_value=None),
    ), patch(
        "scope_allocation_job.put_item",
        new=put_item,
    ), patch(
        "scope_profiles.set_allocations",
        new=set_allocations,
    ):
        result = asyncio.run(saj.run_proposal_job(rng=random.Random(0)))

    assert result["status"] == "proposed"
    assert put_item.await_args.args[0] == saj.PROPOSALS_APP
    set_allocations.assert_not_awaited()


def test_list_proposals_strips_clio_fields_and_filters():
    items = [
        {"app": saj.PROPOSALS_APP, "id": "p1", "status": "pending"},
        {"app": saj.PROPOSALS_APP, "id": "p2", "status": "rejected"},
    ]
    with patch(
        "scope_allocation_job.query_items",
        new=AsyncMock(return_value=items),
    ):
        proposals = asyncio.run(saj.list_proposals("pending"))

    assert proposals == [{"id": "p1", "status": "pending"}]


def test_propose_allocations_noop_when_focus_unmatched_and_flat():
    current = dict(DEFAULT_ALLOCATIONS)
    signals = {
        "admin": {"open_volume": 0, "untouched_count": 0},
        "vimalmenon": {"open_volume": 0, "untouched_count": 0},
        "completeautomate": {"open_volume": 0, "untouched_count": 0},
    }

    result = saj.propose_allocations(
        current,
        signals,
        focus="something-unrelated",
        rng=random.Random(0),
    )

    assert result is None
