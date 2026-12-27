"""Mnemosyne issue service backed by DynamoDB."""

import hashlib
import json
import logging
import re
from uuid import uuid4

import dynamo_store as store
from auth import VALID_STATES
from botocore.exceptions import ClientError
from fastapi import HTTPException
from service import (
    _TERMINAL_STATES,
    StateConflictError,
    _iso_now,
    _require_done_sign_off,
    _require_specs_published,
    specs_are_identical,
)

from shared.issue_activity import activity_sort_key
from shared.profiles import validate_profile_if_present
from shared.qa_evidence import is_http_url

logger = logging.getLogger(__name__)
_ACTIVE_STATES = {"In Progress", "In Review"}


def _require_issue(identifier: str) -> dict:
    issue = store.get_issue(identifier)
    if issue is None:
        raise ValueError(f"issue {identifier} not found")
    return issue


def _write(operation, identifier: str, *args, **kwargs):
    try:
        return operation(identifier, *args, **kwargs)
    except ClientError as exc:
        if exc.response["Error"]["Code"] == "TransactionCanceledException" and any(
            reason.get("Code") == "ConditionalCheckFailed"
            for reason in exc.response.get("CancellationReasons", ())
        ):
            raise StateConflictError(f"issue {identifier} changed; retry the edit") from exc
        raise


def _reset_qa(token: str | None = None) -> dict:
    return dict(
        qa_verdict=None, qa_findings="", qa_evidence=[], qa_reviewed_at=None,
        qa_reviewer=None, qa_submission_token=token,
    )


def _qa_transition(previous: str, state: str) -> dict:
    if previous != state and (state == "In Review" or previous in {"Done", "In Review"}):
        return _reset_qa(uuid4().hex if state == "In Review" else None)
    return {}


def list_issues(
    state: str | None = None,
    limit: int = 50,
    offset: int = 0,
    cursor: str | None = None,
    label: str | None = None,
    *,
    compact: bool = False,
) -> dict:
    result = store.list_issues(
        state=state,
        label=label,
        limit=limit,
        offset=offset,
        cursor=cursor,
        compact=compact,
    )
    # Add children to each issue (skip in compact mode for performance)
    if not compact:
        for issue in result["items"]:
            children = store.list_children(issue["identifier"])
            issue["children"] = children
    return result


def get_issue(identifier: str) -> dict | None:
    issue = store.get_issue(identifier)
    if issue is None:
        return None
    # Query children
    children = store.list_children(identifier)
    issue["children"] = children
    return issue


def create_issue(
    title: str, description: str = "", priority: int | None = None,
    parent_id: str | None = None, actor: str = "elara", labels: list[str] | None = None,
) -> dict:
    labels = sorted(set(labels or ()))
    validate_profile_if_present(labels)
    issue = store.create_issue(
        title=title, description=description, priority=priority, parent=parent_id,
        actor=actor, labels=labels,
    )
    return {"identifier": issue["identifier"], "url": None, "created_by": actor}


def import_issues(issues: list[dict]) -> dict:
    imported = updated = 0
    for issue in issues:
        identifier = issue["identifier"]
        requested = issue["state"]
        state = next(
            (s for s in VALID_STATES if s.casefold() == requested.strip().casefold()),
            None,
        )
        if state is None:
            raise ValueError(f"invalid state '{requested}'")
        labels = sorted(set(issue["labels"]))
        validate_profile_if_present(labels)
        old = store.get_issue(identifier)
        fields = {
            field: issue.get(field)
            for field in (
                "title", "description", "priority", "url", "created_at", "started_at",
                "completed_at", "grooming_started_at", "grooming_completed_at",
                "assignee", "linear_id",
            )
        }
        fields.update(
            parent=issue.get("parent_id"), labels=labels,
            created_by=issue.get("created_by") or (old["created_by"] if old else "elara"),
        )
        if old:
            _require_done_sign_off(old, state)
            _require_specs_published(old, state)
            if old["description"] != issue["description"]:
                if old["state"] == state == "In Review":
                    state = "In Progress"
                fields.update(_reset_qa(uuid4().hex if state == "In Review" else None))
            else:
                fields.update(_qa_transition(old["state"], state))
            updated += 1
        else:
            fields.update(_qa_transition("", state))
            imported += 1
        _write(store.import_issue, identifier, {**fields, "state": state}, issue["comments"], old)
    return {"imported": imported, "updated": updated, "total": len(issues)}


def update_issue(
    identifier: str, title: str | None = None, description: str | None = None, *,
    parent: str | None = None, priority: int | None = None,
    acceptance_criteria: str | None = None, test_notes: str | None = None,
    ux_reviews: list | None = None,
    invalidate_qa: bool = False,
    qa_specs_revision: str | None = None, expected_qa_specs_revision: str | None = None,
    caller: str | None = None, source: str | None = None,
) -> dict:
    old = _require_issue(identifier)
    if (
        all(value is None for value in (title, description, parent, priority, acceptance_criteria, test_notes, ux_reviews, qa_specs_revision))
        and not invalidate_qa
    ):
        return {"identifier": identifier}
    changes = {}
    if parent is not None:
        parent = parent.strip() or None
        if parent is not None:
            if store.issue_key(parent) == store.issue_key(identifier):
                raise ValueError("issue cannot be its own parent")
            if store.get_issue(parent) is None:
                raise ValueError(f"parent issue {parent} not found")
        changes["parent"] = parent
    if priority is not None:
        changes["priority"] = priority
    if acceptance_criteria is not None:
        changes["acceptance_criteria"] = acceptance_criteria
    if test_notes is not None:
        changes["test_notes"] = test_notes
    if ux_reviews is not None:
        changes["ux_reviews"] = json.dumps(ux_reviews)

    previous = old["qa_specs_revision"]
    signed_off = old["state"] == "Done" and old["qa_verdict"] == "pass"
    begin_edit = False
    if qa_specs_revision is not None:
        match = specs_are_identical(qa_specs_revision, previous)
        pending = qa_specs_revision.startswith("pending:")
        if not invalidate_qa and (match or (pending and signed_off)):
            return {"identifier": identifier, "title": old["title"]}
        if not match:
            begin_edit = pending
            valid = (
                not (previous or "").startswith("pending:") if pending
                else previous == f"pending:{qa_specs_revision}"
            )
            if previous != expected_qa_specs_revision or not valid:
                raise ValueError("story specs publication changed; retry the edit")
            changes["qa_specs_revision"] = qa_specs_revision

    if (
        begin_edit or invalidate_qa
        or (description is not None and description != old["description"])
    ):
        changes.update(_reset_qa())
        if old["state"] == "In Review" or (begin_edit and signed_off):
            changes.update(state="In Progress", completed_at=None)
    issue = _write(
        store.update_issue, identifier, title=title, description=description,
        expected_issue=old, **changes,
    )
    if "qa_specs_revision" in changes:
        logger.info(
            "specs published identifier=%s caller=%s qa_specs_revision=%s source=%s",
            identifier, caller, qa_specs_revision, source,
        )
    return {"identifier": identifier, "title": issue["title"]}


def _children(identifier: str) -> list[dict]:
    return [
        child for child_id in store.list_children(identifier)
        if child_id != identifier and (child := store.get_issue(child_id)) is not None
    ]


def _propagate_start(parent_id: str, started_at: str) -> None:
    try:
        parent = store.get_issue(parent_id)
        if parent and parent["started_at"] is None:
            store.update_issue(parent_id, started_at=started_at, expected_issue=parent)
    except Exception:
        logger.exception("parent started_at propagation failed for %s", parent_id)


def _rollup_terminal_parents(parent_id: str | None) -> None:
    visited = set()
    try:
        while parent_id is not None and parent_id not in visited:
            visited.add(parent_id)
            parent = store.get_issue(parent_id)
            if parent is None or parent["state"] in _TERMINAL_STATES:
                return
            children = _children(parent_id)
            if not children or any(child["state"] not in _TERMINAL_STATES for child in children):
                return
            now = _iso_now()
            starts = [child["started_at"] for child in children if child["started_at"]]
            store.update_state(
                parent_id, "Done", expected_issue=parent, actor="epic-rollup",
                changes={
                    "started_at": parent["started_at"] or min(starts, default=None),
                    "completed_at": now,
                    "grooming_completed_at": now if parent["state"] == "Grooming"
                    else parent["grooming_completed_at"],
                },
            )
            parent_id = parent["parent"]
    except Exception:
        logger.exception("container rollup failed for %s", parent_id)


def update_state(
    identifier: str, state: str, actor: str = "elara",
    expected_state: str | None = None, expected_revision: str | None = None,
) -> dict:
    if state not in VALID_STATES:
        raise HTTPException(status_code=400, detail=f"invalid state '{state}'")
    old = _require_issue(identifier)
    previous = old["state"]
    if expected_state is not None and previous != expected_state:
        raise StateConflictError(
            f"issue {identifier} is in state {previous!r}, expected {expected_state!r}"
        )
    if expected_revision is not None and _activity(old)["revision"] != expected_revision:
        raise StateConflictError(f"issue {identifier} activity revision changed")
    _require_done_sign_off(old, state)
    _require_specs_published(old, state)
    if state == previous:
        return old

    now = _iso_now()
    changes = _qa_transition(previous, state)
    if state in _ACTIVE_STATES and old["started_at"] is None:
        changes["started_at"] = now
    if state in _TERMINAL_STATES:
        changes["completed_at"] = old["completed_at"] or now
        if old["started_at"] is None:
            try:
                starts = [child["started_at"] for child in _children(identifier) if child["started_at"]]
                changes["started_at"] = min(starts, default=None)
            except Exception:
                logger.exception("terminal started_at derivation failed for %s", identifier)
    elif previous in _TERMINAL_STATES:
        changes["completed_at"] = None
    if state == "Grooming" and old["grooming_started_at"] is None:
        changes["grooming_started_at"] = now
    if previous == "Grooming":
        changes["grooming_completed_at"] = now

    issue = _write(
        store.update_state, identifier, state, actor=actor, expected_state=previous,
        expected_issue=old, changes=changes,
    )
    if state in _TERMINAL_STATES:
        _rollup_terminal_parents(old["parent"])
    elif state in _ACTIVE_STATES and old["parent"]:
        _propagate_start(old["parent"], issue["started_at"])
    return issue


def record_qa_review(
    identifier: str, verdict: str, findings: str = "",
    evidence: list[str] | tuple[str, ...] | str | None = None,
    reviewer: str | None = "elara", *, submission_token: str,
) -> dict:
    verdict = verdict.strip().lower()
    if verdict not in {"pass", "fail"}:
        raise ValueError("verdict must be 'pass' or 'fail'")
    old = _require_issue(identifier)
    _require_specs_published(old, "In Review")
    if not submission_token or old["qa_submission_token"] != submission_token:
        raise ValueError("QA submission has changed; reload the issue")

    links = re.split(r"[,\n]", evidence) if isinstance(evidence, str) else evidence
    if links is None:
        links = []
    if not isinstance(links, (list, tuple)) or not all(isinstance(link, str) for link in links):
        raise ValueError("QA evidence must be absolute http(s) URLs")
    clean_evidence = [link for value in links if (link := value.strip())]
    if not all(is_http_url(link) for link in clean_evidence):
        raise ValueError("QA evidence must be absolute http(s) URLs")
    findings = findings.strip()
    if verdict == "pass" and not clean_evidence:
        raise ValueError("evidence is required for QA pass")
    if verdict == "fail" and not findings:
        raise ValueError("findings are required for QA fail")

    reviewer = (reviewer or "elara").strip() or "elara"
    state = "Done" if verdict == "pass" else "In Progress"
    reviewed_at = old["qa_reviewed_at"] or _iso_now()
    result = dict(
        identifier=identifier, state=state, verdict=verdict, findings=findings,
        evidence=clean_evidence, reviewed_at=reviewed_at, reviewer=reviewer,
    )
    fields = {
        f"qa_{field}": result[field]
        for field in ("verdict", "findings", "evidence", "reviewed_at", "reviewer")
    }
    if old["qa_verdict"]:
        if old["state"] == state and all(old[field] == value for field, value in fields.items()):
            return result
        raise ValueError("a different QA review already exists for this submission")
    if old["state"] != "In Review":
        raise ValueError("issue must be In Review for QA review")

    _write(
        store.update_issue, identifier, state=state, expected_issue=old, actor=reviewer,
        started_at=old["started_at"] or reviewed_at,
        completed_at=reviewed_at if verdict == "pass" else None, **fields,
    )
    if state == "Done":
        _rollup_terminal_parents(old["parent"])
    return result


def update_priority(identifier: str, priority: int, actor: str = "elara") -> dict:
    if not 0 <= priority <= 4:
        raise ValueError("priority must be between 0 and 4")
    return _write(store.update_issue, identifier, priority=priority, actor=actor)


def delete_issue(identifier: str) -> dict:
    if not _write(store.delete_issue, identifier):
        raise ValueError("issue not found")
    return {"identifier": identifier, "deleted": True}


def find_user_by_email(email: str) -> dict | None:
    return None


def update_assignee(identifier: str, email: str, actor: str = "elara") -> dict:
    return _write(store.update_issue, identifier, assignee=email, actor=actor)


def add_comment(identifier: str, body: str, author: str) -> dict:
    return _write(store.add_comment, identifier, author, body, include_id=True)


def add_label(identifier: str, label: str, actor: str = "elara") -> None:
    _write(store.add_label, identifier, label, actor=actor)


def remove_label(identifier: str, label: str, actor: str = "elara") -> None:
    _write(store.remove_label, identifier, label, actor=actor)


def _activity(issue: dict) -> dict:
    identifier = issue["identifier"]
    comments = store.list_comments(identifier, include_id=True)
    history = store.list_history(identifier)
    for entry in history:
        entry["id"] = f"{identifier}#{entry.pop('seq'):06d}"
        for field in ("old_value", "new_value"):
            if entry[field] is not None:
                entry[field] = str(entry[field])
    activity = {
        "state": issue["state"],
        "comments": sorted(comments, key=lambda row: row["id"]),
        "history": sorted(history, key=lambda row: row["id"]),
    }
    encoded = json.dumps(activity, sort_keys=True, separators=(",", ":")).encode()
    activity["revision"] = hashlib.sha256(encoded).hexdigest()
    activity["comments"].sort(key=lambda row: activity_sort_key(row, "created_at"))
    activity["history"].sort(key=lambda row: activity_sort_key(row, "at"))
    return activity


def get_activity(identifier: str) -> dict:
    return _activity(_require_issue(identifier))
