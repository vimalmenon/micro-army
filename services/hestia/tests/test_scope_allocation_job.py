import asyncio
import logging
import random
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import DEFAULT, AsyncMock, Mock, patch

import pytest
import scope_allocation_apply as saa
import scope_allocation_job as saj
from scope_profiles import DEFAULT_ALLOCATIONS, _validate_allocations


def _story(title, created_at, **overrides):
    labels = list(overrides.pop("labels", []))
    # Older fixtures used the retired [name] title prefix; translate it to the
    # canonical profile label so allocation fixtures remain labelled stories.
    lowered = title.casefold()
    if not any(label.startswith("profile:") for label in labels):
        for profile in ("admin", "completeautomate", "vimalmenon"):
            if lowered.startswith(f"[{profile}]"):
                labels.append(f"profile:{profile}")
                break
    return {
        "title": title,
        "labels": labels,
        "state": "Todo",
        "parent": None,
        "started_at": None,
        "created_at": created_at,
        **overrides,
    }


def test_attribution_label_primary_website_fallback_and_prefix_retired():
    # The [name] title prefix is retired for allocation attribution.
    assert saj.attribute_profile({"title": "[ADMIN] urgent", "labels": []}) is None
    assert (
        saj.attribute_profile(_story("urgent", "bad", labels=["profile:admin"]))
        == "admin"
    )
    assert (
        saj.attribute_profile(
            _story(
                "[vimalmenon] conflicting prefix",
                "bad",
                labels=["profile:admin"],
            )
        )
        == "admin"
    )
    assert (
        saj.attribute_profile(_story("website work", "bad", labels=["vimalmenon.com"]))
        is None
    )
    assert (
        saj.attribute_profile(
            _story(
                "profile beats website",
                "bad",
                labels=["profile:admin", "vimalmenon.com"],
            )
        )
        == "admin"
    )
    assert saj.attribute_profile(_story("neutral", "bad", labels=[])) is None


def test_compute_signals_counts_labelled_story_without_prefix():
    now = datetime(2026, 12, 15, tzinfo=timezone.utc)
    created_at = (now - timedelta(days=1)).isoformat()
    backlog = [
        _story("labelled, no prefix", created_at, labels=["profile:admin"]),
        _story("neutral no label", created_at),
        _story("website fallback", created_at, labels=["vimalmenon.com"]),
    ]

    signals = asyncio.run(saj.compute_signals(backlog, now=now))

    assert signals["admin"]["open_volume"] == 1
    assert signals["vimalmenon"]["open_volume"] == 0
    assert signals["unattributed"] == 2
    assert signals["neutral_count"] == 2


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


@pytest.mark.parametrize("days_old, expected_volume", [(1, 1), (30, 1), (31, 0)])
def test_compute_signals_filters_created_window(days_old, expected_volume):
    now = datetime(2026, 12, 15, tzinfo=timezone.utc)
    created_at = (now - timedelta(days=days_old)).isoformat()
    backlog = [_story("[admin] work", created_at), _story("neutral", created_at)]

    signals = asyncio.run(saj.compute_signals(backlog, now=now))

    assert signals["admin"]["open_volume"] == expected_volume
    assert signals["unattributed"] == expected_volume


def test_compute_signals_accepts_custom_created_window():
    now = datetime(2026, 12, 15)
    backlog = [_story("[admin] work", "2026-12-14T23:59:59Z")]

    signals = asyncio.run(saj.compute_signals(backlog, now=now, created_window_days=0))

    assert signals["admin"]["open_volume"] == 0


@pytest.mark.parametrize(
    "overrides",
    [
        {"state": "Done"},
        {"labels": ["EPIC"]},
        {"labels": ["Split-Epic"]},
        {"identifier": "P-1"},
        {"type": "Epic"},
        {"kind": "EPIC"},
    ],
)
def test_compute_signals_excludes_terminal_stories_and_epics(overrides):
    now = datetime(2026, 12, 15, tzinfo=timezone.utc)
    backlog = [
        _story("[admin] work", now.isoformat(), **overrides),
        _story("[admin] child", now.isoformat(), parent="P-1", state="Done"),
    ]

    signals = asyncio.run(saj.compute_signals(backlog, now=now))

    assert signals["admin"]["open_volume"] == 0


def test_compute_signals_skips_invalid_or_missing_created_at():
    now = datetime(2026, 12, 15, tzinfo=timezone.utc)
    missing = _story("[admin] missing", None)
    del missing["created_at"]
    backlog = [
        _story("[admin] malformed", "not-a-date"),
        _story("neutral", ""),
        _story("[admin] invalid UTC date", "0001-01-01T00:00:00+01:00"),
        missing,
    ]

    signals = asyncio.run(saj.compute_signals(backlog, now=now))

    assert signals["admin"]["open_volume"] == 0
    assert signals["unattributed"] == 0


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
    created_at = (datetime.now(timezone.utc) - timedelta(days=15)).isoformat()
    backlog = [_story("[admin] old", created_at)]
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


def test_run_proposal_job_passes_explicit_seeded_rng_to_propose_allocations():
    assert saj.PROPOSAL_JOB_SEED == 0
    backlog = [_story("[admin] work", datetime.now(timezone.utc).isoformat())]

    def check_seed(*args, rng, **kwargs):
        # Check before the wrapped planner draws from the RNG.
        assert isinstance(rng, random.Random)
        assert rng.getstate() == random.Random(0).getstate()
        return DEFAULT

    spy = Mock(wraps=saj.propose_allocations, side_effect=check_seed)
    with patch(
        "scope_allocation_job.get_allocations",
        new=AsyncMock(return_value=dict(DEFAULT_ALLOCATIONS)),
    ), patch(
        "scope_allocation_job.get_backlog", new=AsyncMock(return_value=backlog)
    ), patch(
        "scope_allocation_job.get_focus", new=AsyncMock(return_value=None)
    ), patch(
        "scope_allocation_job.put_item", new_callable=AsyncMock
    ) as put_item, patch(
        "scope_allocation_job.propose_allocations", new=spy
    ):
        result = asyncio.run(saj.run_proposal_job())

    spy.assert_called_once()
    assert result["status"] == "proposed"
    put_item.assert_awaited_once()
    assert put_item.await_args.args == (saj.PROPOSALS_APP, result["proposal_id"])


def test_record_proposal_puts_full_doc_to_proposals_app(caplog):
    current = dict(DEFAULT_ALLOCATIONS)
    proposed = {**current, "admin": 25, "vimalmenon": 25}
    signals = {"admin": {"open_volume": 1, "untouched_count": 0}}
    with caplog.at_level(logging.INFO, logger="scope_allocation_job"), patch(
        "scope_allocation_job.put_item", new_callable=AsyncMock
    ) as put_item:
        doc = asyncio.run(
            saj.record_proposal(proposed, current, "Backlog pressure", signals)
        )

    proposal_id = doc["id"]
    assert proposal_id.startswith("proposal-")
    put_item.assert_awaited_once_with(
        "scope-allocation-proposals",
        proposal_id,
        id=proposal_id,
        status="pending",
        proposed=proposed,
        current=current,
        rationale="Backlog pressure",
        signal_snapshot=signals,
        actor="allocation-job",
        created_at=doc["created_at"],
    )
    assert f"allocation proposal written: {proposal_id}" in caplog.messages


def test_record_proposal_persists_snake_case_fields_and_iso_timestamp():
    with patch("scope_allocation_job.put_item", new_callable=AsyncMock) as put_item:
        asyncio.run(
            saj.record_proposal(
                {**DEFAULT_ALLOCATIONS, "admin": 25, "vimalmenon": 25},
                dict(DEFAULT_ALLOCATIONS),
                "Backlog pressure",
                {"admin": {"open_volume": 1, "untouched_count": 0}},
            )
        )

    assert saj.PROPOSALS_APP == "scope-allocation-proposals"
    put_item.assert_awaited_once()
    assert put_item.await_args.args[0] == saj.PROPOSALS_APP
    kwargs = put_item.await_args.kwargs
    assert set(kwargs) == {
        "id",
        "status",
        "proposed",
        "current",
        "rationale",
        "signal_snapshot",
        "actor",
        "created_at",
    }
    assert all(re.fullmatch(r"[a-z][a-z0-9_]*", key) for key in kwargs)

    created_at = kwargs["created_at"]
    parsed = datetime.fromisoformat(created_at.replace("Z", "+00:00"))
    assert parsed.tzinfo is not None
    assert abs((datetime.now(timezone.utc) - parsed).total_seconds()) < 120


def test_job_module_and_scheduled_path_do_not_import_set_allocations():
    src = Path(__file__).resolve().parents[1] / "src"
    assert "set_allocations" not in (src / "scope_allocation_job.py").read_text()
    main_source = (src / "main.py").read_text()
    assert not any(
        "import" in line and "set_allocations" in line
        for line in main_source.splitlines()
    )
    assert "scope_allocation_job import run_proposal_job" in main_source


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


def test_get_proposal_returns_matching_proposal_and_raises_when_absent():
    proposal = {"id": "p1", "status": "pending"}
    with patch(
        "scope_allocation_job.list_proposals",
        new=AsyncMock(return_value=[proposal]),
    ):
        assert asyncio.run(saj._get_proposal("p1")) == proposal
        with pytest.raises(ValueError, match="proposal missing not found"):
            asyncio.run(saj._get_proposal("missing"))


def test_mark_proposal_status_rewrites_proposal():
    proposal = {"id": "p1", "status": "pending"}
    put_item = AsyncMock(return_value={})
    with patch(
        "scope_allocation_job.list_proposals",
        new=AsyncMock(return_value=[proposal]),
    ), patch(
        "scope_allocation_job.put_item",
        new=put_item,
    ):
        result = asyncio.run(saj.mark_proposal_status("p1", "applied"))

    assert result["status"] == "applied"
    assert isinstance(result["updated_at"], str)
    assert put_item.await_args.args[:2] == (saj.PROPOSALS_APP, "p1")
    assert put_item.await_args.kwargs["status"] == "applied"
    assert isinstance(put_item.await_args.kwargs["updated_at"], str)


def test_apply_proposal_coerces_string_values_and_marks_applied():
    proposal = {
        "id": "p1",
        "status": "pending",
        "proposed": {
            "admin": "25",
            "vimalmenon": "25",
            "completeautomate": "50",
        },
    }
    set_allocations = AsyncMock()
    with patch(
        "scope_allocation_job.list_proposals",
        new=AsyncMock(
            side_effect=[
                [proposal],
                [{**proposal, "status": "pending"}],
            ]
        ),
    ), patch(
        "scope_allocation_apply.set_allocations",
        new=set_allocations,
    ), patch(
        "scope_allocation_job.put_item",
        new=AsyncMock(return_value={}),
    ):
        result = asyncio.run(saa.apply_proposal("p1"))

    assert set_allocations.await_args.args[0] == {
        "admin": 25,
        "vimalmenon": 25,
        "completeautomate": 50,
    }
    assert result["status"] == "applied"


def test_apply_proposal_rejects_non_pending_without_applying():
    proposal = {"id": "p1", "status": "rejected"}
    set_allocations = AsyncMock()
    with patch(
        "scope_allocation_job.list_proposals",
        new=AsyncMock(return_value=[proposal]),
    ), patch(
        "scope_allocation_apply.set_allocations",
        new=set_allocations,
    ):
        with pytest.raises(ValueError, match="proposal p1 is not pending"):
            asyncio.run(saa.apply_proposal("p1"))

    set_allocations.assert_not_awaited()


def test_apply_proposal_rejects_malformed_proposed_map():
    proposal = {"id": "p1", "status": "pending", "proposed": {}}
    with patch(
        "scope_allocation_job.list_proposals",
        new=AsyncMock(return_value=[proposal]),
    ), patch(
        "scope_allocation_apply.set_allocations", new_callable=AsyncMock
    ) as set_allocations:
        with pytest.raises(
            ValueError, match="proposal p1 has a malformed proposed map"
        ):
            asyncio.run(saa.apply_proposal("p1"))

    set_allocations.assert_not_awaited()


def test_reject_proposal_marks_rejected_without_applying():
    proposal = {"id": "p1", "status": "pending"}
    set_allocations = AsyncMock()
    with patch(
        "scope_allocation_job.list_proposals",
        new=AsyncMock(return_value=[proposal]),
    ), patch(
        "scope_allocation_apply.set_allocations",
        new=set_allocations,
    ), patch(
        "scope_allocation_job.put_item",
        new=AsyncMock(return_value={}),
    ):
        result = asyncio.run(saj.reject_proposal("p1"))

    assert result["status"] == "rejected"
    set_allocations.assert_not_awaited()


def test_run_proposal_job_persists_proposal_with_expected_keys_and_no_apply():
    stored = {
        "profiles": {"admin": {"name": "admin"}},
        "allocations": {"admin": 20, "vimalmenon": 30, "completeautomate": 50},
        "active_profile": "admin",
        "version": 1,
    }
    get_item = AsyncMock(return_value=stored)
    put_item = AsyncMock(return_value={})
    set_allocations = AsyncMock()
    created_at = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    backlog = [
        _story("[admin] work one", created_at),
        _story("[admin] work two", created_at),
    ]

    with (
        patch("scope_profiles.get_item", new=get_item),
        patch("scope_allocation_job.get_backlog", new=AsyncMock(return_value=backlog)),
        patch("scope_allocation_job.get_focus", new=AsyncMock(return_value=None)),
        patch("scope_allocation_job.put_item", new=put_item),
        patch("scope_profiles.set_allocations", new=set_allocations),
    ):
        result = asyncio.run(saj.run_proposal_job(rng=random.Random(3)))

    assert result["status"] == "proposed"
    assert get_item.await_count >= 1
    assert put_item.await_count == 1
    call = put_item.await_args
    assert call.args[0] == saj.PROPOSALS_APP == "scope-allocation-proposals"
    assert call.args[1] == result["proposal_id"]
    assert set(call.kwargs) == {
        "id",
        "status",
        "proposed",
        "current",
        "rationale",
        "signal_snapshot",
        "actor",
        "created_at",
    }
    assert call.kwargs["id"] == result["proposal_id"]
    assert call.kwargs["status"] == "pending"
    assert call.kwargs["proposed"] == result["proposed"]
    assert call.kwargs["current"] == stored["allocations"]
    assert call.kwargs["actor"] == "allocation-job"
    assert isinstance(call.kwargs["created_at"], str)
    set_allocations.assert_not_awaited()
    set_allocations.assert_not_called()
    assert "set_allocations" not in vars(saj)
    assert not hasattr(saj, "set_allocations")


def test_run_proposal_job_same_seed_repeats_identical_proposed_map():
    stored = {
        "profiles": {"admin": {"name": "admin"}},
        "allocations": {"admin": 20, "vimalmenon": 30, "completeautomate": 50},
        "active_profile": "admin",
        "version": 1,
    }
    created_at = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    backlog = [
        _story("[admin] work one", created_at),
        _story("[admin] work two", created_at),
        _story("[admin] work three", created_at),
        _story("[completeautomate] work", created_at),
        _story("[vimalmenon] work", created_at),
    ]

    def run_once():
        get_item = AsyncMock(return_value=stored)
        put_item = AsyncMock(return_value={})
        get_backlog = AsyncMock(return_value=backlog)
        get_focus = AsyncMock(return_value=None)
        set_allocations = AsyncMock()
        with (
            patch("scope_profiles.get_item", new=get_item),
            patch("scope_allocation_job.get_backlog", new=get_backlog),
            patch("scope_allocation_job.get_focus", new=get_focus),
            patch("scope_allocation_job.put_item", new=put_item),
            patch("scope_profiles.set_allocations", new=set_allocations),
        ):
            result = asyncio.run(saj.run_proposal_job(rng=random.Random(11)))

        set_allocations.assert_not_awaited()
        return result, put_item

    first, first_put = run_once()
    second, second_put = run_once()

    assert first["status"] == second["status"] == "proposed"
    assert first["proposed"] == second["proposed"] != stored["allocations"]
    assert (
        first_put.await_args.kwargs["proposed"]
        == second_put.await_args.kwargs["proposed"]
        == first["proposed"]
    )
