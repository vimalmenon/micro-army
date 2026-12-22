import asyncio
from unittest.mock import AsyncMock, Mock

import pytest
import scope_change_duplicates as duplicates
from athena_client import UpstreamError

OTHER_FLAG = {"request_id": "scr-other"}
PRIOR_DECISION = {"candidate_request_id": "scr-prior", "decision": "dismissed"}
PRIOR_MERGE = {"request_id": "scr-prior", "merged_by": "alice"}


@pytest.fixture
def source():
    return {
        "app": duplicates.CHANGE_REQUESTS_APP,
        "id": "scr-new",
        "status": "Draft",
        "requested_by": "requester",
        "note": "new proposal",
        "updated_at": "2026-01-01T00:00:00+00:00",
        "proposed_scope_text": "Source scope",
        "proposed_in_scope": [" ALPHA ", "beta"],
        "proposed_out_of_scope": ["Z", "legacy"],
        "duplicate_candidates": [
            {
                "request_id": "scr-old",
                "status": "Submitted",
                "similarity": 0.83,
                "reasons": ["overlapping_scope_entries"],
                "shared_in_scope": ["alpha"],
                "shared_out_of_scope": ["z"],
            },
            OTHER_FLAG,
        ],
        "conflicts": [],
        "duplicate_resolutions": [PRIOR_DECISION],
    }


@pytest.fixture
def target():
    return {
        "app": duplicates.CHANGE_REQUESTS_APP,
        "id": "scr-old",
        "status": "Submitted",
        "proposed_scope_text": "Target scope",
        "proposed_in_scope": ["alpha", "first"],
        "proposed_out_of_scope": ["z"],
        "duplicate_candidates": [{"request_id": "scr-new"}, OTHER_FLAG],
        "duplicate_resolutions": [PRIOR_DECISION],
        "merged_requests": [PRIOR_MERGE],
    }


@pytest.fixture
def storage(monkeypatch, source, target):
    deps = Mock()
    for name, method in {
        "get_change_request": AsyncMock(side_effect=[source, target]),
        "record_duplicate_flag_resolution": AsyncMock(return_value={"id": "dup-abc"}),
        "put_item": AsyncMock(),
    }.items():
        deps.attach_mock(method, name)
        monkeypatch.setattr(duplicates, name, method)
    return deps


def test_dismiss_removes_only_the_pair_and_persists_audit_link(storage, source):
    result = asyncio.run(
        duplicates.resolve_duplicate_flag(
            " scr-new ", "scr-old", "dismiss", " vimal ", " different products "
        )
    )

    storage.get_change_request.assert_awaited_once_with("scr-new", include_sla=False)
    storage.record_duplicate_flag_resolution.assert_awaited_once_with(
        actor="vimal",
        request_id="scr-new",
        candidate_request_id="scr-old",
        decision="dismissed",
        reason="different products",
        merged_into=None,
    )
    storage.put_item.assert_awaited_once()
    assert storage.put_item.await_args.args == (
        duplicates.CHANGE_REQUESTS_APP,
        "scr-new",
    )
    fields = storage.put_item.await_args.kwargs
    resolution = {
        "candidate_request_id": "scr-old",
        "decision": "dismissed",
        "actor": "vimal",
        "reason": "different products",
        "decided_at": fields["updated_at"],
        "merged_into": None,
        "audit_event_id": "dup-abc",
    }
    assert fields["duplicate_candidates"] == [OTHER_FLAG]
    assert fields["duplicate_resolutions"] == [PRIOR_DECISION, resolution]
    assert fields["status"] == source["status"]
    assert fields["proposed_scope_text"] == source["proposed_scope_text"]
    assert fields["updated_at"] != source["updated_at"]
    assert "app" not in fields and "id" not in fields
    assert "app" not in result["request"]
    assert result["request"]["duplicate_resolutions"] == [PRIOR_DECISION, resolution]
    assert result["resolution"] == resolution
    assert result["audit_event_id"] == "dup-abc"
    assert result["candidate_request"] is None
    assert [call[0] for call in storage.mock_calls] == [
        "get_change_request",
        "record_duplicate_flag_resolution",
        "put_item",
    ]


@pytest.mark.parametrize(
    ("target_status", "target_text", "expected_text"),
    [
        ("Submitted", "Target scope", "Target scope"),
        ("pending", "  ", "Source scope"),
    ],
)
def test_merge_persists_both_requests(
    storage, source, target, target_status, target_text, expected_text
):
    target.update(status=target_status, proposed_scope_text=target_text)
    storage.record_duplicate_flag_resolution.return_value = {"id": "dup-xyz"}
    result = asyncio.run(
        duplicates.resolve_duplicate_flag(
            "scr-new", "scr-old", "merge", " ", "duplicate"
        )
    )

    storage.record_duplicate_flag_resolution.assert_awaited_once_with(
        actor="admin",
        request_id="scr-new",
        candidate_request_id="scr-old",
        decision="merged",
        reason="duplicate",
        merged_into="scr-old",
    )
    target_write, source_write = storage.put_item.await_args_list
    assert target_write.args == (duplicates.CHANGE_REQUESTS_APP, "scr-old")
    assert source_write.args == (duplicates.CHANGE_REQUESTS_APP, "scr-new")
    canonical, withdrawn = target_write.kwargs, source_write.kwargs
    now = withdrawn["merged_at"]
    resolution = {
        "candidate_request_id": "scr-old",
        "decision": "merged",
        "actor": "admin",
        "reason": "duplicate",
        "decided_at": now,
        "merged_into": "scr-old",
        "audit_event_id": "dup-xyz",
    }
    assert canonical["status"] == target_status
    assert canonical["proposed_in_scope"] == ["alpha", "first", "beta"]
    assert canonical["proposed_out_of_scope"] == ["z", "legacy"]
    assert canonical["proposed_scope_text"] == expected_text
    assert canonical["merged_requests"] == [
        PRIOR_MERGE,
        {
            "request_id": "scr-new",
            "requested_by": source["requested_by"],
            "note": source["note"],
            "merged_at": now,
            "merged_by": "admin",
        },
    ]
    assert canonical["duplicate_candidates"] == [OTHER_FLAG]
    assert canonical["duplicate_resolutions"] == [
        PRIOR_DECISION,
        {**resolution, "candidate_request_id": "scr-new"},
    ]
    assert withdrawn["status"] == "Withdrawn"
    assert withdrawn["resolution"] == "merged"
    assert withdrawn["merged_into"] == "scr-old"
    assert withdrawn["status_changed_at"] == withdrawn["updated_at"] == now
    assert withdrawn["duplicate_candidates"] == [OTHER_FLAG]
    assert withdrawn["duplicate_resolutions"] == [PRIOR_DECISION, resolution]
    assert result["request"]["status"] == "Withdrawn"
    assert result["request"]["merged_into"] == "scr-old"
    assert result["request"]["sla_status"] == "closed"
    assert result["candidate_request"]["id"] == "scr-old"
    assert (
        result["candidate_request"]["merged_requests"] == canonical["merged_requests"]
    )
    assert result["resolution"] == resolution
    assert result["audit_event_id"] == "dup-xyz"


@pytest.mark.parametrize(
    ("request_id", "candidate_id", "decision", "message"),
    [
        ("", "scr-old", "merge", "are required"),
        ("scr-new", " ", "merge", "are required"),
        ("scr-new", "scr-new", "merge", "against itself"),
        ("scr-new", "scr-old", "other", "decision must be dismiss or merge"),
    ],
)
def test_invalid_inputs_fail_before_loading(
    storage, request_id, candidate_id, decision, message
):
    with pytest.raises(ValueError, match=message):
        asyncio.run(
            duplicates.resolve_duplicate_flag(request_id, candidate_id, decision)
        )
    storage.get_change_request.assert_not_awaited()


@pytest.mark.parametrize(
    ("scenario", "error", "message"),
    [
        ("missing_source", UpstreamError, "^change request not found$"),
        ("missing_flag", duplicates.DuplicateFlagNotFoundError, "not found on scr-new"),
        ("resolved", duplicates.DuplicateFlagConflictError, "already resolved"),
        ("missing_target", UpstreamError, "candidate change request scr-old not found"),
        ("Approved", duplicates.DuplicateFlagConflictError, "with status Approved"),
        ("Rejected", duplicates.DuplicateFlagConflictError, "with status Rejected"),
        ("Withdrawn", duplicates.DuplicateFlagConflictError, "with status Withdrawn"),
    ],
)
def test_invalid_pair_is_not_audited_or_written(
    storage, source, target, scenario, error, message
):
    if scenario == "missing_source":
        storage.get_change_request.side_effect = [None]
    elif scenario == "missing_flag":
        source["duplicate_candidates"] = []
    elif scenario == "resolved":
        source["duplicate_candidates"] = []
        source["duplicate_resolutions"].append({"candidate_request_id": "scr-old"})
    elif scenario == "missing_target":
        storage.get_change_request.side_effect = [source, None]
    else:
        target["status"] = scenario

    with pytest.raises(error, match=message):
        asyncio.run(duplicates.resolve_duplicate_flag("scr-new", "scr-old", "merge"))
    storage.record_duplicate_flag_resolution.assert_not_awaited()
    storage.put_item.assert_not_awaited()


def test_audit_failure_prevents_merge_writes(storage):
    storage.record_duplicate_flag_resolution.side_effect = RuntimeError("audit down")
    with pytest.raises(
        UpstreamError,
        match="failed to record duplicate flag decision in governance audit log",
    ):
        asyncio.run(duplicates.resolve_duplicate_flag("scr-new", "scr-old", "merge"))
    storage.put_item.assert_not_awaited()


@pytest.mark.parametrize(
    ("decision", "failed_write"), [("dismiss", 1), ("merge", 1), ("merge", 2)]
)
def test_persistence_failure_surfaces_after_audit(storage, decision, failed_write):
    storage.put_item.side_effect = [None] * (failed_write - 1) + [
        RuntimeError("clio down")
    ]
    with pytest.raises(
        UpstreamError, match="failed to persist duplicate flag resolution"
    ):
        asyncio.run(duplicates.resolve_duplicate_flag("scr-new", "scr-old", decision))
    storage.record_duplicate_flag_resolution.assert_awaited_once()
    assert storage.put_item.await_count == failed_write
    assert [call[0] for call in storage.mock_calls][-failed_write - 1 :] == [
        "record_duplicate_flag_resolution",
        *(["put_item"] * failed_write),
    ]


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (" Dismiss ", "dismissed"),
        ("dismissed", "dismissed"),
        ("false_positive", "dismissed"),
        ("False Positive", "dismissed"),
        ("Merge", "merged"),
        ("merged", "merged"),
    ],
)
def test_normalize_decision(value, expected):
    assert duplicates.normalize_decision(value) == expected


def test_merge_unique_entries_ignores_blanks_and_non_strings():
    assert duplicates._merge_unique_entries(
        [" Straße ", None, " ", "First"], ["STRASSE", " Second ", "second", 5, ""]
    ) == ["Straße", "First", "Second"]
