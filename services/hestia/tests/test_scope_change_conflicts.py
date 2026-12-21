"""Tests for scope change request duplicate and conflict detection."""

import asyncio
from unittest.mock import AsyncMock, patch

import scope_change_conflicts as conflicts
import scope_change_request as scr


def _scope(**overrides):
    scope = {
        "version": 1,
        "scope_text": "current scope",
        "in_scope": ["alpha", "beta"],
        "out_of_scope": ["z"],
        "history": [],
        "updated_by": "admin",
        "updated_at": "2025",
    }
    scope.update(overrides)
    return scope


def _request(request_id="scr-open", status="Submitted", **overrides):
    request = {
        "id": request_id,
        "status": status,
        "proposed_scope_text": "proposed scope text covering alpha and beta",
        "proposed_in_scope": ["alpha", "beta"],
        "proposed_out_of_scope": ["z"],
    }
    request.update(overrides)
    return request


def test_detect_flags_identical_open_request_as_duplicate():
    result = conflicts.detect_scope_change_conflicts(
        "proposed scope text covering alpha and beta",
        ["Alpha", "beta"],
        ["z"],
        _scope(),
        [_request()],
        [],
    )

    assert result["conflicts"] == []
    assert result["duplicate_candidates"] == [
        {
            "request_id": "scr-open",
            "status": "Submitted",
            "similarity": 1.0,
            "reasons": ["identical_scope_lists", "identical_scope_text"],
            "shared_in_scope": ["alpha", "beta"],
            "shared_out_of_scope": ["z"],
        }
    ]


def test_detect_ignores_closed_requests_and_flags_similar_overlap():
    closed = _request("scr-done", status="Approved")
    similar = _request(
        "scr-similar",
        status="under review",
        proposed_scope_text="completely different words",
        proposed_in_scope=["alpha", "beta", "gamma", "delta", "epsilon"],
        proposed_out_of_scope=["z"],
    )
    result = conflicts.detect_scope_change_conflicts(
        "completely different words two",
        ["alpha", "beta", "gamma", "delta", "zeta"],
        ["z"],
        _scope(),
        [closed, similar],
        [],
    )

    assert len(result["duplicate_candidates"]) == 1
    duplicate = result["duplicate_candidates"][0]
    assert duplicate["request_id"] == "scr-similar"
    assert duplicate["reasons"] == ["overlapping_scope_entries"]
    assert duplicate["similarity"] == 0.83
    assert duplicate["shared_in_scope"] == ["alpha", "beta", "delta", "gamma"]


def test_detect_flags_open_request_opposing_scope():
    other = _request(
        "scr-opposed",
        status="Draft",
        proposed_scope_text="unrelated",
        proposed_in_scope=["alpha"],
        proposed_out_of_scope=["z", "beta"],
    )
    result = conflicts.detect_scope_change_conflicts(
        "new text",
        ["alpha", "beta"],
        ["z"],
        _scope(),
        [other],
        [],
    )

    assert result["duplicate_candidates"] == []
    assert result["conflicts"] == [
        {
            "kind": "open_request_conflict",
            "request_id": "scr-opposed",
            "entry": "beta",
            "field": "proposed_in_scope",
            "other_field": "proposed_out_of_scope",
            "feature": None,
            "story_ids": [],
            "message": (
                "Open request scr-opposed marks 'beta' out of scope, "
                "but this request adds it in scope."
            ),
        }
    ]

    reverse = conflicts.detect_scope_change_conflicts(
        "new text",
        ["alpha"],
        ["z", "gamma"],
        _scope(),
        [
            _request(
                "scr-adds-gamma",
                proposed_scope_text="other",
                proposed_in_scope=["alpha", "gamma"],
                proposed_out_of_scope=["z"],
            )
        ],
        [],
    )
    assert reverse["conflicts"] == [
        {
            "kind": "open_request_conflict",
            "request_id": "scr-adds-gamma",
            "entry": "gamma",
            "field": "proposed_out_of_scope",
            "other_field": "proposed_in_scope",
            "feature": None,
            "story_ids": [],
            "message": (
                "Open request scr-adds-gamma adds 'gamma' in scope, "
                "but this request marks it out of scope."
            ),
        }
    ]


def test_detect_flags_active_story_conflicts_for_removed_and_new_out_entries():
    backlog = [
        {
            "identifier": "COM-1",
            "state": "In Progress",
            "title": "[admin] beta work",
            "labels": [],
        },
        {
            "identifier": "COM-2",
            "state": "Done",
            "title": "[admin] beta done",
            "labels": [],
        },
        {
            "identifier": "COM-3",
            "state": "Todo",
            "title": "[vimalmenon] gamma rollout",
            "labels": [],
        },
        {
            "identifier": "COM-4",
            "state": "In Review",
            "title": "zz deploy",
            "labels": [],
        },
    ]
    result = conflicts.detect_scope_change_conflicts(
        "scope",
        ["alpha"],
        ["z", "beta", "gamma"],
        _scope(),
        [],
        backlog,
    )

    assert result["duplicate_candidates"] == []
    assert len(result["conflicts"]) == 2
    beta = next(
        conflict for conflict in result["conflicts"] if conflict["feature"] == "beta"
    )
    assert beta["kind"] == "active_story_conflict"
    assert beta["story_ids"] == ["COM-1"]
    assert "conflicts with 1 active story: COM-1" in beta["message"]
    gamma = next(
        conflict for conflict in result["conflicts"] if conflict["feature"] == "gamma"
    )
    assert gamma["story_ids"] == ["COM-3"]
    assert "conflicts with 1 active story: COM-3" in gamma["message"]


def test_detect_does_not_reflag_entries_already_out_of_scope():
    backlog = [
        {"identifier": "COM-1", "state": "In Progress", "title": "z work", "labels": []}
    ]
    result = conflicts.detect_scope_change_conflicts(
        "scope", ["alpha", "beta"], ["z"], _scope(), [], backlog
    )

    assert result == {"duplicate_candidates": [], "conflicts": []}


def test_detect_handles_malformed_inputs():
    result = conflicts.detect_scope_change_conflicts(
        None,
        ["", "  ", None, 42, "alpha"],
        "not-a-list",
        {"in_scope": "oops", "out_of_scope": None},
        [None, {}, {"id": None}, {"id": "r", "status": None}],
        [None, {"identifier": None, "state": "Todo"}],
    )

    assert result == {"duplicate_candidates": [], "conflicts": []}


def test_detect_dedupes_removed_and_new_out_feature_conflicts():
    backlog = [
        {"identifier": "COM-1", "state": "Todo", "title": "beta work", "labels": []}
    ]
    result = conflicts.detect_scope_change_conflicts(
        "scope",
        ["alpha"],
        ["z", "beta"],
        _scope(),
        [],
        backlog,
    )

    assert [conflict["feature"] for conflict in result["conflicts"]] == ["beta"]


def test_create_change_request_persists_intake_detection_and_is_fail_soft():
    put_item = AsyncMock(return_value={})
    open_request = _request(
        "scr-existing",
        status="Submitted",
        proposed_scope_text="proposed scope",
    )
    backlog = [
        {
            "identifier": "COM-1",
            "state": "In Progress",
            "title": "beta active work",
            "labels": [],
        }
    ]
    with (
        patch.object(
            scr,
            "get_scope",
            new=AsyncMock(return_value=_scope(text="old scope")),
        ),
        patch.object(scr, "put_item", new=put_item),
        patch.object(
            scr, "list_change_requests", new=AsyncMock(return_value=[open_request])
        ),
        patch.object(scr, "get_backlog", new=AsyncMock(return_value=backlog)),
    ):
        result = asyncio.run(
            scr.create_change_request("proposed scope", in_scope=["alpha"])
        )

    assert result["duplicate_candidates"][0]["request_id"] == "scr-existing"
    assert result["conflicts"][0]["kind"] == "active_story_conflict"
    assert result["conflicts"][0]["story_ids"] == ["COM-1"]
    assert (
        put_item.await_args.kwargs["duplicate_candidates"]
        == result["duplicate_candidates"]
    )
    assert put_item.await_args.kwargs["conflicts"] == result["conflicts"]

    with (
        patch.object(
            scr,
            "get_scope",
            new=AsyncMock(return_value=_scope(text="old scope")),
        ),
        patch.object(scr, "put_item", new=AsyncMock(return_value={})),
        patch.object(
            scr,
            "list_change_requests",
            new=AsyncMock(side_effect=RuntimeError("requests down")),
        ),
        patch.object(
            scr, "get_backlog", new=AsyncMock(side_effect=RuntimeError("stories down"))
        ),
    ):
        failed = asyncio.run(
            scr.create_change_request("fresh scope", in_scope=["alpha"])
        )

    assert failed["duplicate_candidates"] == []
    assert failed["conflicts"] == []
