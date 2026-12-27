import asyncio
from unittest.mock import ANY, AsyncMock, Mock, call

import httpx
import po
import pytest
import sophia_routes
from athena_client import UpstreamError
from auth.cognito import CognitoClaims
from clio_client import ClioConflictError
from mnemosyne_client import IssueNotFoundError
from sophia_models import StorySpecs
from story_structure import PLACEHOLDER_ACCEPTANCE_CRITERIA

IDENTIFIER = "COM-1"
NOW = "2026-12-17T00:55:40+00:00"
EVIDENCE = "https://ci.example.com/runs/42"
QA_URL = f"/po/story/{IDENTIFIER}/qa-review"


@pytest.fixture
def workflow(monkeypatch):
    mocks = {
        "get_issue": AsyncMock(return_value={"title": "T", "state": " in review "}),
        "get_item_strict": AsyncMock(return_value={"acceptance_criteria": "AC"}),
        "update_item_fields": AsyncMock(),
        "record_qa_review": AsyncMock(return_value={}),
        "update_state": AsyncMock(),
        "_record_story_dates": AsyncMock(),
        "_audit": AsyncMock(),
        "capture_qa_outcome": AsyncMock(),
    }
    for name, mock in mocks.items():
        monkeypatch.setattr(po, name, mock)
    monkeypatch.setattr(po, "_now_iso", lambda: NOW)
    monkeypatch.setattr(po, "_review_locks", {})
    return mocks


@pytest.mark.parametrize(
    "specs, description, expected",
    [
        ({"acceptance_criteria": " AC "}, "", True),
        ({}, "Context\n\n## aCcEpTaNcE cRiTeRiA\r\n\r\n- Observe the result", True),
        ({}, "  ## 2. Acceptance\tCriteria \n- Observe the result", True),
        ({}, "## 2. Acceptance Criteria\n\n# Notes\nnot criteria", False),
        ({}, "## Acceptance criteria\n\n## Notes\nnot criteria", False),
        ({}, "## Acceptance criteria", False),
        ({}, f"## Acceptance criteria\n{PLACEHOLDER_ACCEPTANCE_CRITERIA}", False),
        ({"acceptance_criteria": "  "}, "Mentions ## Acceptance criteria.", False),
    ],
)
def test_acceptance_criteria_detection(specs, description, expected):
    assert po._has_acceptance_criteria({"description": description}, specs) is expected


@pytest.mark.parametrize("write_fails", [False, True])
def test_create_story_persists_structured_criteria(
    workflow, monkeypatch, caplog, write_fails
):
    create_issue = AsyncMock(return_value={"identifier": IDENTIFIER})
    monkeypatch.setattr(po, "create_issue", create_issue)
    monkeypatch.setattr(po, "classify_story_on_create", AsyncMock())
    monkeypatch.setattr(po, "review_and_refine_story", AsyncMock(return_value={}))
    monkeypatch.setattr(
        po,
        "get_allocations",
        AsyncMock(return_value={"admin": 20, "vimalmenon": 30, "completeautomate": 50}),
    )
    monkeypatch.setattr(po, "get_backlog", AsyncMock(return_value=[]))
    if write_fails:
        workflow["update_item_fields"].side_effect = httpx.ConnectError(
            "Clio unavailable"
        )

    result = asyncio.run(
        po.create_story("T", "Context", acceptance_criteria="  Verify the result  ")
    )
    assert result["identifier"] == IDENTIFIER
    assert result["profile"] == "completeautomate"
    assert result["profile_choice"]["source"] == "quota_deficit"

    assert (
        "## Acceptance criteria\n  Verify the result  "
        in create_issue.await_args.args[1]
    )
    workflow["get_item_strict"].assert_not_awaited()
    workflow["update_item_fields"].assert_awaited_once_with(
        "po", f"specs:{IDENTIFIER}", {"acceptance_criteria": "Verify the result"}
    )
    if write_fails:
        assert "failed to record acceptance_criteria" in caplog.text


@pytest.mark.parametrize("heading", ["Acceptance criteria", "2. Acceptance Criteria"])
def test_transition_to_review_records_submission(workflow, heading):
    workflow["get_issue"].return_value = {
        "title": "T",
        "state": " in progress ",
        "description": f"## {heading}\n- AC",
    }
    item = {"qa_verdict": "pass", "qa_submission_token": "old"}
    workflow["get_item_strict"].return_value = item

    def save(app, key, fields, *, remove_fields):
        for field in remove_fields:
            item.pop(field, None)
        item.update(fields)
        return item

    def move(*_):
        assert "qa_verdict" not in item
        assert item["qa_submission_token"] != "old"

    workflow["update_item_fields"].side_effect = save
    workflow["update_state"].side_effect = move

    assert asyncio.run(po.transition_story(IDENTIFIER, "In Review")) == {
        "identifier": IDENTIFIER,
        "state": "In Review",
    }
    workflow["update_state"].assert_awaited_once_with(IDENTIFIER, "In Review")
    workflow["update_item_fields"].assert_awaited_once_with(
        "po",
        f"specs:{IDENTIFIER}",
        {"submitted_for_review_at": NOW, "qa_submission_token": ANY},
        remove_fields=[
            "qa_verdict",
            "qa_findings",
            "qa_evidence",
            "qa_reviewed_at",
            "qa_reviewer",
        ],
    )
    workflow["_audit"].assert_awaited_once_with(
        "story_transition", IDENTIFIER, detail="state=In Review"
    )


@pytest.mark.parametrize("operation", ["get_item_strict", "update_item_fields"])
def test_review_submission_requires_clio(workflow, operation):
    workflow["get_issue"].return_value = {"title": "T", "state": "In Progress"}
    workflow[operation].side_effect = UpstreamError("Clio unavailable")
    with pytest.raises(UpstreamError, match="Clio unavailable"):
        asyncio.run(po.transition_story(IDENTIFIER, "In Review"))
    workflow["update_state"].assert_not_awaited()
    workflow["_audit"].assert_not_awaited()


@pytest.mark.parametrize(
    "verdict, findings, evidence, agent, reviewer, state",
    [
        ("pass", "", [f" {EVIDENCE} ", " "], " reviewer ", "reviewer", "Done"),
        ("fail", " Fix the retry path ", None, " ", "quality-analyst", "In Progress"),
    ],
)
def test_submit_review_persists_verdict_and_moves_story(
    workflow, verdict, findings, evidence, agent, reviewer, state
):
    workflow["get_issue"].return_value[
        "description"
    ] = "## 2. Acceptance Criteria\n- AC"
    workflow["get_item_strict"].return_value = (
        {"qa_submission_token": "submitted", "picked_by_agent": "macbook"}
        if verdict == "pass"
        else None
    )
    writes = Mock()
    for name in ("update_item_fields", "record_qa_review", "update_state"):
        writes.attach_mock(workflow[name], name)
    result = asyncio.run(
        po.submit_qa_review(
            IDENTIFIER, f" {verdict.upper()} ", findings, evidence, agent
        )
    )
    links = [EVIDENCE] if verdict == "pass" else []
    workflow["capture_qa_outcome"].assert_awaited_once_with(
        result, agent_id="quality-analyst"
    )
    assert result == {
        "identifier": IDENTIFIER,
        "state": state,
        "verdict": verdict,
        "findings": findings.strip(),
        "evidence": links,
        "reviewed_at": NOW,
        "reviewer": reviewer,
        "gap_created": False,
        "gap_identifier": None,
        "gap_suggestion": None,
    }
    fields = {
        "qa_verdict": verdict,
        "qa_findings": findings.strip(),
        "qa_evidence": links,
        "qa_reviewed_at": NOW,
        "qa_reviewer": reviewer,
    }
    if verdict == "pass":
        fields.update(finished_by_agent="macbook", finished_at=NOW)
    workflow["update_item_fields"].assert_awaited_once_with(
        "po",
        f"specs:{IDENTIFIER}",
        fields,
        condition_expression=(
            "qa_submission_token = :qa_submission_token AND attribute_not_exists(qa_verdict)"
            if verdict == "pass"
            else "attribute_not_exists(qa_submission_token) AND attribute_not_exists(qa_verdict)"
        )
        + " AND attribute_not_exists(specs_revision)",
        condition_attr_values=(
            {":qa_submission_token": "submitted"} if verdict == "pass" else None
        ),
    )
    workflow["record_qa_review"].assert_awaited_once_with(
        IDENTIFIER, verdict, findings.strip(), links, reviewer
    )
    workflow["update_state"].assert_awaited_once_with(IDENTIFIER, state)
    assert [entry[0] for entry in writes.mock_calls] == [
        "update_item_fields",
        "record_qa_review",
        "update_state",
    ]
    if verdict == "pass":
        workflow["_record_story_dates"].assert_awaited_once_with(
            IDENTIFIER, completed_at=NOW, start_if_missing=True
        )
        detail = "verdict=pass"
    else:
        workflow["_record_story_dates"].assert_not_awaited()
        detail = "verdict=fail findings=Fix the retry path"
    workflow["_audit"].assert_awaited_once_with(
        f"story_qa_{verdict}", IDENTIFIER, detail=detail, timestamp=NOW
    )


@pytest.mark.parametrize(
    "state, criteria, verdict, evidence, error",
    [
        ("In Review", "AC", "maybe", EVIDENCE, "verdict must be 'pass' or 'fail'"),
        ("Done", "AC", "pass", EVIDENCE, "must be In Review"),
        ("In Progress", "AC", "pass", EVIDENCE, "story must be In Review"),
        ("In Review", "", "pass", EVIDENCE, "acceptance criteria are required"),
        (
            "In Review",
            PLACEHOLDER_ACCEPTANCE_CRITERIA,
            "pass",
            EVIDENCE,
            "placeholder-only acceptance criteria",
        ),
        ("In Review", "AC", "pass", " , \n ", "evidence is required"),
        ("In Review", "AC", "fail", None, "findings are required"),
    ],
)
def test_submit_review_rejects_invalid_input(
    workflow, state, criteria, verdict, evidence, error
):
    workflow["get_issue"].return_value = {"title": "T", "state": state}
    workflow["get_item_strict"].return_value = {"acceptance_criteria": criteria}
    with pytest.raises(UpstreamError, match=error):
        asyncio.run(po.submit_qa_review(IDENTIFIER, verdict, " ", evidence))
    workflow["update_item_fields"].assert_not_awaited()
    workflow["update_state"].assert_not_awaited()


@pytest.mark.parametrize(
    "operation, error, message",
    [
        ("get_item_strict", UpstreamError("Clio unavailable"), "Clio unavailable"),
        ("update_item_fields", UpstreamError("Clio unavailable"), "Clio unavailable"),
        (
            "update_item_fields",
            ClioConflictError("HTTP 409"),
            "concurrent QA review already committed",
        ),
    ],
)
def test_review_clio_failure_does_not_move_story(workflow, operation, error, message):
    workflow[operation].side_effect = error
    with pytest.raises(UpstreamError, match=message):
        asyncio.run(po.submit_qa_review(IDENTIFIER, "pass", evidence=EVIDENCE))
    workflow["record_qa_review"].assert_not_awaited()
    workflow["update_state"].assert_not_awaited()
    workflow["_audit"].assert_not_awaited()


@pytest.mark.parametrize(
    "verdict, link",
    [
        ("pass", "looks good"),
        ("pass", "/runs/42"),
        ("pass", "ftp://ci.example.com/run/42"),
        ("pass", "https:///runs/42"),
        ("pass", "https://:443"),
        ("pass", "https://ci.example.com:bad/run"),
        ("pass", "https://ci.example.com/a b"),
        ("fail", "http://[bad"),
    ],
)
def test_review_rejects_non_http_evidence(workflow, verdict, link):
    with pytest.raises(
        UpstreamError, match=r"QA evidence must be absolute http\(s\) URLs"
    ):
        asyncio.run(
            po.submit_qa_review(IDENTIFIER, verdict, "Findings", [EVIDENCE, link])
        )
    workflow["update_item_fields"].assert_not_awaited()
    workflow["update_state"].assert_not_awaited()


def test_review_keeps_existing_finish_attribution(workflow):
    workflow["get_item_strict"].return_value.update(
        finished_by_agent="other", finished_at="previous", picked_by_agent="macbook"
    )
    asyncio.run(po.submit_qa_review(IDENTIFIER, "pass", evidence=EVIDENCE))
    fields = workflow["update_item_fields"].await_args.args[2]
    assert fields["qa_reviewer"] == "quality-analyst"
    assert {"finished_by_agent", "finished_at"}.isdisjoint(fields)


def test_concurrent_reviews_recheck_story_after_lock(workflow):
    async def run():
        entered = asyncio.Event()
        release = asyncio.Event()
        issue = workflow["get_issue"].return_value

        async def move(_, state):
            entered.set()
            await release.wait()
            issue["state"] = state

        workflow["update_state"].side_effect = move
        review = asyncio.create_task(
            po.submit_qa_review(IDENTIFIER, "pass", evidence=EVIDENCE)
        )
        await asyncio.wait_for(entered.wait(), timeout=1)
        other = asyncio.create_task(
            po.submit_qa_review(IDENTIFIER, "fail", findings="Fix it")
        )
        await asyncio.sleep(0)
        workflow["get_issue"].assert_awaited_once()
        release.set()
        assert (await review)["state"] == "Done"
        with pytest.raises(UpstreamError, match="must be In Review"):
            await other
        workflow["update_item_fields"].assert_awaited_once()

    asyncio.run(run())


@pytest.mark.parametrize("state", ["Done", "In Progress"])
def test_linear_saved_pass_retry_does_not_close_reopened_issue(workflow, state):
    workflow["get_issue"].return_value["state"] = state
    workflow["get_item_strict"].return_value.update(
        qa_verdict="pass",
        qa_findings="",
        qa_evidence=[EVIDENCE],
        qa_reviewer="quality-analyst",
        qa_reviewed_at=NOW,
    )
    if state == "Done":
        assert (
            asyncio.run(po.submit_qa_review(IDENTIFIER, "pass", evidence=EVIDENCE))[
                "reviewed_at"
            ]
            == NOW
        )
    else:
        with pytest.raises(UpstreamError, match="must be In Review"):
            asyncio.run(po.submit_qa_review(IDENTIFIER, "pass", evidence=EVIDENCE))
    workflow["update_state"].assert_not_awaited()


def test_complete_retries_state_transition_after_saved_pass(workflow):
    item = workflow["get_item_strict"].return_value
    workflow["update_item_fields"].side_effect = (
        lambda app, key, fields, **kw: item.update(fields)
    )
    workflow["update_state"].side_effect = [UpstreamError("state update failed"), None]
    with pytest.raises(UpstreamError, match="state update failed"):
        asyncio.run(
            po.submit_qa_review(IDENTIFIER, "pass", "Verified", EVIDENCE, "reviewer")
        )
    writes = Mock()
    for name in ("record_qa_review", "update_state"):
        writes.attach_mock(workflow[name], name)
    assert (
        asyncio.run(po.complete_story(IDENTIFIER, agent="macbook"))["state"] == "Done"
    )
    assert writes.mock_calls == [
        call.record_qa_review(IDENTIFIER, "pass", "Verified", [EVIDENCE], "reviewer"),
        call.update_state(IDENTIFIER, "Done"),
    ]
    workflow["update_item_fields"].assert_awaited_once()
    workflow["_record_story_dates"].assert_awaited_once()
    workflow["_audit"].assert_awaited_once_with("story_complete", IDENTIFIER)


@pytest.mark.parametrize(
    "verdict, committed, use_complete",
    [
        ("fail", False, False),
        ("fail", True, False),
        ("pass", True, False),
        ("pass", True, True),
    ],
)
def test_mnemosyne_qa_retries_delivery_and_finalization(
    workflow, monkeypatch, verdict, committed, use_complete
):
    monkeypatch.setattr(po.settings, "issue_store", "mnemosyne")
    issue = workflow["get_issue"].return_value
    issue["qa_submission_token"] = "submission"
    item = workflow["get_item_strict"].return_value
    item["specs_revision"] = "revision"
    workflow["update_item_fields"].side_effect = (
        lambda app, key, fields, **kw: item.update(fields)
    )
    state = "Done" if verdict == "pass" else "In Progress"

    async def deliver(
        identifier, verdict, findings, evidence, reviewer, *, submission_token
    ):
        assert submission_token == "submission"
        if committed or workflow["record_qa_review"].await_count == 2:
            issue.update(
                state=state,
                qa_verdict=verdict,
                qa_findings=findings,
                qa_evidence=evidence,
                qa_reviewer=reviewer,
                qa_reviewed_at=NOW,
            )
        if workflow["record_qa_review"].await_count == 1:
            raise UpstreamError("QA response unavailable")
        return {"state": state, "reviewed_at": NOW, "findings": findings}

    workflow["record_qa_review"].side_effect = deliver

    def submit():
        return asyncio.run(
            po.submit_qa_review(
                IDENTIFIER,
                verdict,
                "Findings",
                [EVIDENCE],
                submission_token="submission:revision",
            )
        )

    with pytest.raises(UpstreamError, match="response unavailable"):
        submit()
    workflow["_audit"].assert_not_awaited()
    assert "completed_at" not in item
    result = (
        asyncio.run(po.complete_story(IDENTIFIER, agent="macbook"))
        if use_complete
        else submit()
    )
    assert result["state"] == state
    assert item.get("completed_at") == (NOW if verdict == "pass" else None)
    assert workflow["update_item_fields"].await_args.kwargs[
        "condition_attr_values"
    ] == {":specs_revision": "revision"}
    assert workflow["record_qa_review"].await_count == (1 if use_complete else 2)
    workflow["update_state"].assert_not_awaited()
    if use_complete:
        assert item["finished_by_agent"] == "macbook"
        assert workflow["_audit"].await_args_list[-1] == call(
            "story_complete", IDENTIFIER
        )
    else:
        workflow["_audit"].assert_awaited_once()


def test_mnemosyne_does_not_trust_matching_pending_clio_pass(workflow, monkeypatch):
    monkeypatch.setattr(po.settings, "issue_store", "mnemosyne")
    workflow["get_issue"].return_value.update(
        qa_submission_token="current", assignee="quality-analyst"
    )
    workflow["get_item_strict"].return_value.update(
        qa_submission_token="current",
        qa_verdict="pass",
        qa_evidence=[EVIDENCE],
        qa_findings="",
        qa_reviewer="quality-analyst",
        qa_reviewed_at=NOW,
    )
    with pytest.raises(UpstreamError, match="current submission"):
        asyncio.run(po.complete_story(IDENTIFIER))
    with pytest.raises(UpstreamError, match="cannot be the story implementer"):
        asyncio.run(
            po.submit_qa_review(
                IDENTIFIER, "pass", evidence=EVIDENCE, submission_token="current"
            )
        )
    workflow["record_qa_review"].assert_not_awaited()


def test_mnemosyne_rejects_stale_reviews_after_direct_resubmission(
    workflow, monkeypatch
):
    monkeypatch.setattr(po.settings, "issue_store", "mnemosyne")
    workflow["get_issue"].return_value["qa_submission_token"] = "new"
    workflow["get_item_strict"].return_value.update(
        qa_submission_token="old", qa_verdict="pass", qa_evidence=[EVIDENCE]
    )
    with pytest.raises(UpstreamError, match="current submission"):
        asyncio.run(po.complete_story(IDENTIFIER))
    with pytest.raises(UpstreamError, match="submission has changed"):
        asyncio.run(
            po.submit_qa_review(
                IDENTIFIER, "pass", evidence=EVIDENCE, submission_token="old"
            )
        )
    workflow["record_qa_review"].assert_not_awaited()
    workflow["update_item_fields"].assert_not_awaited()


def test_story_specs_reads_mnemosyne_feedback_instead_of_stale_clio_verdict(
    workflow, monkeypatch
):
    monkeypatch.setattr(po.settings, "issue_store", "mnemosyne")
    workflow["get_item_strict"].return_value.update(
        qa_verdict="pass", qa_evidence=[EVIDENCE]
    )
    workflow["get_issue"].return_value.update(
        qa_verdict="fail",
        qa_findings="Fix retries",
        qa_submission_token="current",
        description="Reviewed description",
    )
    specs = asyncio.run(po.get_story_specs(IDENTIFIER))
    assert specs["acceptance_criteria"] == "AC"
    assert specs["qa_verdict"] == "fail"
    assert specs["qa_findings"] == "Fix retries"
    assert specs["qa_evidence"] == []
    assert specs["qa_submission_token"] == "current"
    assert specs["qa_story_description"] == "Reviewed description"


@pytest.mark.parametrize("lost_write_response", [False, True])
def test_specs_publication_keeps_submission_revoked_until_clio_confirms(
    workflow, monkeypatch, lost_write_response
):
    monkeypatch.setattr(po.settings, "issue_store", "mnemosyne")
    issue = workflow["get_issue"].return_value
    issue["qa_submission_token"] = "old"

    def update_revision(identifier, *, qa_specs_revision, expected_qa_specs_revision):
        assert issue.get("qa_specs_revision") == expected_qa_specs_revision
        issue["qa_specs_revision"] = qa_specs_revision
        if qa_specs_revision.startswith("pending:"):
            issue.update(qa_submission_token=None, state="In Progress")

    update = AsyncMock(side_effect=update_revision)
    monkeypatch.setattr(po.mnemosyne_client, "update_issue", update)

    def write(app, key, fields, **kwargs):
        assert issue["qa_submission_token"] is None
        assert issue["qa_specs_revision"] == f"pending:{fields['specs_revision']}"
        assert kwargs["condition_expression"] == "attribute_not_exists(specs_revision)"
        workflow["get_item_strict"].return_value.update(fields)
        if lost_write_response:
            raise UpstreamError("Clio response lost")
        return fields

    workflow["update_item_fields"].side_effect = write
    if lost_write_response:
        with pytest.raises(UpstreamError, match="Clio response lost"):
            asyncio.run(
                po.set_story_specs(IDENTIFIER, acceptance_criteria="New criteria")
            )
        assert issue["qa_specs_revision"].startswith("pending:")
        update.assert_awaited_once()
    asyncio.run(po.set_story_specs(IDENTIFIER, acceptance_criteria="New criteria"))
    workflow["update_item_fields"].assert_awaited_once()
    assert update.await_count == 2
    assert (
        issue["qa_specs_revision"]
        == workflow["get_item_strict"].return_value["specs_revision"]
    )
    with pytest.raises(UpstreamError, match="submission has changed"):
        asyncio.run(
            po.submit_qa_review(
                IDENTIFIER, "pass", evidence=EVIDENCE, submission_token="old"
            )
        )
    workflow["record_qa_review"].assert_not_awaited()


def test_list_story_specs_uses_authoritative_reviews(monkeypatch):
    monkeypatch.setattr(po.settings, "issue_store", "mnemosyne")
    monkeypatch.setattr(
        po,
        "query_items",
        AsyncMock(
            return_value=[
                {"id": f"specs:{IDENTIFIER}", "qa_verdict": "pass"},
                {"id": "specs:COM-2", "qa_verdict": "pass"},
            ]
        ),
    )
    monkeypatch.setattr(
        po.mnemosyne_client,
        "get_backlog",
        AsyncMock(
            return_value=[
                {
                    "identifier": IDENTIFIER,
                    "qa_verdict": "fail",
                    "qa_findings": "Fix retries",
                },
            ]
        ),
    )
    first, deleted = asyncio.run(po.list_story_specs())
    assert (first["qa_verdict"], first["qa_findings"]) == ("fail", "Fix retries")
    assert deleted["qa_verdict"] is None


@pytest.mark.parametrize(
    "error, status",
    [
        (IssueNotFoundError("missing"), 404),
        (UpstreamError("Mnemosyne unavailable"), 502),
    ],
)
def test_story_specs_maps_authoritative_lookup_errors(
    client, admin_headers, workflow, monkeypatch, error, status
):
    monkeypatch.setattr(po.settings, "issue_store", "mnemosyne")
    workflow["get_issue"].side_effect = error
    response = client.get(f"/po/story/{IDENTIFIER}/specs", headers=admin_headers)
    assert response.status_code == status
    assert response.json()["detail"] == str(error)


@pytest.mark.parametrize("operation", ["submit", "complete"])
def test_record_qa_error_stops_before_state_dates_and_audit(workflow, operation):
    workflow["record_qa_review"].side_effect = UpstreamError("Mnemosyne unavailable")
    if operation == "complete":
        workflow["get_item_strict"].return_value.update(
            qa_verdict="pass", qa_evidence=[EVIDENCE]
        )
    with pytest.raises(UpstreamError, match="Mnemosyne unavailable"):
        if operation == "submit":
            asyncio.run(po.submit_qa_review(IDENTIFIER, "pass", evidence=EVIDENCE))
        else:
            asyncio.run(po.complete_story(IDENTIFIER))
    if operation == "submit":
        workflow["update_item_fields"].assert_awaited_once()
    workflow["record_qa_review"].assert_awaited_once()
    for name in ("update_state", "_record_story_dates", "_audit"):
        workflow[name].assert_not_awaited()


@pytest.mark.parametrize(
    "state, verdict, approved",
    [
        ("In Progress", "pass", False),
        ("In Review", None, False),
        ("In Review", "pass", True),
    ],
)
def test_complete_story_enforces_sign_off(workflow, state, verdict, approved):
    workflow["get_issue"].return_value = {"title": "T", "state": state}
    workflow["get_item_strict"].return_value = {"qa_verdict": verdict}
    if approved:
        assert asyncio.run(po.complete_story(IDENTIFIER)) == {
            "identifier": IDENTIFIER,
            "state": "Done",
        }
        workflow["update_state"].assert_awaited_once_with(IDENTIFIER, "Done")
    else:
        with pytest.raises(UpstreamError, match="QA sign-off"):
            asyncio.run(po.complete_story(IDENTIFIER))
        workflow["update_state"].assert_not_awaited()


@pytest.mark.parametrize("state", ["Done", "Unknown"])
def test_transition_rejects_disallowed_target(workflow, state):
    with pytest.raises(UpstreamError, match="unsupported transition state"):
        asyncio.run(po.transition_story(IDENTIFIER, state))
    workflow["update_state"].assert_not_awaited()


@pytest.mark.parametrize(
    "verdict, state, findings, evidence",
    [
        ("pass", "Done", "", f"{EVIDENCE},\n https://ci.example.com/tests"),
        ("fail", "In Progress", "Retry failed", []),
    ],
)
def test_qa_review_route(
    client,
    app,
    monkeypatch,
    admin_headers,
    workflow,
    verdict,
    state,
    findings,
    evidence,
):
    monkeypatch.setitem(
        app.dependency_overrides, sophia_routes.require_admin, lambda: None
    )
    body = {"verdict": verdict, "findings": findings, "evidence": evidence}
    if verdict == "fail":
        body["agent"] = " dev-reviewer "
    response = client.post(QA_URL, json=body, headers=admin_headers)
    assert response.status_code == 200
    assert response.json() == {
        "identifier": IDENTIFIER,
        "verdict": verdict,
        "state": state,
        "findings": findings,
        "evidence": (
            [EVIDENCE, "https://ci.example.com/tests"] if verdict == "pass" else []
        ),
        "reviewed_at": NOW,
        "reviewer": "quality-analyst" if verdict == "pass" else "dev-reviewer",
        "gap_created": False,
        "gap_identifier": None,
        "gap_suggestion": None,
    }


def test_qa_review_route_maps_upstream_error(client, admin_headers, workflow):
    response = client.post(QA_URL, json={"verdict": "pass"}, headers=admin_headers)
    assert response.status_code == 502
    assert response.json()["detail"] == "evidence is required for QA pass"


@pytest.mark.parametrize("assignee_field", [None, "assignee", "assignee_email"])
def test_qa_review_uses_authenticated_reviewer(
    client, app, monkeypatch, workflow, assignee_field
):
    claims = CognitoClaims(
        email="qa@example.com", sub="qa-sub", username="qa", cognito_groups=["admin"]
    )
    monkeypatch.setitem(
        app.dependency_overrides, sophia_routes.require_admin, lambda: claims
    )
    if assignee_field:
        workflow["get_issue"].return_value[assignee_field] = " QA@example.com "
    response = client.post(
        QA_URL, json={"verdict": "pass", "evidence": [EVIDENCE], "agent": "spoofed"}
    )
    if assignee_field:
        assert response.status_code == 502
        assert (
            response.json()["detail"]
            == "QA reviewer cannot be the story implementer/assignee"
        )
        workflow["update_item_fields"].assert_not_awaited()
        workflow["update_state"].assert_not_awaited()
    else:
        assert response.status_code == 200
        assert response.json()["reviewer"] == "qa@example.com"
        fields = workflow["update_item_fields"].await_args.args[2]
        assert fields["qa_reviewer"] == "qa@example.com"
        assert fields["finished_by_agent"] == "homelab"


def test_qa_review_route_validates_and_requires_admin(
    client, admin_headers, monkeypatch
):
    review = AsyncMock()
    monkeypatch.setattr(sophia_routes, "submit_qa_review", review)
    assert client.post(QA_URL, json={}, headers=admin_headers).status_code == 422
    assert client.post(QA_URL, json={"verdict": "pass"}).status_code == 401
    review.assert_not_awaited()


def test_specs_save_clears_qa_review(workflow, monkeypatch):
    review = {
        "qa_verdict": "pass",
        "qa_findings": "Retry failed",
        "qa_evidence": EVIDENCE,
        "qa_reviewed_at": NOW,
        "qa_reviewer": "quality-analyst",
    }
    stored = {
        "id": f"specs:{IDENTIFIER}",
        "qa_submission_token": "token",
        "submitted_for_review_at": NOW,
        **review,
    }
    workflow["get_item_strict"].return_value = stored

    def save(app, key, fields, *, remove_fields):
        stored.update(fields)
        for field in remove_fields:
            stored.pop(field, None)
        return stored

    workflow["update_item_fields"].side_effect = save
    monkeypatch.setattr(po, "query_items", AsyncMock(return_value=[stored]))

    expected = {**review, "qa_evidence": [EVIDENCE]}
    assert asyncio.run(po.get_story_specs(IDENTIFIER)).items() >= expected.items()
    workflow["get_item_strict"].reset_mock()
    updated = asyncio.run(po.set_story_specs(IDENTIFIER, acceptance_criteria="Edited"))
    workflow["get_item_strict"].assert_not_awaited()
    assert (
        updated.items()
        >= {
            "qa_verdict": None,
            "qa_findings": "",
            "qa_evidence": [],
            "qa_reviewed_at": None,
            "qa_reviewer": None,
            "submitted_for_review_at": NOW,
        }.items()
    )
    assert asyncio.run(po.list_story_specs()) == [updated]
    assert asyncio.run(po.get_story_specs(IDENTIFIER)) == updated
    assert {*review, "qa_submission_token"}.isdisjoint(stored)
    with pytest.raises(UpstreamError, match="QA sign-off required"):
        asyncio.run(po.complete_story(IDENTIFIER))
    workflow["update_state"].assert_not_awaited()


def test_specs_route_exposes_stored_qa_review(client, admin_headers, workflow):
    workflow["get_item_strict"].return_value.update(
        qa_verdict="pass",
        qa_evidence=EVIDENCE,
        qa_reviewed_at=NOW,
        qa_submission_token="secret",
    )
    response = client.get(f"/po/story/{IDENTIFIER}/specs", headers=admin_headers)
    assert response.status_code == 200
    assert "qa_submission_token" not in response.json()
    assert (
        response.json().items()
        >= {
            "qa_verdict": "pass",
            "qa_evidence": [EVIDENCE],
            "qa_reviewed_at": NOW,
        }.items()
    )


@pytest.mark.parametrize(
    "value, expected",
    [
        (
            f" {EVIDENCE}, https://ci.example.com/tests ",
            [EVIDENCE, "https://ci.example.com/tests"],
        ),
        ([EVIDENCE], [EVIDENCE]),
        (None, []),
    ],
)
def test_story_specs_model_parses_qa_evidence(value, expected):
    assert StorySpecs(identifier=IDENTIFIER, qa_evidence=value).qa_evidence == expected
