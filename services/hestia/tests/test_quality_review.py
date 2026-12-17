import asyncio
from unittest.mock import AsyncMock

import httpx
import po
import pytest
import sophia_routes
from athena_client import UpstreamError
from sophia_models import StorySpecs

IDENTIFIER = "COM-1"
NOW = "2026-12-17T00:55:40+00:00"
EVIDENCE = "https://ci.example.com/runs/42"
QA_URL = f"/po/story/{IDENTIFIER}/qa-review"


@pytest.fixture
def workflow(monkeypatch):
    mocks = {
        "get_issue": AsyncMock(return_value={"title": "T", "state": " in review "}),
        "get_item": AsyncMock(return_value={"acceptance_criteria": "AC"}),
        "put_item": AsyncMock(),
        "update_state": AsyncMock(),
        "_record_story_dates": AsyncMock(),
        "_audit": AsyncMock(),
    }
    for name, mock in mocks.items():
        monkeypatch.setattr(po, name, mock)
    monkeypatch.setattr(po, "_now_iso", lambda: NOW)
    return mocks


@pytest.mark.parametrize(
    "specs, description, expected",
    [
        ({"acceptance_criteria": " AC "}, "", True),
        ({}, "Context\n\n## aCcEpTaNcE cRiTeRiA\r\n\r\n- Observe the result", True),
        ({}, "## Acceptance criteria\n\n## Notes\nnot criteria", False),
        ({}, "## Acceptance criteria", False),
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
    workflow["get_item"].return_value = None
    if write_fails:
        workflow["put_item"].side_effect = UpstreamError("Clio unavailable")

    assert asyncio.run(
        po.create_story("T", "Context", acceptance_criteria="  Verify the result  ")
    ) == {"identifier": IDENTIFIER}

    assert (
        "## Acceptance criteria\n  Verify the result  "
        in create_issue.await_args.args[1]
    )
    workflow["put_item"].assert_awaited_once_with(
        "po", f"specs:{IDENTIFIER}", acceptance_criteria="Verify the result"
    )
    if write_fails:
        assert "failed to record acceptance_criteria" in caplog.text


@pytest.mark.parametrize("write_fails", [False, True])
def test_transition_to_review_records_submission(workflow, caplog, write_fails):
    workflow["get_issue"].return_value = {
        "title": "T",
        "state": " in progress ",
        "description": "## Acceptance criteria\n- AC",
    }
    workflow["get_item"].return_value = None
    if write_fails:
        workflow["put_item"].side_effect = UpstreamError("Clio unavailable")

    assert asyncio.run(po.transition_story(IDENTIFIER, "In Review")) == {
        "identifier": IDENTIFIER,
        "state": "In Review",
    }
    workflow["update_state"].assert_awaited_once_with(IDENTIFIER, "In Review")
    workflow["put_item"].assert_awaited_once_with(
        "po", f"specs:{IDENTIFIER}", submitted_for_review_at=NOW
    )
    workflow["_audit"].assert_awaited_once_with(
        "story_transition", IDENTIFIER, detail="state=In Review"
    )
    if write_fails:
        assert "failed to record submitted_for_review_at" in caplog.text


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
    result = asyncio.run(
        po.submit_qa_review(
            IDENTIFIER, f" {verdict.upper()} ", findings, evidence, agent
        )
    )
    links = [EVIDENCE] if verdict == "pass" else []
    assert result == {
        "identifier": IDENTIFIER,
        "state": state,
        "verdict": verdict,
        "findings": findings.strip(),
        "evidence": links,
        "reviewed_at": NOW,
        "reviewer": reviewer,
    }
    workflow["put_item"].assert_awaited_once_with(
        "po",
        f"specs:{IDENTIFIER}",
        acceptance_criteria="AC",
        qa_verdict=verdict,
        qa_findings=findings.strip(),
        qa_evidence=links,
        qa_reviewed_at=NOW,
        qa_reviewer=reviewer,
    )
    workflow["update_state"].assert_awaited_once_with(IDENTIFIER, state)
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
        ("Done", "AC", "pass", EVIDENCE, "not editable"),
        ("In Progress", "AC", "pass", EVIDENCE, "story must be In Review"),
        ("In Review", "", "pass", EVIDENCE, "acceptance criteria are required"),
        ("In Review", "AC", "pass", " , \n ", "evidence is required"),
        ("In Review", "AC", "fail", None, "findings are required"),
    ],
)
def test_submit_review_rejects_invalid_input(
    workflow, state, criteria, verdict, evidence, error
):
    workflow["get_issue"].return_value = {"title": "T", "state": state}
    workflow["get_item"].return_value = {"acceptance_criteria": criteria}
    with pytest.raises(UpstreamError, match=error):
        asyncio.run(po.submit_qa_review(IDENTIFIER, verdict, " ", evidence))
    workflow["put_item"].assert_not_awaited()
    workflow["update_state"].assert_not_awaited()


def test_review_write_failure_does_not_move_story(workflow):
    workflow["put_item"].side_effect = httpx.ConnectError("Clio unavailable")
    with pytest.raises(UpstreamError, match="failed to write story specs"):
        asyncio.run(po.submit_qa_review(IDENTIFIER, "pass", evidence=EVIDENCE))
    workflow["update_state"].assert_not_awaited()
    workflow["_audit"].assert_not_awaited()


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
    workflow["get_item"].return_value = {"qa_verdict": verdict}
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
    client, admin_headers, workflow, verdict, state, findings, evidence
):
    body = {"verdict": verdict, "findings": findings, "evidence": evidence}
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
        "reviewer": "quality-analyst",
    }


def test_qa_review_route_maps_upstream_error(client, admin_headers, workflow):
    response = client.post(QA_URL, json={"verdict": "pass"}, headers=admin_headers)
    assert response.status_code == 502
    assert response.json()["detail"] == "evidence is required for QA pass"


def test_qa_review_route_validates_and_requires_admin(
    client, admin_headers, monkeypatch
):
    review = AsyncMock()
    monkeypatch.setattr(sophia_routes, "submit_qa_review", review)
    assert client.post(QA_URL, json={}, headers=admin_headers).status_code == 422
    assert client.post(QA_URL, json={"verdict": "pass"}).status_code == 401
    review.assert_not_awaited()


def test_specs_round_trip_preserves_qa_review(workflow, monkeypatch):
    review = {
        "qa_verdict": "fail",
        "qa_findings": "Retry failed",
        "qa_evidence": EVIDENCE,
        "qa_reviewed_at": NOW,
        "qa_reviewer": "quality-analyst",
        "submitted_for_review_at": NOW,
    }
    stored = {"id": f"specs:{IDENTIFIER}", **review}
    workflow["get_item"].return_value = stored
    workflow["put_item"].side_effect = lambda app, key, **fields: stored.update(fields)
    monkeypatch.setattr(po, "query_items", AsyncMock(return_value=[stored]))

    expected = {**review, "qa_evidence": [EVIDENCE]}
    assert asyncio.run(po.get_story_specs(IDENTIFIER)).items() >= expected.items()
    updated = asyncio.run(po.set_story_specs(IDENTIFIER, acceptance_criteria="Edited"))
    assert updated.items() >= expected.items()
    assert asyncio.run(po.list_story_specs()) == [updated]
    assert asyncio.run(po.get_story_specs(IDENTIFIER)) == updated
    assert {
        field: workflow["put_item"].await_args.kwargs[field] for field in review
    } == review


def test_specs_route_exposes_stored_qa_review(client, admin_headers, workflow):
    workflow["get_item"].return_value.update(
        qa_verdict="pass", qa_evidence=EVIDENCE, qa_reviewed_at=NOW
    )
    response = client.get(f"/po/story/{IDENTIFIER}/specs", headers=admin_headers)
    assert response.status_code == 200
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
