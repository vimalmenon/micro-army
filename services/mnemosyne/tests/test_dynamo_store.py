import pytest
from botocore.exceptions import ClientError
from moto import mock_aws

import config
import dynamo_store as store


@pytest.fixture
def dynamo(monkeypatch):
    for name, value in {
        "dynamo_table": "vimal-test",
        "aws_region": "us-east-1",
        "aws_access_key_id": "testing",
        "aws_secret_access_key": "testing",
        "dynamo_endpoint_url": None,
    }.items():
        monkeypatch.setattr(config.settings, name, value)
    with mock_aws():
        client = store.get_client()
        store.ensure_table(client)
        store.ensure_table(client)
        yield client


def raw_item(client, app, item_id):
    return client.get_item(
        TableName="vimal-test",
        Key={"app": {"S": app}, "id": {"S": item_id}},
        ConsistentRead=True,
    ).get("Item")


def test_create_allocates_ids_and_writes_read_models(dynamo):
    at = "2026-12-20T09:00:00+00:00"
    parent = store.create_issue(title="Parent")
    child = store.create_issue(
        title="Child",
        priority=2,
        parent="COM-000001",
        actor="tester",
        labels=["zeta", "alpha", "zeta"],
        created_at=at,
        client=dynamo,
    )
    assert parent["identifier"] == "COM-1"
    assert child["identifier"] == "COM-2"
    assert child["parent"] == "COM-1"
    assert child["labels"] == ["alpha", "zeta"]
    assert child["qa_evidence"] == []
    assert store.next_identifier(dynamo) == "COM-3"
    assert store.pad_identifier("COM-005314") == "COM-005314"
    assert store.pad_identifier("external") == "external"
    assert store.get_issue("COM-000002", client=dynamo) == child
    assert store.get_issue("COM-99", client=dynamo) is None
    assert raw_item(dynamo, store.ISSUE_APP, "COM-000002")["identifier"] == {
        "S": "COM-2"
    }
    assert raw_item(dynamo, store.STATE_APP, "Backlog#COM-000002")["updated_at"] == {
        "S": at
    }
    assert raw_item(dynamo, store.LABEL_APP, "alpha#COM-000002")["identifier"] == {
        "S": "COM-2"
    }
    assert raw_item(dynamo, store.CHILD_APP, "COM-000001#COM-000002")["identifier"] == {
        "S": "COM-2"
    }
    assert store.list_children("COM-000001", client=dynamo) == ["COM-2"]
    assert store.list_history("COM-2", client=dynamo) == [
        {
            "seq": 0,
            "issue_id": "COM-2",
            "field": "created",
            "old_value": None,
            "new_value": "Child",
            "actor": "tester",
            "at": at,
        }
    ]
    assert store.get_counter("missing", dynamo) == 0
    assert store.get_counts(dynamo) == {
        "total": 2,
        "states": {"Backlog": 2},
        "labels": {"alpha": 1, "zeta": 1},
    }


def test_duplicate_create_rolls_back(dynamo):
    original = store.create_issue(
        "COM-4175", "Original", labels=["first"], client=dynamo
    )
    with pytest.raises(ClientError) as error:
        store.create_issue("COM-004175", "Duplicate", labels=["second"], client=dynamo)
    assert error.value.response["Error"]["Code"] == "TransactionCanceledException"
    assert store.get_issue("COM-4175", client=dynamo) == original
    assert (
        store.list_state_cards("Backlog", client=dynamo)["items"][0]["title"]
        == "Original"
    )
    assert store.list_issue_ids_by_label("second", dynamo) == []
    assert store.get_counts(dynamo) == {
        "total": 1,
        "states": {"Backlog": 1},
        "labels": {"first": 1},
    }
    assert [
        entry["new_value"] for entry in store.list_history("COM-4175", client=dynamo)
    ] == ["Original"]


def test_state_change_moves_card_counters_and_history(dynamo):
    store.create_issue("COM-7", client=dynamo)
    issue = store.update_state(
        "COM-7", "Grooming", expected_state="Backlog", client=dynamo
    )
    assert issue["state"] == "Grooming"
    assert issue["grooming_started_at"] == issue["updated_at"]
    assert store.get_issue("COM-7", client=dynamo) == issue
    assert raw_item(dynamo, store.STATE_APP, "Backlog#COM-000007") is None
    assert raw_item(dynamo, store.STATE_APP, "Grooming#COM-000007") is not None
    assert store.get_counts(dynamo)["states"] == {"Backlog": 0, "Grooming": 1}
    history = store.list_history("COM-7", client=dynamo)
    assert [
        (entry["seq"], entry["field"], entry["old_value"], entry["new_value"])
        for entry in history
    ] == [
        (0, "created", None, ""),
        (1, "state", "Backlog", "Grooming"),
    ]
    assert store.update_state("COM-7", "Grooming", client=dynamo) == issue
    done = store.update_state("COM-7", "Done", client=dynamo)
    assert done["completed_at"] == done["updated_at"]
    assert (
        store.update_state("COM-7", "Backlog", client=dynamo)["completed_at"]
        == done["completed_at"]
    )
    assert (
        store.update_state("COM-7", "Done", client=dynamo)["completed_at"]
        == done["completed_at"]
    )


@pytest.mark.parametrize("target", ["Done", "Backlog"])
def test_state_conflict_rolls_back(dynamo, target):
    issue = store.create_issue("COM-7", client=dynamo)
    with pytest.raises(ClientError) as error:
        store.update_state("COM-7", target, expected_state="Grooming", client=dynamo)
    assert error.value.response["Error"]["Code"] == "TransactionCanceledException"
    assert store.get_issue("COM-7", client=dynamo) == issue
    assert store.get_counts(dynamo)["states"] == {"Backlog": 1}
    assert store.get_counter("history#COM-000007", dynamo) == 0
    assert store.list_state_cards("Done", client=dynamo)["items"] == []
    assert [entry["seq"] for entry in store.list_history("COM-7", client=dynamo)] == [0]


def test_update_issue_replaces_parent_link_and_tracks_only_changes(dynamo):
    store.create_issue("COM-20", "Before", priority=1, parent="COM-9", client=dynamo)
    issue = store.update_issue(
        "COM-000020",
        title="After",
        description="New description",
        parent="COM-000008",
        priority=None,
        url="https://example.com",
        actor="tester",
        client=dynamo,
    )
    assert store.get_issue("COM-20", client=dynamo) == issue
    assert store.list_children("COM-9", client=dynamo) == []
    assert store.list_children("COM-8", client=dynamo) == ["COM-20"]
    card = store.list_state_cards("Backlog", client=dynamo)["items"][0]
    assert (card["title"], card["parent"], card["priority"]) == ("After", "COM-8", None)
    assert store.update_issue("COM-20", title="After", client=dynamo) == issue
    store.update_issue("COM-20", parent=None, url=None, client=dynamo)
    assert store.list_children("COM-8", client=dynamo) == []
    history = store.list_history("COM-20", client=dynamo)
    assert [
        (entry["seq"], entry["field"], entry["new_value"]) for entry in history
    ] == [
        (0, "created", "Before"),
        (1, "title", "After"),
        (2, "description", "New description"),
        (3, "parent", "COM-8"),
        (4, "priority", None),
        (5, "url", "https://example.com"),
        (6, "parent", None),
        (7, "url", None),
    ]
    with pytest.raises(ValueError, match="own parent"):
        store.update_issue("COM-20", parent="COM-000020", client=dynamo)
    with pytest.raises(ValueError, match="own parent"):
        store.create_issue("COM-21", parent="COM-000021", client=dynamo)


def test_labels_are_idempotent_and_batch_read_matches_exact_label(dynamo):
    store.create_issue("COM-7", labels=["zeta"], client=dynamo)
    store.create_issue("COM-11", labels=["alpha#suffix"], client=dynamo)
    store.create_issue("COM-10", labels=["alpha"], client=dynamo)
    issue = store.add_label("COM-7", "alpha", client=dynamo)
    assert store.add_label("COM-7", "alpha", client=dynamo) == issue
    assert issue["labels"] == ["alpha", "zeta"]
    assert store.get_counter("label#alpha", dynamo) == 2
    assert store.list_issue_ids_by_label("alpha", dynamo) == ["COM-7", "COM-10"]
    assert [
        item["identifier"] for item in store.get_issues_by_label("alpha", dynamo)
    ] == ["COM-7", "COM-10"]
    removed = store.remove_label("COM-7", "alpha", client=dynamo)
    assert store.remove_label("COM-7", "alpha", client=dynamo) == removed
    assert removed["labels"] == ["zeta"]
    assert raw_item(dynamo, store.LABEL_APP, "alpha#COM-000007") is None
    assert store.get_counter("label#alpha", dynamo) == 1
    assert store.list_issue_ids_by_label("alpha", dynamo) == ["COM-10"]
    assert [entry["field"] for entry in store.list_history("COM-7", client=dynamo)] == [
        "created",
        "labels",
        "labels",
    ]


def test_state_cursor_uses_descending_identifier_order(dynamo):
    for identifier in ("COM-9", "COM-100", "COM-10"):
        store.create_issue(identifier, client=dynamo)
    first = store.list_state_cards("Backlog", limit=2, client=dynamo)
    assert [card["identifier"] for card in first["items"]] == ["COM-100", "COM-10"]
    assert first["next_cursor"] is not None
    second = store.list_state_cards(
        "Backlog", limit=2, next_token=first["next_cursor"], client=dynamo
    )
    assert [card["identifier"] for card in second["items"]] == ["COM-9"]
    assert second["next_cursor"] is None


def test_same_state_stale_write_cannot_overwrite_a_committed_label(dynamo, monkeypatch):
    stale = store.create_issue("COM-7", client=dynamo)
    store.add_label("COM-7", "first", client=dynamo)
    with monkeypatch.context() as patch:
        patch.setattr(store, "get_issue", lambda *args, **kwargs: stale)
        with pytest.raises(ClientError) as error:
            store.add_label("COM-7", "stale", client=dynamo)
    assert error.value.response["Error"]["Code"] == "TransactionCanceledException"
    assert store.get_issue("COM-7", client=dynamo)["labels"] == ["first"]
    assert store.get_counts(dynamo)["labels"] == {"first": 1}
    assert store.get_counter("history#COM-000007", dynamo) == 1


def test_comments_sort_by_timestamp_and_tie_breaker(dynamo):
    store.create_issue("COM-4175", client=dynamo)
    at = "2000-01-01T09:00:00+00:00"
    later = store.add_comment("COM-4175", "elara", "later", client=dynamo)
    second = store.add_comment(
        "COM-4175", "elara", "two", created_at=at, ulid="b", client=dynamo
    )
    first = store.add_comment(
        "COM-004175", "other", "one", created_at=at, ulid="a", client=dynamo
    )
    assert first == {
        "issue_id": "COM-4175",
        "author": "other",
        "body": "one",
        "created_at": at,
    }
    assert store.list_comments("COM-4175", client=dynamo) == [first, second, later]
    assert raw_item(dynamo, store.COMMENT_APP, f"COM-004175#{at}#a")["body"] == {
        "S": "one"
    }
    with pytest.raises(ValueError, match="not found"):
        store.add_comment("COM-8", "elara", "missing", client=dynamo)


def test_history_sequence_is_shared_with_transactional_edits(dynamo):
    store.create_issue("COM-4175", client=dynamo)
    first = store.add_history(
        "COM-004175", "custom", None, "one", actor="tester", client=dynamo
    )
    store.update_issue("COM-4175", title="edited", client=dynamo)
    final = store.add_history("COM-4175", "custom", "one", None, client=dynamo)
    assert (first["seq"], final["seq"]) == (1, 3)
    history = store.list_history("COM-4175", client=dynamo)
    assert [entry["seq"] for entry in history] == [0, 1, 2, 3]
    assert history[1] == first
    assert history[3] == final
    assert raw_item(dynamo, store.HISTORY_APP, "COM-004175#000003")["issue_id"] == {
        "S": "COM-4175"
    }
    assert store.get_counter("history#COM-004175", dynamo) == 3
    with pytest.raises(ValueError, match="not found"):
        store.add_history("COM-8", "custom", None, "missing", client=dynamo)


def test_transaction_preflight_rejects_too_many_or_duplicate_actions(dynamo):
    with pytest.raises(ValueError, match="at most 100"):
        store.create_issue(
            "COM-7",
            labels=[f"label-{i}" for i in range(48)],
            parent="COM-8",
            client=dynamo,
        )
    issue = store.create_issue("COM-8", client=dynamo)
    with pytest.raises(ValueError, match="duplicate"):
        store._issue_put_transaction(dynamo, issue=issue, added_labels=["same", "same"])
    assert store.get_counts(dynamo)["total"] == 1
