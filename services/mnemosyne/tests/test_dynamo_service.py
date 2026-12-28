import config
import dynamo_store as store
import pytest
import service
from models import ImportIssue
from moto import mock_aws


@pytest.fixture
def dynamo(monkeypatch):
    for name, value in {
        "store_backend": "dynamo",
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
        yield client


@pytest.mark.parametrize(
    ("filters", "expected"), [
        ({}, ["COM-4", "COM-3", "COM-2", "COM-1"]),
        ({"state": "Backlog"}, ["COM-4", "COM-2", "COM-1"]),
        ({"label": "bug"}, ["COM-4", "COM-3", "COM-1"]),
        ({"label": "bug", "state": "Backlog"}, ["COM-4", "COM-1"]),
    ],
)
def test_list_issues_pages_newest_first(dynamo, filters, expected):
    for number in range(1, 5):
        service.create_issue(
            f"Issue {number}", description=f"Details {number}",
            labels=[] if number == 2 else ["bug"],
        )
    service.update_state("COM-3", "Todo")
    ids = []
    cursor = None
    for _ in range(6):
        page = service.list_issues(limit=1, cursor=cursor, **filters)
        assert page["total"] == len(expected)
        for item in page["items"]:
            ids.append(item["identifier"])
            assert item["description"] == f"Details {item['identifier'][-1]}"
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert cursor is None
    assert ids == expected
    page = service.list_issues(limit=5, offset=1, **filters)
    assert [item["identifier"] for item in page["items"]] == expected[1:]
    assert service.list_issues(offset=20, **filters)["items"] == []


def test_compact_list_projects_and_fills_dynamo_pages(dynamo, monkeypatch):
    for i in range(1, 6):
        service.create_issue(
            f"Issue {i}", description=f"Details {i}", labels=["bug"], actor="tester"
        )

    query = dynamo.query
    calls = []

    def query_small_page(**kwargs):
        calls.append(kwargs)
        # Only limit if Limit is present (some queries like list_children don't use it)
        if "Limit" in kwargs:
            return query(**{**kwargs, "Limit": min(kwargs["Limit"], 2)})
        return query(**kwargs)

    monkeypatch.setattr(dynamo, "query", query_small_page)
    monkeypatch.setattr(store, "get_client", lambda: dynamo)
    page = service.list_issues(limit=3, offset=1, compact=True)

    assert page["total"] == 5
    assert [item["identifier"] for item in page["items"]] == ["COM-4", "COM-3", "COM-2"]
    assert [call["Limit"] for call in calls] == [1, 3, 1]
    for call in calls:
        names = call["ExpressionAttributeNames"]
        assert names["#app"] == "app"
        assert (
            tuple(names[alias] for alias in call["ProjectionExpression"].split(", "))
            == store.COMPACT_ISSUE_FIELDS
        )
    for item in page["items"]:
        assert item["title"] == f"Issue {item['identifier'][-1]}"
        assert item["state"] == "Backlog"
        assert item["parent"] is None
        assert item["labels"] == ["bug"]
        assert item["created_at"]
        assert item["created_by"] == "tester"
        assert "description" not in item

    assert page["next_cursor"] is not None
    remaining = service.list_issues(
        limit=10000, cursor=page["next_cursor"], compact=True
    )
    assert [item["identifier"] for item in remaining["items"]] == ["COM-1"]
    assert remaining["next_cursor"] is None

    full = service.list_issues(limit=10000)
    assert len(full["items"]) == 5
    assert full["next_cursor"] is None
    assert full["items"][0]["description"] == "Details 5"
    full_by_id = {item["identifier"]: item for item in full["items"]}
    qa_defaults = {
        "qa_verdict": None,
        "qa_reviewer": None,
        "qa_reviewed_at": None,
        "qa_evidence": [],
        "qa_findings": "",
    }
    for item in page["items"] + remaining["items"]:
        full_item = full_by_id[item["identifier"]]
        assert {field: item[field] for field in qa_defaults} == qa_defaults
        assert {field: full_item[field] for field in qa_defaults} == qa_defaults


def test_invalid_cursor_is_rejected_for_wrong_filters(dynamo):
    service.create_issue("First")
    service.create_issue("Second")
    cursor = service.list_issues(state="Backlog", limit=1)["next_cursor"]
    assert store.decode_cursor(cursor)["app"] == {"S": store.STATE_APP}
    assert store.encode_cursor(store.decode_cursor(cursor)) == cursor
    for args in (
        {"cursor": cursor},
        {"state": "Todo", "cursor": cursor},
        {"label": "bug", "cursor": cursor},
        {"cursor": "not a cursor"},
        {"label": "bug", "cursor": store.encode_cursor({"offset": -1})},
    ):
        with pytest.raises(ValueError, match="^invalid cursor$"):
            service.list_issues(**args)


def test_create_move_and_delete_update_read_models(dynamo):
    assert service.create_issue("Parent", actor="tester", labels=["epic"]) == {
        "identifier": "COM-1", "url": None, "created_by": "tester",
    }
    service.create_issue("Child", parent_id="COM-1", labels=["bug"])
    assert service.get_issue("COM-1")["state"] == "Backlog"
    assert store.get_counts(dynamo)["states"] == {"Backlog": 2}
    assert store.list_children("COM-1", client=dynamo) == ["COM-2"]
    with pytest.raises(
        ValueError, match="^story must be In Review with QA sign-off before Done$",
    ):
        service.update_state("COM-1", "Done")
    issue = service.update_state("COM-1", "Grooming", expected_state="Backlog")
    assert issue["grooming_started_at"]
    assert store.list_state_cards("Grooming", client=dynamo)["items"][0]["identifier"] == "COM-1"
    assert store.get_counts(dynamo)["states"] == {"Backlog": 1, "Grooming": 1}
    assert service.update_state("COM-1", "Todo")["grooming_completed_at"]
    assert service.delete_issue("COM-1") == {"identifier": "COM-1", "deleted": True}
    assert store.list_children("COM-1", client=dynamo) == []
    assert store.list_state_cards("Todo", client=dynamo)["items"] == []
    assert store.get_counts(dynamo) == {
        "total": 1, "states": {"Backlog": 1, "Grooming": 0, "Todo": 0},
        "labels": {"bug": 1, "epic": 0},
    }
    assert service.get_issue("COM-1") is None
    with pytest.raises(ValueError, match="^issue not found$"):
        service.delete_issue("COM-1")


def test_specs_publication_and_description_invalidate_qa(dynamo):
    identifier = service.create_issue("Story")["identifier"]
    service.update_state(identifier, "In Review")
    service.update_issue(identifier, qa_specs_revision="pending:abc")
    issue = service.get_issue(identifier)
    assert issue["state"] == "In Progress"
    assert issue["qa_submission_token"] is None
    with pytest.raises(ValueError, match="story specs publication in progress"):
        service.update_state(identifier, "In Review")
    with pytest.raises(ValueError, match="story specs publication changed"):
        service.update_issue(identifier, qa_specs_revision="abc")
    service.update_issue(
        identifier, qa_specs_revision="abc", expected_qa_specs_revision="pending:abc",
    )
    submitted = service.update_state(identifier, "In Review")
    assert submitted["qa_specs_revision"] == "abc"
    service.record_qa_review(
        identifier, "fail", "Needs work", ["https://example.com/test"],
        submission_token=submitted["qa_submission_token"],
    )
    service.update_issue(identifier, description="New acceptance criteria")
    issue = service.get_issue(identifier)
    assert issue["qa_specs_revision"] == "abc"
    assert issue["qa_verdict"] is issue["qa_reviewer"] is issue["qa_reviewed_at"] is None
    assert issue["qa_submission_token"] is None
    assert issue["qa_findings"] == ""
    assert issue["qa_evidence"] == []
    assert issue["description"] == "New acceptance criteria"


def test_qa_pass_rolls_up_parent_and_rejects_stale_checks(dynamo):
    parent = service.create_issue("Epic")["identifier"]
    child = service.create_issue("Story", parent_id=parent)["identifier"]
    revision = service.get_activity(child)["revision"]
    service.add_comment(child, "Ready", "tester")
    with pytest.raises(service.StateConflictError, match="activity revision changed"):
        service.update_state(child, "In Review", expected_revision=revision)
    with pytest.raises(service.StateConflictError, match="expected 'Todo'"):
        service.update_state(child, "In Review", expected_state="Todo")
    issue = service.update_state(child, "In Review", expected_state="Backlog")
    assert service.get_issue(parent)["started_at"] == issue["started_at"]
    with pytest.raises(ValueError, match=r"QA sign-off \(pass\) is required before Done"):
        service.update_state(child, "Done")
    with pytest.raises(ValueError, match="QA submission has changed"):
        service.record_qa_review(child, "pass", submission_token="stale")
    token = issue["qa_submission_token"]
    with pytest.raises(ValueError, match="evidence is required"):
        service.record_qa_review(child, "pass", submission_token=token)
    review = service.record_qa_review(
        child, "pass", evidence="https://example.com/test", submission_token=token,
    )
    assert review["state"] == "Done"
    assert service.get_issue(child)["completed_at"] == review["reviewed_at"]
    assert service.get_issue(parent)["state"] == "Done"
    assert store.get_counter("state#Done", dynamo) == 2
    assert service.record_qa_review(
        child, "pass", evidence=review["evidence"], submission_token=token,
    ) == review
    assert service.update_state(child, "Todo")["completed_at"] is None


def test_import_replaces_read_models_and_preserves_explicit_ids(dynamo):
    issue = ImportIssue(
        identifier="COM-20", title="Imported", state=" done ", labels=["old"],
        created_at="2020-01-01", created_by="operator", assignee="dev",
        comments=[{"body": "Original"}],
    ).model_dump()
    assert service.import_issues([issue]) == {"imported": 1, "updated": 0, "total": 1}
    assert service.create_issue("New")["identifier"] == "COM-21"
    assert service.get_issue("COM-20")["state"] == "Done"
    assert service.get_activity("COM-20")["comments"][0]["body"] == "Original"
    issue.update(state="Todo", labels=["new"], comments=[{"body": "Replacement"}])
    assert service.import_issues([issue]) == {"imported": 0, "updated": 1, "total": 1}
    assert service.get_issue("COM-20")["assignee"] == "dev"
    assert store.get_counts(dynamo)["labels"] == {"new": 1, "old": 0}
    activity = service.get_activity("COM-20")
    assert [comment["body"] for comment in activity["comments"]] == ["Replacement"]
    service.import_issues([issue])
    assert service.get_activity("COM-20") == activity


def test_mutations_through_rest(dynamo, client, headers):
    path = "/api/v1/issues/COM-1"
    assert client.post(
        "/api/v1/issues", json={"title": "Story", "labels": ["profile:admin"]}, headers=headers
    ).status_code == 201
    assert service.update_priority("COM-1", 2, "tester")["priority"] == 2
    assert service.update_assignee("COM-1", "dev@example.com")["assignee"] == "dev@example.com"
    assert service.find_user_by_email("dev@example.com") is None
    service.add_label("COM-1", "bug")
    assert store.get_counter("label#bug", dynamo) == 1
    service.remove_label("COM-1", "bug")
    assert store.get_counter("label#bug", dynamo) == 0
    comment = client.post(f"{path}/comments", json={"body": "Note"}, headers=headers).json()
    activity = client.get(f"{path}/activity", headers=headers).json()
    assert activity["state"] == "Backlog"
    assert activity["comments"] == [comment]
    assert any(entry["field"] == "priority" and entry["new_value"] == "2" for entry in activity["history"])
    assert client.get(f"{path}/comments", headers=headers).json()["revision"] == activity["revision"]
    assert client.get("/api/v1/issues", params={"cursor": "invalid"}, headers=headers).status_code == 422


def test_sqlite_rest_accepts_numeric_cursor_and_label_filter(sqlite_client, headers):
    for title, labels in [("First", ["bug"]), ("Second", ["bug"]), ("Third", [])]:
        response = sqlite_client.post(
            "/api/v1/issues",
            json={"title": title, "labels": [*labels, "profile:admin"]},
            headers=headers,
        )
        assert response.status_code == 201
    params = {"state": "Backlog", "label": "bug", "limit": 1}
    first = sqlite_client.get("/api/v1/issues", params=params, headers=headers).json()
    assert first["total"] == 2
    assert first["next_cursor"] == "1"
    assert first["items"][0]["title"] == "Second"
    second = sqlite_client.get(
        "/api/v1/issues", params={**params, "cursor": first["next_cursor"]}, headers=headers,
    ).json()
    assert second["items"][0]["title"] == "First"
    assert second["next_cursor"] is None
    assert sqlite_client.get("/api/v1/issues", params={"cursor": "-1"}, headers=headers).status_code == 422


@pytest.mark.parametrize(
    "scenario",
    [
        "stale_revision",
        "expected_state_mismatch",
        "grooming_transition",
    ],
)
def test_state_conflict_and_grooming_timestamps(dynamo, scenario):
    """COM-33: Parametrized tests for state conflict handling and grooming timestamps."""
    identifier = service.create_issue("Story")["identifier"]
    
    if scenario == "stale_revision":
        # Get initial revision
        activity = service.get_activity(identifier)
        stale_revision = activity["revision"]
        
        # Make a change to invalidate the revision
        service.add_comment(identifier, "comment", "tester")
        
        # Attempt update with stale revision should fail
        with pytest.raises(service.StateConflictError, match="activity revision changed"):
            service.update_state(identifier, "Todo", expected_revision=stale_revision)
    
    elif scenario == "expected_state_mismatch":
        # Issue starts in Backlog
        issue = service.get_issue(identifier)
        assert issue["state"] == "Backlog"
        
        # Attempt update with wrong expected state should fail
        with pytest.raises(service.StateConflictError, match="expected 'Todo'"):
            service.update_state(identifier, "In Progress", expected_state="Todo")
    
    elif scenario == "grooming_transition":
        # Transition to Grooming should set grooming_started_at
        issue = service.update_state(identifier, "Grooming", expected_state="Backlog")
        assert issue["grooming_started_at"] is not None
        assert issue["grooming_completed_at"] is None
        
        # Verify history entry was appended
        activity = service.get_activity(identifier)
        state_changes = [h for h in activity["history"] if h["field"] == "state"]
        assert len(state_changes) == 1
        assert state_changes[0]["old_value"] == "Backlog"
        assert state_changes[0]["new_value"] == "Grooming"
        
        # Transition from Grooming should set grooming_completed_at
        issue = service.update_state(identifier, "Todo", expected_state="Grooming")
        assert issue["grooming_completed_at"] is not None
        
        # Verify second history entry
        activity = service.get_activity(identifier)
        state_changes = [h for h in activity["history"] if h["field"] == "state"]
        assert len(state_changes) == 2
        assert state_changes[1]["old_value"] == "Grooming"
        assert state_changes[1]["new_value"] == "Todo"
