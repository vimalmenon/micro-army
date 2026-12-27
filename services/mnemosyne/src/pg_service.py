"""Mnemosyne issue service backed by Postgres."""

import hashlib
import json
import logging
import re
from collections.abc import Mapping
from datetime import datetime, timedelta
from uuid import uuid4

import pg_store
from auth import VALID_STATES
from fastapi import HTTPException
from models import compact_issue, extract_acceptance_criteria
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

ISSUE_COLUMNS = (
    "id",
    "title",
    "description",
    "state",
    "priority",
    "parent_id",
    "url",
    "created_at",
    "created_by",
    "started_at",
    "completed_at",
    "assignee",
    "grooming_started_at",
    "grooming_completed_at",
    "qa_verdict",
    "qa_findings",
    "qa_evidence",
    "qa_reviewed_at",
    "qa_reviewer",
    "qa_submission_token",
    "qa_specs_revision",
    "acceptance_criteria",
    "test_notes",
    "ux_reviews",
)
_ISSUE_SELECT = ", ".join(ISSUE_COLUMNS)
_COMMENT_COLUMNS = ("id", "issue_id", "author", "body", "created_at")
_HISTORY_COLUMNS = ("id", "issue_id", "field", "old_value", "new_value", "actor", "at")
_INSERT_COMMENT = (
    "INSERT INTO issue_comments (id, issue_id, author, body, created_at) "
    "VALUES (%s, %s, %s, %s, %s)"
)
_INSERT_LABEL = (
    "INSERT INTO issue_labels (issue_id, label) VALUES (%s, %s) "
    "ON CONFLICT (issue_id, label) DO NOTHING"
)
_ACTIVE_STATES = {"In Progress", "In Review"}


def _row_dict(row, columns) -> dict | None:
    if row is None:
        return None
    return dict(row) if isinstance(row, Mapping) else dict(zip(columns, row))


def _scalar(row, key="value"):
    if row is None:
        return None
    if isinstance(row, Mapping):
        return row[key] if key in row else next(iter(row.values()), None)
    return row[0]


def _get_acceptance_criteria(row) -> str:
    """Get acceptance_criteria from row, handling both dict and sqlite3.Row."""
    try:
        value = row["acceptance_criteria"]
        return value if value else extract_acceptance_criteria(row["description"])
    except (KeyError, IndexError):
        return extract_acceptance_criteria(row["description"])


def _get_test_notes(row) -> str:
    """Get test_notes from row, handling both dict and sqlite3.Row."""
    try:
        return row["test_notes"] or ""
    except (KeyError, IndexError):
        return ""


def _get_ux_reviews(row) -> list:
    """Get ux_reviews from row, parsing the JSON string into a list."""
    try:
        value = row["ux_reviews"]
        if not value:
            return []
        parsed = json.loads(value)
        return parsed if isinstance(parsed, list) else []
    except (KeyError, IndexError, TypeError, ValueError):
        return []


def _issue_dict(row, labels, conn=None) -> dict:
    try:
        evidence = json.loads(row["qa_evidence"])
    except (TypeError, ValueError):
        evidence = []
    if not isinstance(evidence, list) or not all(
        isinstance(link, str) for link in evidence
    ):
        evidence = []
    
    # Query children if connection is provided
    children = []
    if conn is not None:
        children = [
            r[0] for r in conn.execute(
                "SELECT id FROM issues WHERE parent_id=%s AND id<>%s ORDER BY id",
                (row["id"], row["id"]),
            ).fetchall()
        ]
    
    return {
        "identifier": row["id"],
        "title": row["title"],
        "description": row["description"],
        "created_at": row["created_at"],
        "created_by": row["created_by"],
        "started_at": row["started_at"],
        "completed_at": row["completed_at"],
        "grooming_started_at": row["grooming_started_at"],
        "grooming_completed_at": row["grooming_completed_at"],
        "state": row["state"],
        "priority": row["priority"],
        "assignee": row["assignee"] or None,
        "parent": row["parent_id"] or None,
        "children": children,
        "url": row["url"] or None,
        "labels": sorted(labels),
        "qa_verdict": row["qa_verdict"],
        "qa_findings": row["qa_findings"],
        "qa_evidence": evidence,
        "qa_reviewed_at": row["qa_reviewed_at"],
        "qa_reviewer": row["qa_reviewer"],
        "qa_submission_token": row["qa_submission_token"],
        "qa_specs_revision": row["qa_specs_revision"],
        "acceptance_criteria": _get_acceptance_criteria(row),
        "test_notes": _get_test_notes(row),
        "ux_reviews": _get_ux_reviews(row),
        "picked_at": row["started_at"],
        "finished_at": row["completed_at"],
    }


def _fetch_issue_row(conn, identifier: str, *, for_update: bool = False) -> dict | None:
    sql = f"SELECT {_ISSUE_SELECT} FROM issues WHERE id=%s"
    if for_update:
        sql += " FOR UPDATE"
    return _row_dict(conn.execute(sql, (identifier,)).fetchone(), ISSUE_COLUMNS)


def _fetch_labels(conn, identifier: str) -> list[str]:
    return [
        _scalar(row, "label")
        for row in conn.execute(
            "SELECT label FROM issue_labels WHERE issue_id=%s ORDER BY label",
            (identifier,),
        ).fetchall()
    ]


def _load_issue(conn, identifier: str, *, for_update: bool = False) -> dict | None:
    row = _fetch_issue_row(conn, identifier, for_update=for_update)
    return (
        _issue_dict(row, _fetch_labels(conn, identifier), conn=conn) if row is not None else None
    )


def _require_issue_row(conn, identifier: str, *, for_update: bool = False) -> dict:
    row = _fetch_issue_row(conn, identifier, for_update=for_update)
    if row is None:
        raise ValueError(f"issue {identifier} not found")
    return row


def _write_history(
    conn, issue_id: str, field: str, old_value, new_value, actor: str
) -> None:
    old_text = None if old_value is None else str(old_value)
    new_text = None if new_value is None else str(new_value)
    if (
        conn.execute(
            "SELECT 1 FROM issue_history WHERE issue_id=%s AND field=%s "
            "AND old_value IS NOT DISTINCT FROM %s "
            "AND new_value IS NOT DISTINCT FROM %s LIMIT 1",
            (issue_id, field, old_text, new_text),
        ).fetchone()
        is None
    ):
        _insert_history(conn, issue_id, field, old_text, new_text, actor)


def _insert_history(conn, issue_id, field, old_text, new_text, actor) -> None:
    conn.execute(
        """
        INSERT INTO issue_history (id, issue_id, field, old_value, new_value, actor, at)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        """,
        (
            f"{issue_id}#{_iso_now()}#{field}",
            issue_id,
            field,
            old_text,
            new_text,
            actor,
            _iso_now(),
        ),
    )


def _reset_qa_review(conn, identifier: str, token: str | None = None) -> None:
    conn.execute(
        """
        UPDATE issues SET qa_verdict=NULL, qa_findings='', qa_evidence='[]',
            qa_reviewed_at=NULL, qa_reviewer=NULL, qa_submission_token=%s
        WHERE id=%s
        """,
        (token, identifier),
    )


def _invalidate_qa_review(conn, identifier: str, previous: str, state: str) -> None:
    if previous != state and (
        state == "In Review" or previous in {"Done", "In Review"}
    ):
        _reset_qa_review(
            conn, identifier, uuid4().hex if state == "In Review" else None
        )


def list_issues(
    state: str | None = None,
    limit: int = 50,
    offset: int = 0,
    cursor: str | None = None,
    label: str | None = None,
    *,
    compact: bool = False,
) -> dict:
    if cursor is not None:
        if not re.fullmatch(r"[0-9]+", cursor):
            raise ValueError("invalid cursor")
        try:
            cursor_offset = int(cursor)
        except ValueError as exc:
            raise ValueError("invalid cursor") from exc
        if cursor_offset > 2**63 - 1:
            raise ValueError("invalid cursor")
        if offset == 0:
            offset = cursor_offset

    clauses, params = [], []
    if state is not None:
        clauses.append("state = %s")
        params.append(state)
    if label is not None:
        clauses.append(
            "EXISTS (SELECT 1 FROM issue_labels WHERE issue_id=issues.id AND label=%s)"
        )
        params.append(label)
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    with pg_store.get_connection() as conn:
        total = int(
            _scalar(
                conn.execute(
                    f"SELECT COUNT(*) AS count FROM issues{where}", params
                ).fetchone(),
                "count",
            )
            or 0
        )
        rows = [
            _row_dict(row, ISSUE_COLUMNS)
            for row in conn.execute(
                f"SELECT {_ISSUE_SELECT} FROM issues{where} "
                "ORDER BY created_at DESC, id DESC LIMIT %s OFFSET %s",
                (*params, limit, offset),
            ).fetchall()
        ]
        labels_by_issue: dict[str, list[str]] = {}
        if rows:
            placeholders = ",".join("%s" for _ in rows)
            for label_row in conn.execute(
                "SELECT issue_id, label FROM issue_labels "
                f"WHERE issue_id IN ({placeholders}) ORDER BY label",
                tuple(row["id"] for row in rows),
            ).fetchall():
                entry = _row_dict(label_row, ("issue_id", "label"))
                labels_by_issue.setdefault(entry["issue_id"], []).append(entry["label"])
        # Pass conn to _issue_dict only if not compact (to avoid N+1 queries in compact mode)
        items = [
            _issue_dict(row, labels_by_issue.get(row["id"], ()), conn=None if compact else conn)
            for row in rows
        ]
    return {
        "items": [compact_issue(item) for item in items] if compact else items,
        "total": total,
        "next_cursor": str(offset + limit) if offset + limit < total else None,
    }


def get_issue(identifier: str) -> dict | None:
    with pg_store.get_connection() as conn:
        return _load_issue(conn, identifier)


def _lock_issue_sequence(conn) -> int:
    row = conn.execute(
        "SELECT value AS value FROM seq WHERE id='issue-seq' FOR UPDATE"
    ).fetchone()
    return 0 if row is None else _scalar(row)


def create_issue(
    title: str,
    description: str = "",
    priority: int | None = None,
    parent_id: str | None = None,
    actor: str = "elara",
    labels: list[str] | None = None,
) -> dict:
    label_list = sorted(set(labels or ()))
    validate_profile_if_present(label_list)
    
    # Enforce epic hierarchy: epics cannot have epic children
    if parent_id and label_list:
        is_epic_label = any(
            label.lower() in {"epic", "split-epic"} for label in label_list
        )
        if is_epic_label:
            # Check if parent is an epic
            with pg_store.get_connection() as conn:
                parent_row = conn.execute(
                    "SELECT id FROM issues WHERE id = %s", (parent_id,)
                ).fetchone()
                if parent_row:
                    parent_labels = conn.execute(
                        "SELECT label FROM issue_labels WHERE issue_id = %s",
                        (parent_id,),
                    ).fetchall()
                    parent_is_epic = any(
                        row["label"].lower() in {"epic", "split-epic"}
                        for row in parent_labels
                    )
                    if parent_is_epic:
                        raise ValueError(
                            f"Epic {parent_id} cannot have epic child. "
                            "Epics can only contain stories, not other epics."
                        )
    
    with pg_store.get_connection() as conn:
        number = _lock_issue_sequence(conn) + 1
        conn.execute("UPDATE seq SET value=%s WHERE id='issue-seq'", (number,))
        identifier = f"COM-{number}"
        if parent_id == identifier:
            raise ValueError("issue cannot be its own parent")
        conn.execute(
            """
            INSERT INTO issues (id, title, description, state, priority, parent_id,
                                url, created_at, created_by)
            VALUES (%s, %s, %s, 'Backlog', %s, %s, NULL, %s, %s)
            """,
            (identifier, title, description, priority, parent_id, _iso_now(), actor),
        )
        _insert_history(conn, identifier, "created", None, title, actor)
        for label in label_list:
            conn.execute(_INSERT_LABEL, (identifier, label))
        conn.commit()
    return {"identifier": identifier, "url": None, "created_by": actor}


def import_issues(issues: list[dict]) -> dict:
    imported = updated = max_number = 0
    with pg_store.get_connection() as conn:
        for issue in issues:
            identifier = issue["identifier"]
            requested = issue["state"]
            state = next(
                (
                    s
                    for s in VALID_STATES
                    if s.casefold() == requested.strip().casefold()
                ),
                requested,
            )
            labels = sorted(set(issue["labels"]))
            validate_profile_if_present(labels)
            row = _fetch_issue_row(conn, identifier, for_update=True)
            description_changed = (
                row is not None and row["description"] != issue["description"]
            )
            if row is not None:
                _require_done_sign_off(row, state)
                _require_specs_published(row, state)
                if description_changed and row["state"] == state == "In Review":
                    state = "In Progress"
                updated += 1
            else:
                imported += 1

            created_by = issue.get("created_by")
            conn.execute(
                """
                INSERT INTO issues (id, title, description, state, priority, parent_id,
                                    url, created_at, created_by, started_at, completed_at,
                                    assignee, linear_id)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, COALESCE(NULLIF(%s, ''), 'elara'),
                        %s, %s, %s, %s)
                ON CONFLICT (id) DO UPDATE SET
                    title=excluded.title, description=excluded.description, state=excluded.state,
                    priority=excluded.priority, parent_id=excluded.parent_id, url=excluded.url,
                    created_at=excluded.created_at,
                    created_by=COALESCE(NULLIF(%s, ''), issues.created_by),
                    started_at=excluded.started_at, completed_at=excluded.completed_at,
                    assignee=excluded.assignee, linear_id=excluded.linear_id
                """,
                (
                    identifier,
                    issue["title"],
                    issue["description"],
                    state,
                    issue["priority"],
                    issue["parent_id"],
                    issue["url"],
                    issue["created_at"],
                    created_by,
                    issue["started_at"],
                    issue["completed_at"],
                    issue["assignee"],
                    issue["linear_id"],
                    created_by,
                ),
            )
            if description_changed:
                _reset_qa_review(
                    conn, identifier, uuid4().hex if state == "In Review" else None
                )
            else:
                _invalidate_qa_review(
                    conn, identifier, row["state"] if row else "", state
                )

            conn.execute("DELETE FROM issue_labels WHERE issue_id=%s", (identifier,))
            for label in labels:
                conn.execute(_INSERT_LABEL, (identifier, label))
            conn.execute("DELETE FROM issue_comments WHERE issue_id=%s", (identifier,))
            for index, comment in enumerate(issue["comments"]):
                conn.execute(
                    _INSERT_COMMENT,
                    (
                        f"{identifier}#{index}",
                        identifier,
                        comment.get("author"),
                        comment.get("body", ""),
                        comment.get("created_at"),
                    ),
                )
            if row is not None and row["state"] != requested:
                _write_history(
                    conn, identifier, "state", row["state"], requested, "import"
                )
            match = re.fullmatch(r"COM-(\d+)", identifier)
            if match:
                max_number = max(max_number, int(match[1]))

        if max_number:
            conn.execute(
                "UPDATE seq SET value=GREATEST(value, %s) WHERE id='issue-seq'",
                (max_number,),
            )
        conn.commit()
    return {"imported": imported, "updated": updated, "total": len(issues)}


def update_issue(
    identifier: str,
    title: str | None = None,
    description: str | None = None,
    *,
    parent: str | None = None,
    priority: int | None = None,
    acceptance_criteria: str | None = None,
    test_notes: str | None = None,
    ux_reviews: list | None = None,
    invalidate_qa: bool = False,
    qa_specs_revision: str | None = None,
    expected_qa_specs_revision: str | None = None,
    caller: str | None = None,
    source: str | None = None,
) -> dict:
    if (
        all(value is None for value in (title, description, parent, priority, acceptance_criteria, test_notes, ux_reviews, qa_specs_revision))
        and not invalidate_qa
    ):
        return {"identifier": identifier}

    with pg_store.get_connection() as conn:
        row = _require_issue_row(conn, identifier, for_update=True)
        old_parent = row["parent_id"] or None
        new_parent = old_parent
        if parent is not None:
            new_parent = parent.strip() or None
            if new_parent == identifier:
                raise ValueError("issue cannot be its own parent")
            if (
                new_parent is not None
                and not conn.execute(
                    "SELECT 1 FROM issues WHERE id=%s", (new_parent,)
                ).fetchone()
            ):
                raise ValueError(f"parent issue {new_parent} not found")

        signed_off = row["state"] == "Done" and row["qa_verdict"] == "pass"
        begin_edit = False
        if qa_specs_revision is not None:
            previous = row["qa_specs_revision"]
            pending = qa_specs_revision.startswith("pending:")
            match = specs_are_identical(qa_specs_revision, previous)
            if not invalidate_qa and (match or (pending and signed_off)):
                return {"identifier": identifier, "title": row["title"]}
            if not match:
                begin_edit = pending
                valid = (
                    not (previous or "").startswith("pending:")
                    if pending
                    else previous == f"pending:{qa_specs_revision}"
                )
                if previous != expected_qa_specs_revision or not valid:
                    raise ValueError("story specs publication changed; retry the edit")
                conn.execute(
                    "UPDATE issues SET qa_specs_revision=%s WHERE id=%s",
                    (qa_specs_revision, identifier),
                )
                logger.info(
                    "specs published identifier=%s caller=%s qa_specs_revision=%s source=%s",
                    identifier,
                    caller,
                    qa_specs_revision,
                    source,
                )

        new_title = row["title"] if title is None else title
        new_description = row["description"] if description is None else description
        new_priority = row["priority"] if priority is None else priority
        new_acceptance_criteria = row["acceptance_criteria"] if acceptance_criteria is None else acceptance_criteria
        new_test_notes = row["test_notes"] if test_notes is None else test_notes
        new_ux_reviews = row["ux_reviews"] if ux_reviews is None else json.dumps(ux_reviews)
        
        conn.execute(
            "UPDATE issues SET title=%s, description=%s, parent_id=%s, priority=%s, acceptance_criteria=%s, test_notes=%s, ux_reviews=%s WHERE id=%s",
            (new_title, new_description, new_parent, new_priority, new_acceptance_criteria, new_test_notes, new_ux_reviews, identifier),
        )
        for field, old, new in (
            ("title", row["title"], new_title),
            ("description", row["description"], new_description),
            ("parent", old_parent, new_parent),
            ("priority", row["priority"], new_priority),
            ("acceptance_criteria", row["acceptance_criteria"], new_acceptance_criteria),
            ("test_notes", row["test_notes"], new_test_notes),
            ("ux_reviews", row["ux_reviews"], new_ux_reviews),
        ):
            if old != new:
                _write_history(conn, identifier, field, old, new, "elara")
        if begin_edit or invalidate_qa or new_description != row["description"]:
            _reset_qa_review(conn, identifier)
            if row["state"] == "In Review" or (begin_edit and signed_off):
                conn.execute(
                    "UPDATE issues SET state='In Progress', completed_at=NULL WHERE id=%s",
                    (identifier,),
                )
                _write_history(
                    conn, identifier, "state", row["state"], "In Progress", "elara"
                )
        conn.commit()
    return {"identifier": identifier, "title": new_title}


def _children(conn, identifier: str) -> list[dict]:
    columns = ("id", "state", "started_at")
    return [
        _row_dict(row, columns)
        for row in conn.execute(
            "SELECT id, state, started_at FROM issues WHERE parent_id=%s AND id<>%s",
            (identifier, identifier),
        ).fetchall()
    ]


def _derive_started_at_from_children(
    identifier: str, children: list[dict]
) -> str | None:
    try:
        return min(
            (
                value
                for child in children
                if child["started_at"] is not None
                and (value := child["started_at"].strip())
            ),
            default=None,
        )
    except (AttributeError, TypeError):
        logger.exception(
            "Failed to derive terminal started_at for %s from child timestamps",
            identifier,
        )
        return None


def _rollup_terminal_parents(child_identifier: str, parent_id: str | None) -> None:
    if parent_id is None:
        return
    try:
        with pg_store.get_connection() as conn:
            visited: set[str] = set()
            while parent_id is not None and parent_id not in visited:
                visited.add(parent_id)
                parent = _fetch_issue_row(conn, parent_id, for_update=True)
                if parent is None or parent["state"] in _TERMINAL_STATES:
                    break
                children = _children(conn, parent_id)
                if not children or any(
                    child["state"] not in _TERMINAL_STATES for child in children
                ):
                    break
                now = _iso_now()
                grooming_completed_at = (
                    now
                    if parent["state"] == "Grooming"
                    else parent["grooming_completed_at"]
                )
                conn.execute(
                    "UPDATE issues SET state='Done', completed_at=%s, grooming_completed_at=%s WHERE id=%s",
                    (now, grooming_completed_at, parent_id),
                )
                _write_history(
                    conn, parent_id, "state", parent["state"], "Done", "epic-rollup"
                )
                logger.info(
                    "container rollup closed %s as Done from child %s",
                    parent_id,
                    child_identifier,
                )
                parent_id = parent["parent_id"]
            conn.commit()
    except Exception:
        logger.exception(
            "container rollup failed for child %s (parent %s)",
            child_identifier,
            parent_id,
        )


def _propagate_parent_started_at(
    child_identifier: str, parent_id: str, transitioned_at: str
) -> None:
    try:
        with pg_store.get_connection() as conn:
            cursor = conn.execute(
                "UPDATE issues SET started_at=%s WHERE id=%s AND started_at IS NULL",
                (transitioned_at, parent_id),
            )
            conn.commit()
            if cursor.rowcount:
                logger.info(
                    "parent started_at propagated: %s started_at=%s from child %s",
                    parent_id,
                    transitioned_at,
                    child_identifier,
                )
    except Exception:
        logger.exception(
            "parent started_at propagation failed for child %s (parent %s)",
            child_identifier,
            parent_id,
        )


def update_state(
    identifier: str,
    state: str,
    actor: str = "elara",
    expected_state: str | None = None,
    expected_revision: str | None = None,
) -> dict:
    if state not in VALID_STATES:
        raise HTTPException(status_code=400, detail=f"invalid state '{state}'")
    result = {"identifier": identifier, "state": state}
    with pg_store.get_connection() as conn:
        row = _require_issue_row(conn, identifier, for_update=True)
        previous = row["state"]
        if expected_state is not None and previous != expected_state:
            raise StateConflictError(
                f"issue {identifier} is in state {previous!r}, expected {expected_state!r}"
            )
        if (
            expected_revision is not None
            and _activity(conn, identifier, previous)["revision"] != expected_revision
        ):
            raise StateConflictError(f"issue {identifier} activity revision changed")
        _require_done_sign_off(row, state)
        _require_specs_published(row, state)
        parent_id = row["parent_id"] or None
        if parent_id == identifier:
            raise ValueError("issue cannot be its own parent")
        if previous == state:
            return result

        started_at = row["started_at"]
        completed_at = row["completed_at"]
        if state in _ACTIVE_STATES and started_at is None:
            started_at = _iso_now()
        if state in _TERMINAL_STATES:
            if completed_at is None:
                completed_at = _iso_now()
            if started_at is None:
                started_at = _derive_started_at_from_children(
                    identifier, _children(conn, identifier)
                )
        elif previous in _TERMINAL_STATES:
            completed_at = None

        grooming_started_at = row["grooming_started_at"]
        grooming_completed_at = row["grooming_completed_at"]
        if state == "Grooming" and grooming_started_at is None:
            grooming_started_at = _iso_now()
        if previous == "Grooming":
            grooming_completed_at = _iso_now()
        conn.execute(
            """
            UPDATE issues SET state=%s, started_at=%s, completed_at=%s,
                              grooming_started_at=%s, grooming_completed_at=%s WHERE id=%s
            """,
            (
                state,
                started_at,
                completed_at,
                grooming_started_at,
                grooming_completed_at,
                identifier,
            ),
        )
        _invalidate_qa_review(conn, identifier, previous, state)
        _write_history(conn, identifier, "state", previous, state, actor)
        conn.commit()
    if state in _TERMINAL_STATES and parent_id is not None:
        _rollup_terminal_parents(identifier, parent_id)
    if state in _ACTIVE_STATES and started_at is not None and parent_id is not None:
        _propagate_parent_started_at(identifier, parent_id, started_at)
    return result


def record_qa_review(
    identifier: str,
    verdict: str,
    findings: str = "",
    evidence: list[str] | tuple[str, ...] | str | None = None,
    reviewer: str | None = "elara",
    *,
    submission_token: str,
) -> dict:
    verdict = verdict.strip().lower()
    if verdict not in {"pass", "fail"}:
        raise ValueError("verdict must be 'pass' or 'fail'")
    with pg_store.get_connection() as conn:
        row = _require_issue_row(conn, identifier, for_update=True)
        _require_specs_published(row, "In Review")
        if not submission_token or row["qa_submission_token"] != submission_token:
            raise ValueError("QA submission has changed; reload the issue")

        if isinstance(evidence, str):
            evidence = re.split(r"[,\n]", evidence)
        links = evidence if evidence is not None else []
        if not isinstance(links, (list, tuple)) or not all(
            isinstance(link, str) for link in links
        ):
            raise ValueError("QA evidence must be absolute http(s) URLs")
        clean_evidence = [link for value in links if (link := value.strip())]
        if not all(is_http_url(link) for link in clean_evidence):
            raise ValueError("QA evidence must be absolute http(s) URLs")
        clean_findings = findings.strip()
        if verdict == "pass" and not clean_evidence:
            raise ValueError("evidence is required for QA pass")
        if verdict == "fail" and not clean_findings:
            raise ValueError("findings are required for QA fail")

        reviewer = (reviewer or "elara").strip() or "elara"
        state = "Done" if verdict == "pass" else "In Progress"
        reviewed_at = row["qa_reviewed_at"] or _iso_now()
        result = {
            "identifier": identifier,
            "state": state,
            "verdict": verdict,
            "findings": clean_findings,
            "evidence": clean_evidence,
            "reviewed_at": reviewed_at,
            "reviewer": reviewer,
        }
        if row["qa_verdict"]:
            if (
                row["state"] == state
                and row["qa_verdict"] == verdict
                and row["qa_findings"] == clean_findings
                and json.loads(row["qa_evidence"]) == clean_evidence
                and row["qa_reviewer"] == reviewer
            ):
                return result
            raise ValueError("a different QA review already exists for this submission")
        if row["state"] != "In Review":
            raise ValueError("issue must be In Review for QA review")

        conn.execute(
            """
            UPDATE issues
            SET qa_verdict=%s, qa_findings=%s, qa_evidence=%s, qa_reviewed_at=%s,
                qa_reviewer=%s, state=%s, started_at=COALESCE(started_at, %s),
                completed_at=%s WHERE id=%s
            """,
            (
                verdict,
                clean_findings,
                json.dumps(clean_evidence),
                reviewed_at,
                reviewer,
                state,
                reviewed_at,
                reviewed_at if verdict == "pass" else None,
                identifier,
            ),
        )
        _write_history(conn, identifier, "state", row["state"], state, reviewer)
        _write_history(
            conn, identifier, "qa_verdict", row["qa_verdict"], verdict, reviewer
        )
        conn.commit()
    if state == "Done" and row["parent_id"] is not None:
        _rollup_terminal_parents(identifier, row["parent_id"])
    return result


def update_priority(identifier: str, priority: int, actor: str = "elara") -> dict:
    if not 0 <= priority <= 4:
        raise ValueError("priority must be between 0 and 4")
    with pg_store.get_connection() as conn:
        row = _require_issue_row(conn, identifier, for_update=True)
        conn.execute(
            "UPDATE issues SET priority=%s WHERE id=%s", (priority, identifier)
        )
        if row["priority"] != priority:
            _write_history(
                conn, identifier, "priority", row["priority"], priority, actor
            )
        conn.commit()
    return {"identifier": identifier, "priority": priority}


def delete_issue(identifier: str) -> dict:
    with pg_store.get_connection() as conn:
        cursor = conn.execute("DELETE FROM issues WHERE id=%s", (identifier,))
        conn.commit()
        return {"identifier": identifier, "deleted": cursor.rowcount > 0}


def _find_user(conn, email: str) -> dict | None:
    return _row_dict(
        conn.execute(
            "SELECT id, name, email FROM users WHERE lower(email)=lower(%s)", (email,)
        ).fetchone(),
        ("id", "name", "email"),
    )


def find_user_by_email(email: str) -> dict | None:
    with pg_store.get_connection() as conn:
        return _find_user(conn, email)


def update_assignee(identifier: str, email: str, actor: str = "elara") -> dict:
    with pg_store.get_connection() as conn:
        user = _find_user(conn, email)
        if user is None:
            raise ValueError(f"user {email} not found")
        row = _require_issue_row(conn, identifier, for_update=True)
        name = user["name"]
        conn.execute("UPDATE issues SET assignee=%s WHERE id=%s", (name, identifier))
        _write_history(conn, identifier, "assignee", row["assignee"], name, actor)
        conn.commit()
    return {"identifier": identifier, "assignee": name}


def add_comment(identifier: str, body: str, author: str) -> dict:
    with pg_store.get_connection() as conn:
        _require_issue_row(conn, identifier, for_update=True)
        created_at = _iso_now()
        timestamp = datetime.fromisoformat(created_at)
        comment_id = f"{identifier}#c{created_at}"
        while conn.execute(
            "SELECT id FROM issue_comments WHERE id=%s", (comment_id,)
        ).fetchone():
            timestamp += timedelta(microseconds=1)
            comment_id = f"{identifier}#c{timestamp.isoformat()}"
        conn.execute(
            _INSERT_COMMENT, (comment_id, identifier, author, body, created_at)
        )
        conn.commit()
    return {
        "id": comment_id,
        "issue_id": identifier,
        "author": author,
        "body": body,
        "created_at": created_at,
    }


def add_label(identifier: str, label: str, actor: str = "elara") -> None:
    with pg_store.get_connection() as conn:
        _require_issue_row(conn, identifier, for_update=True)
        cursor = conn.execute(_INSERT_LABEL, (identifier, label))
        if cursor.rowcount > 0:
            _write_history(conn, identifier, "label", None, label, actor)
        conn.commit()


def remove_label(identifier: str, label: str, actor: str = "elara") -> None:
    with pg_store.get_connection() as conn:
        _require_issue_row(conn, identifier, for_update=True)
        cursor = conn.execute(
            "DELETE FROM issue_labels WHERE issue_id=%s AND label=%s",
            (identifier, label),
        )
        if cursor.rowcount > 0:
            _write_history(conn, identifier, "label", label, None, actor)
        conn.commit()


def _activity(conn, identifier: str, state: str) -> dict:
    comments = [
        _row_dict(row, _COMMENT_COLUMNS)
        for row in conn.execute(
            "SELECT id, issue_id, author, body, created_at "
            'FROM issue_comments WHERE issue_id=%s ORDER BY id COLLATE "C"',
            (identifier,),
        ).fetchall()
    ]
    history = [
        _row_dict(row, _HISTORY_COLUMNS)
        for row in conn.execute(
            "SELECT id, issue_id, field, old_value, new_value, actor, at "
            'FROM issue_history WHERE issue_id=%s ORDER BY id COLLATE "C"',
            (identifier,),
        ).fetchall()
    ]
    activity = {"state": state, "comments": comments, "history": history}
    encoded = json.dumps(activity, sort_keys=True, separators=(",", ":")).encode()
    activity["revision"] = hashlib.sha256(encoded).hexdigest()
    comments.sort(key=lambda row: activity_sort_key(row, "created_at"))
    history.sort(key=lambda row: activity_sort_key(row, "at"))
    return activity


def get_activity(identifier: str) -> dict:
    with pg_store.get_connection() as conn:
        row = _require_issue_row(conn, identifier)
        return _activity(conn, identifier, row["state"])
