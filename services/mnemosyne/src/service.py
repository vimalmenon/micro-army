import contextvars
import json
import logging
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from auth import VALID_STATES
from config import settings
from db import get_connection
from fastapi import HTTPException
from models import compact_issue, extract_acceptance_criteria

from shared.issue_activity import activity_sort_key, read_issue_activity
from shared.profiles import (
    PROFILE_LABEL_PREFIX,
    STORY_PROFILES,
    profile_labels,
    validate_profile_if_present,
)
from shared.qa_evidence import is_http_url

logger = logging.getLogger(__name__)

_in_flight_state_updates: contextvars.ContextVar[frozenset[str]] = (
    contextvars.ContextVar("mnemosyne_in_flight_state_updates", default=frozenset())
)


def validate_profile_labels(labels: list[str] | tuple[str, ...] | None) -> str:
    """Return the single allowlisted profile:* label or raise HTTPException 422.

    Uses the shared STORY_PROFILES allowlist for create_issue callers requiring
    an explicit profile. Missing, multiple, and unknown profile labels fail.
    """
    found = profile_labels(labels)
    allowed = ", ".join(f"{PROFILE_LABEL_PREFIX}{name}" for name in STORY_PROFILES)
    if not found:
        raise HTTPException(
            status_code=422, detail=f"story needs exactly one profile label ({allowed})"
        )
    if len(found) > 1:
        raise HTTPException(
            status_code=422,
            detail=f"story has multiple profile labels: {', '.join(sorted(found))}",
        )
    label = found[0]
    name = label[len(PROFILE_LABEL_PREFIX) :]
    if name not in STORY_PROFILES:
        raise HTTPException(
            status_code=422,
            detail=f"unknown profile '{name}' (allowed: {', '.join(STORY_PROFILES)})",
        )
    return label


def _iso_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize_specs_value(value):
    if isinstance(value, dict):
        return {
            str(key).strip(): _normalize_specs_value(item)
            for key, item in sorted(
                value.items(), key=lambda pair: str(pair[0]).strip()
            )
        }
    if isinstance(value, (list, tuple)):
        return [_normalize_specs_value(item) for item in value]
    if isinstance(value, str):
        return " ".join(value.split())
    return value


def canonicalize_specs(specs):
    """Return a canonical JSON representation with sorted keys and normalized whitespace."""
    if isinstance(specs, str):
        try:
            specs = json.loads(specs)
        except (TypeError, ValueError):
            return " ".join(specs.split())
    return json.dumps(
        _normalize_specs_value(specs),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )


def specs_are_identical(incoming, stored) -> bool:
    """Return True when incoming and stored specs match after canonicalization."""
    if incoming is None or stored is None:
        return incoming is None and stored is None
    return canonicalize_specs(incoming) == canonicalize_specs(stored)


specs_identical = specs_are_identical
_specs_are_identical = specs_are_identical
normalize_specs = canonicalize_specs


def _next_identifier(conn) -> str:
    row = conn.execute("SELECT value FROM seq WHERE id='issue-seq'").fetchone()
    nxt = (row[0] if row else 0) + 1
    conn.execute("UPDATE seq SET value=? WHERE id='issue-seq'", (nxt,))
    return f"COM-{nxt}"


def _get_acceptance_criteria(row) -> str:
    """Get acceptance_criteria from row, handling both dict and sqlite3.Row."""
    try:
        value = row["acceptance_criteria"]
        return value if value else extract_acceptance_criteria(row["description"])
    except (KeyError, IndexError, TypeError):
        return extract_acceptance_criteria(row["description"])


def _get_test_notes(row) -> str:
    """Get test_notes from row, handling both dict and sqlite3.Row."""
    try:
        return row["test_notes"] or ""
    except (KeyError, IndexError, TypeError):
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


def build_issue_dict(conn, row, labels: list[str] | None = None) -> dict:
    if labels is None:
        labels = [
            label["label"]
            for label in conn.execute(
                "SELECT label FROM issue_labels WHERE issue_id=? ORDER BY label",
                (row["id"],),
            ).fetchall()
        ]
    try:
        evidence = json.loads(row["qa_evidence"])
    except (ValueError, TypeError):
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
                "SELECT id FROM issues WHERE parent_id=? AND id<>? ORDER BY id",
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
        "labels": list(labels),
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


def _use_dynamo() -> bool:
    return settings.store_backend == "dynamo"


def _use_postgres() -> bool:
    return settings.store_backend == "postgres"


def list_issues(
    state: str | None = None,
    limit: int = 50,
    offset: int = 0,
    cursor: str | None = None,
    label: str | None = None,
    *,
    compact: bool = False,
) -> dict:
    if _use_dynamo():
        import dynamo_service

        return dynamo_service.list_issues(
            state, limit, offset, cursor, label, compact=compact
        )
    if _use_postgres():
        import pg_service

        return pg_service.list_issues(
            state, limit, offset, cursor, label, compact=compact
        )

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
    conn = get_connection()
    try:
        clauses, params = [], []
        if state is not None:
            clauses.append("state = ?")
            params.append(state)
        if label is not None:
            clauses.append(
                "EXISTS (SELECT 1 FROM issue_labels WHERE issue_id=issues.id AND label=?)"
            )
            params.append(label)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""

        total = conn.execute(f"SELECT COUNT(*) FROM issues{where}", params).fetchone()[
            0
        ]

        rows = conn.execute(
            f"""
            SELECT id, title, description, state, priority, parent_id, url,
                   created_at, created_by, started_at, completed_at, assignee,
                   grooming_started_at, grooming_completed_at,
                   qa_verdict, qa_findings, qa_evidence, qa_reviewed_at, qa_reviewer,
                   qa_submission_token, qa_specs_revision,
                   acceptance_criteria, test_notes, ux_reviews
            FROM issues{where}
            ORDER BY created_at DESC, id DESC
            LIMIT ? OFFSET ?
            """,
            (*params, limit, offset),
        ).fetchall()

        labels_by_issue: dict[str, list[str]] = {}
        if rows:
            placeholders = ",".join("?" for _ in rows)
            for label_row in conn.execute(
                "SELECT issue_id, label FROM issue_labels "
                f"WHERE issue_id IN ({placeholders}) ORDER BY label",
                tuple(row["id"] for row in rows),
            ):
                labels_by_issue.setdefault(label_row["issue_id"], []).append(
                    label_row["label"]
                )

        items = [
            build_issue_dict(conn, row, labels_by_issue.get(row["id"], []))
            for row in rows
        ]
        return {
            "items": [compact_issue(item) for item in items] if compact else items,
            "total": total,
            "next_cursor": str(offset + limit) if offset + limit < total else None,
        }
    finally:
        conn.close()


def create_issue(
    title: str,
    description: str = "",
    priority: int | None = None,
    parent_id: str | None = None,
    actor: str = "elara",
    labels: list[str] | None = None,
) -> dict:
    if _use_dynamo():
        import dynamo_service

        return dynamo_service.create_issue(
            title, description, priority, parent_id, actor, labels
        )
    if _use_postgres():
        import pg_service

        return pg_service.create_issue(
            title, description, priority, parent_id, actor, labels
        )
    label_list = sorted(set(labels or ()))
    validate_profile_if_present(label_list)
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        identifier = _next_identifier(conn)
        if parent_id == identifier:
            raise ValueError("issue cannot be its own parent")

        conn.execute(
            """
            INSERT INTO issues (
                id, title, description, state, priority, parent_id, url,
                created_at, created_by
            ) VALUES (?, ?, ?, 'Backlog', ?, ?, NULL, ?, ?)
            """,
            (identifier, title, description, priority, parent_id, _iso_now(), actor),
        )

        conn.execute(
            """
            INSERT INTO issue_history (
                id, issue_id, field, old_value, new_value, actor, at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                f"{identifier}#{_iso_now()}#created",
                identifier,
                "created",
                None,
                title,
                actor,
                _iso_now(),
            ),
        )

        for label in label_list:
            conn.execute(
                "INSERT OR IGNORE INTO issue_labels (issue_id, label) VALUES (?, ?)",
                (identifier, label),
            )

        conn.commit()
        return {"identifier": identifier, "url": None, "created_by": actor}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def import_issues(issues: list[dict]) -> dict:
    """Upsert a batch of full-fidelity issues (idempotent by identifier).

    Preserves historical states on insert; existing issues must pass the Done
    gate on state changes. Deterministically replaces labels and comments.
    """
    if _use_dynamo():
        import dynamo_service

        return dynamo_service.import_issues(issues)
    if _use_postgres():
        import pg_service

        return pg_service.import_issues(issues)
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        imported = updated = max_number = 0

        for issue in issues:
            identifier = issue["identifier"]
            state = next(
                (
                    s
                    for s in VALID_STATES
                    if s.casefold() == issue["state"].strip().casefold()
                ),
                issue["state"],
            )
            row = conn.execute(
                "SELECT state, description, qa_verdict, qa_specs_revision "
                "FROM issues WHERE id=?",
                (identifier,),
            ).fetchone()
            description_changed = row and row["description"] != issue["description"]
            if row:
                _require_done_sign_off(row, state)
                _require_specs_published(row, state)
                if description_changed and row["state"] == state == "In Review":
                    state = "In Progress"
                updated += 1
            else:
                imported += 1

            conn.execute(
                """
                INSERT INTO issues (
                    id, title, description, state, priority, parent_id, url,
                    created_at, created_by, started_at, completed_at, assignee, linear_id
                ) VALUES (
                    :identifier, :title, :description, :state, :priority,
                    :parent_id, :url, :created_at,
                    COALESCE(NULLIF(:created_by, ''), 'elara'), :started_at, :completed_at,
                    :assignee, :linear_id
                )
                ON CONFLICT(id) DO UPDATE SET
                    title=excluded.title,
                    description=excluded.description,
                    state=excluded.state,
                    priority=excluded.priority,
                    parent_id=excluded.parent_id,
                    url=excluded.url,
                    created_at=excluded.created_at,
                    created_by=COALESCE(NULLIF(:created_by, ''), issues.created_by),
                    started_at=excluded.started_at,
                    completed_at=excluded.completed_at,
                    assignee=excluded.assignee,
                    linear_id=excluded.linear_id
                """,
                {**issue, "state": state, "created_by": issue.get("created_by")},
            )
            if description_changed:
                _reset_qa_review(
                    conn, identifier, uuid4().hex if state == "In Review" else None
                )
            else:
                _invalidate_qa_review(
                    conn, identifier, row["state"] if row else "", state
                )

            conn.execute("DELETE FROM issue_labels WHERE issue_id=?", (identifier,))
            conn.executemany(
                "INSERT INTO issue_labels (issue_id, label) VALUES (?, ?)",
                ((identifier, label) for label in sorted(set(issue["labels"]))),
            )

            conn.execute("DELETE FROM issue_comments WHERE issue_id=?", (identifier,))
            conn.executemany(
                """
                INSERT INTO issue_comments (id, issue_id, author, body, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    (
                        f"{identifier}#{index}",
                        identifier,
                        comment.get("author"),
                        comment.get("body", ""),
                        comment.get("created_at"),
                    )
                    for index, comment in enumerate(issue["comments"])
                ),
            )

            if row and row["state"] != issue["state"]:
                _write_history(
                    conn, identifier, "state", row["state"], issue["state"], "import"
                )

            match = re.fullmatch(r"COM-(\d+)", identifier)
            if match:
                max_number = max(max_number, int(match[1]))

        if max_number:
            conn.execute(
                "UPDATE seq SET value=MAX(value, ?) WHERE id='issue-seq'",
                (max_number,),
            )

        conn.commit()
        return {"imported": imported, "updated": updated, "total": len(issues)}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _write_history(
    conn, issue_id: str, field: str, old_value, new_value, actor: str
) -> None:
    old_text = None if old_value is None else str(old_value)
    new_text = None if new_value is None else str(new_value)
    existing = conn.execute(
        "SELECT 1 FROM issue_history "
        "WHERE issue_id=? AND field=? AND old_value IS ? AND new_value IS ? LIMIT 1",
        (issue_id, field, old_text, new_text),
    ).fetchone()
    if existing is not None:
        return

    conn.execute(
        """
        INSERT INTO issue_history (
            id, issue_id, field, old_value, new_value, actor, at
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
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


def get_issue(identifier: str) -> dict | None:
    if _use_dynamo():
        import dynamo_service

        return dynamo_service.get_issue(identifier)
    if _use_postgres():
        import pg_service

        return pg_service.get_issue(identifier)
    conn = get_connection()
    try:
        row = conn.execute(
            """
            SELECT id, title, description, state, priority, parent_id, url,
                   created_at, created_by, started_at, completed_at, assignee,
                   grooming_started_at, grooming_completed_at,
                   qa_verdict, qa_findings, qa_evidence, qa_reviewed_at, qa_reviewer,
                   qa_submission_token, qa_specs_revision,
                   acceptance_criteria, test_notes, ux_reviews
            FROM issues
            WHERE id=?
            """,
            (identifier,),
        ).fetchone()
        return build_issue_dict(conn, row) if row else None
    finally:
        conn.close()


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
    if _use_dynamo():
        import dynamo_service

        return dynamo_service.update_issue(
            identifier,
            title,
            description,
            parent=parent,
            priority=priority,
            acceptance_criteria=acceptance_criteria,
            test_notes=test_notes,
            ux_reviews=ux_reviews,
            invalidate_qa=invalidate_qa,
            qa_specs_revision=qa_specs_revision,
            expected_qa_specs_revision=expected_qa_specs_revision,
            caller=caller,
            source=source,
        )
    if _use_postgres():
        import pg_service

        return pg_service.update_issue(
            identifier,
            title,
            description,
            parent=parent,
            priority=priority,
            acceptance_criteria=acceptance_criteria,
            test_notes=test_notes,
            ux_reviews=ux_reviews,
            invalidate_qa=invalidate_qa,
            qa_specs_revision=qa_specs_revision,
            expected_qa_specs_revision=expected_qa_specs_revision,
            caller=caller,
            source=source,
        )
    if (
        title is None
        and description is None
        and parent is None
        and acceptance_criteria is None
        and test_notes is None
        and ux_reviews is None
        and not invalidate_qa
        and qa_specs_revision is None
    ):
        return {"identifier": identifier}

    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT title, description, state, qa_verdict, qa_specs_revision, parent_id "
            "FROM issues WHERE id=?",
            (identifier,),
        ).fetchone()

        if not row:
            raise ValueError(f"issue {identifier} not found")

        old_parent = row["parent_id"] or None
        new_parent = old_parent
        if parent is not None:
            new_parent = parent.strip() or None
            if new_parent == identifier:
                raise ValueError("issue cannot be its own parent")
            if (
                new_parent is not None
                and not conn.execute(
                    "SELECT 1 FROM issues WHERE id=?", (new_parent,)
                ).fetchone()
            ):
                raise ValueError(f"parent issue {new_parent} not found")

        # Preserve Done+pass sign-off unless the PATCH explicitly invalidates QA.
        if (
            qa_specs_revision is not None
            and qa_specs_revision.startswith("pending:")
            and row["state"] == "Done"
            and row["qa_verdict"] == "pass"
            and not invalidate_qa
        ):
            return {"identifier": identifier, "title": row["title"]}

        previous_revision = row["qa_specs_revision"]
        specs_match_stored = specs_are_identical(qa_specs_revision, previous_revision)
        if not invalidate_qa and qa_specs_revision is not None and specs_match_stored:
            return {"identifier": identifier, "title": row["title"]}

        begin_edit = False
        if qa_specs_revision is not None and not specs_match_stored:
            begin_edit = qa_specs_revision.startswith("pending:")
            valid_transition = (
                not (previous_revision or "").startswith("pending:")
                if begin_edit
                else previous_revision == f"pending:{qa_specs_revision}"
            )
            if previous_revision != expected_qa_specs_revision or not valid_transition:
                raise ValueError("story specs publication changed; retry the edit")
            conn.execute(
                "UPDATE issues SET qa_specs_revision=? WHERE id=?",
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

        # Build UPDATE with optional fields
        updates = ["title=?", "description=?", "parent_id=?"]
        params = [new_title, new_description, new_parent]
        if acceptance_criteria is not None:
            updates.append("acceptance_criteria=?")
            params.append(acceptance_criteria)
        if test_notes is not None:
            updates.append("test_notes=?")
            params.append(test_notes)
        if ux_reviews is not None:
            updates.append("ux_reviews=?")
            params.append(json.dumps(ux_reviews))
        params.append(identifier)

        conn.execute(
            f"UPDATE issues SET {', '.join(updates)} WHERE id=?",
            params,
        )

        if title is not None and title != row["title"]:
            _write_history(conn, identifier, "title", row["title"], title, "elara")

        if description is not None and description != row["description"]:
            _write_history(
                conn,
                identifier,
                "description",
                row["description"],
                description,
                "elara",
            )

        if parent is not None and new_parent != old_parent:
            _write_history(conn, identifier, "parent", old_parent, new_parent, "elara")
            # Write governance audit entry (fail-soft)
            try:
                import governance_audit
                governance_audit.write_audit_entry(
                    story_id=identifier,
                    field="parent",
                    old_value=old_parent,
                    new_value=new_parent,
                    actor="elara",
                    source="api",
                )
            except Exception as exc:
                import logging
                logging.getLogger(__name__).error(
                    "governance audit write failed for %s.parent: %s",
                    identifier,
                    exc,
                )

        if begin_edit or invalidate_qa or new_description != row["description"]:
            _reset_qa_review(conn, identifier)
            if row["state"] == "In Review" or (
                begin_edit and row["state"] == "Done" and row["qa_verdict"] == "pass"
            ):
                conn.execute(
                    "UPDATE issues SET state='In Progress', completed_at=NULL WHERE id=?",
                    (identifier,),
                )
                _write_history(
                    conn, identifier, "state", row["state"], "In Progress", "elara"
                )

        conn.commit()
        return {"identifier": identifier, "title": new_title}
    finally:
        conn.close()


def _require_done_sign_off(row, state: str) -> None:
    if state == "Done" and row["state"] != "Done":
        if row["state"] != "In Review":
            raise ValueError("story must be In Review with QA sign-off before Done")
        if row["qa_verdict"] != "pass":
            raise ValueError("QA sign-off (pass) is required before Done")


def _require_specs_published(row, state: str) -> None:
    if state == "In Review" and (row["qa_specs_revision"] or "").startswith("pending:"):
        raise ValueError("story specs publication in progress; retry after it finishes")


def _reset_qa_review(conn, identifier: str, token: str | None = None) -> None:
    conn.execute(
        """
        UPDATE issues
        SET qa_verdict=NULL, qa_findings='', qa_evidence='[]',
            qa_reviewed_at=NULL, qa_reviewer=NULL, qa_submission_token=?
        WHERE id=?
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


_TERMINAL_STATES = {"Done", "Canceled", "Archived", "Duplicate"}


class StateConflictError(ValueError):
    pass


def _propagation_targets(conn, identifier: str) -> tuple[str | None, list[dict]]:
    """Collect the started_at propagation targets for an issue, once per call.

    Returns the issue's parent id (or None) and its direct children rows
    (``{"id": ..., "started_at": ...}``), deduplicated by id and excluding the
    issue itself. Raises ValueError when an issue is its own parent (the same
    guard ``create_issue`` enforces).
    """
    row = conn.execute(
        "SELECT parent_id FROM issues WHERE id=?", (identifier,)
    ).fetchone()
    parent_id = (row["parent_id"] or None) if row is not None else None
    if parent_id == identifier:
        raise ValueError("issue cannot be its own parent")

    children: dict[str, dict] = {}
    for child in conn.execute(
        "SELECT id, started_at FROM issues WHERE parent_id=?", (identifier,)
    ):
        child_id = child["id"]
        if child_id != identifier and child_id not in children:
            children[child_id] = dict(child)

    return parent_id, list(children.values())


def _propagate_parent_started_at(
    child: dict[str, str | None], transitioned_at: str
) -> None:
    """Write a parent's started_at when a child transitions to In Progress/In Review.

    Only writes when the parent exists and its started_at is NULL. Uses a direct
    store update (never re-enters update_state) and fails soft: missing parents
    and store errors are logged and never raised.
    """
    child_identifier = child.get("identifier")
    parent_id = child.get("parent_id")
    if parent_id is None:
        logger.info(
            "parent started_at propagation skipped for %s: no parent",
            child_identifier,
        )
        return

    try:
        conn = get_connection()
        try:
            conn.execute("BEGIN IMMEDIATE")
            parent = conn.execute(
                "SELECT started_at FROM issues WHERE id=?", (parent_id,)
            ).fetchone()
            if parent is None:
                conn.rollback()
                logger.info(
                    "parent started_at propagation skipped for %s: parent %s not found",
                    child_identifier,
                    parent_id,
                )
                return
            if parent["started_at"] is not None:
                conn.rollback()
                logger.info(
                    "parent started_at propagation skipped for %s: parent %s already started",
                    child_identifier,
                    parent_id,
                )
                return
            cursor = conn.execute(
                "UPDATE issues SET started_at=? WHERE id=? AND started_at IS NULL",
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
        finally:
            conn.close()
    except Exception:
        logger.error(
            "parent started_at propagation failed for child %s (parent %s)",
            child_identifier,
            parent_id,
            exc_info=True,
        )


def _rollup_terminal_parents(child_identifier: str, parent_id: str | None) -> None:
    """Close eligible containers without applying ordinary story transition gates."""
    if parent_id is None:
        return

    try:
        conn = get_connection()
        try:
            conn.execute("BEGIN IMMEDIATE")
            visited: set[str] = set()
            while parent_id is not None and parent_id not in visited:
                visited.add(parent_id)
                parent = conn.execute(
                    "SELECT id, state, parent_id, grooming_completed_at "
                    "FROM issues WHERE id=?",
                    (parent_id,),
                ).fetchone()
                if parent is None or parent["state"] in _TERMINAL_STATES:
                    break

                children = conn.execute(
                    "SELECT id, state FROM issues WHERE parent_id=? AND id<>?",
                    (parent_id, parent_id),
                ).fetchall()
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
                    "UPDATE issues SET state='Done', completed_at=?, "
                    "grooming_completed_at=? WHERE id=?",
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
            conn.rollback()
            raise
        finally:
            conn.close()
    except Exception:
        logger.error(
            "container rollup failed for child %s (parent %s)",
            child_identifier,
            parent_id,
            exc_info=True,
        )


def _set_started_at_if_null(conn, target_id: str, value: str) -> None:
    """Set a target issue's started_at to value only when it is currently NULL."""
    row = conn.execute(
        "SELECT started_at FROM issues WHERE id=?", (target_id,)
    ).fetchone()
    if row is None or row["started_at"] is not None:
        return
    conn.execute(
        "UPDATE issues SET started_at=? WHERE id=? AND started_at IS NULL",
        (value, target_id),
    )


def _derive_started_at_from_children(
    conn: sqlite3.Connection, identifier: str, children: list[dict]
) -> None:
    """Backfill a terminal issue's missing started_at from its children."""
    try:
        row = conn.execute(
            "SELECT started_at FROM issues WHERE id=?", (identifier,)
        ).fetchone()
        if row is None or row["started_at"] is not None:
            return

        child_start_times: list[str] = []
        for child in children:
            if child is None:
                continue
            value = child.get("started_at")
            if value is None:
                continue
            if not isinstance(value, str):
                raise TypeError("child started_at must be a string or None")
            if value.strip():
                child_start_times.append(value.strip())
        if child_start_times:
            _set_started_at_if_null(conn, identifier, min(child_start_times))
    except Exception:
        logger.error(
            "Failed to derive terminal started_at for %s from child timestamps",
            identifier,
            exc_info=True,
        )


def _update_state_impl(
    identifier: str,
    state: str,
    actor: str = "elara",
    expected_state: str | None = None,
    expected_revision: str | None = None,
) -> dict:
    if state not in VALID_STATES:
        raise HTTPException(status_code=400, detail=f"invalid state '{state}'")

    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT state, started_at, completed_at, grooming_started_at, "
            "grooming_completed_at, qa_verdict, qa_specs_revision "
            "FROM issues WHERE id=?",
            (identifier,),
        ).fetchone()

        if not row:
            raise ValueError(f"issue {identifier} not found")
        if expected_state is not None and row["state"] != expected_state:
            raise StateConflictError(
                f"issue {identifier} is in state {row['state']!r}, expected {expected_state!r}"
            )
        if expected_revision is not None:
            activity = read_issue_activity(conn, identifier, row["state"])
            if activity["revision"] != expected_revision:
                raise StateConflictError(
                    f"issue {identifier} activity revision changed"
                )

        _require_done_sign_off(row, state)
        _require_specs_published(row, state)
        parent_id, children = _propagation_targets(conn, identifier)
        if row["state"] == state:
            return {"identifier": identifier, "state": state}

        started_at = row["started_at"]
        completed_at = row["completed_at"]
        if row["state"] in _TERMINAL_STATES and state not in _TERMINAL_STATES:
            completed_at = None

        if state in {"In Progress", "In Review"} and started_at is None:
            started_at = _iso_now()

        if state in _TERMINAL_STATES:
            if completed_at is None:
                completed_at = _iso_now()

        grooming_started_at = row["grooming_started_at"]
        grooming_completed_at = row["grooming_completed_at"]
        if (
            state == "Grooming"
            and row["state"] != "Grooming"
            and grooming_started_at is None
        ):
            grooming_started_at = _iso_now()
        if row["state"] == "Grooming" and state != "Grooming":
            grooming_completed_at = _iso_now()

        if started_at == row["started_at"]:
            conn.execute(
                """
                UPDATE issues
                SET state=?, completed_at=?,
                    grooming_started_at=?, grooming_completed_at=?
                WHERE id=?
                """,
                (
                    state,
                    completed_at,
                    grooming_started_at,
                    grooming_completed_at,
                    identifier,
                ),
            )
        else:
            conn.execute(
                """
                UPDATE issues
                SET state=?, started_at=?, completed_at=?,
                    grooming_started_at=?, grooming_completed_at=?
                WHERE id=?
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

        if row["state"] != state:
            if state in _TERMINAL_STATES:
                _derive_started_at_from_children(conn, identifier, children)
            _invalidate_qa_review(conn, identifier, row["state"], state)
            _write_history(conn, identifier, "state", row["state"], state, actor)
            # Write governance audit entry (fail-soft)
            try:
                import governance_audit
                governance_audit.write_audit_entry(
                    story_id=identifier,
                    field="state",
                    old_value=row["state"],
                    new_value=state,
                    actor=actor,
                    source="api",
                )
            except Exception as exc:
                import logging
                logging.getLogger(__name__).error(
                    "governance audit write failed for %s.state: %s",
                    identifier,
                    exc,
                )

        conn.commit()
        if (
            row["state"] != state
            and state in _TERMINAL_STATES
            and parent_id is not None
        ):
            _rollup_terminal_parents(identifier, parent_id)
        if (
            row["state"] != state
            and state in {"In Progress", "In Review"}
            and started_at is not None
        ):
            _propagate_parent_started_at(
                {"identifier": identifier, "parent_id": parent_id}, started_at
            )
        return {"identifier": identifier, "state": state}
    finally:
        conn.close()


def update_state(
    identifier: str,
    state: str,
    actor: str = "elara",
    expected_state: str | None = None,
    expected_revision: str | None = None,
) -> dict:
    """Update issue state, ignoring nested/re-entrant calls for the same issue."""
    if _use_dynamo():
        import dynamo_service

        return dynamo_service.update_state(
            identifier, state, actor, expected_state, expected_revision
        )
    if _use_postgres():
        import pg_service

        return pg_service.update_state(
            identifier, state, actor, expected_state, expected_revision
        )
    if state not in VALID_STATES:
        raise HTTPException(status_code=400, detail=f"invalid state '{state}'")
    in_flight = _in_flight_state_updates.get()
    if identifier in in_flight:
        logger.info("update_state re-entrant call ignored for %s", identifier)
        return {"identifier": identifier, "state": state}
    token = _in_flight_state_updates.set(in_flight | {identifier})
    try:
        return _update_state_impl(
            identifier,
            state,
            actor=actor,
            expected_state=expected_state,
            expected_revision=expected_revision,
        )
    finally:
        _in_flight_state_updates.reset(token)


def record_qa_review(
    identifier: str,
    verdict: str,
    findings: str = "",
    evidence: list[str] | tuple[str, ...] | str | None = None,
    reviewer: str | None = "elara",
    *,
    submission_token: str,
) -> dict:
    if _use_dynamo():
        import dynamo_service

        return dynamo_service.record_qa_review(
            identifier,
            verdict,
            findings,
            evidence,
            reviewer,
            submission_token=submission_token,
        )
    if _use_postgres():
        import pg_service

        return pg_service.record_qa_review(
            identifier,
            verdict,
            findings,
            evidence,
            reviewer,
            submission_token=submission_token,
        )
    verdict = verdict.strip().lower()
    if verdict not in {"pass", "fail"}:
        raise ValueError("verdict must be 'pass' or 'fail'")

    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            """SELECT state, parent_id, qa_verdict, qa_submission_token, qa_findings,
                      qa_evidence, qa_reviewed_at, qa_reviewer, qa_specs_revision
               FROM issues WHERE id=?""",
            (identifier,),
        ).fetchone()
        if not row:
            raise ValueError(f"issue {identifier} not found")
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
        result = {
            "identifier": identifier,
            "state": state,
            "verdict": verdict,
            "findings": clean_findings,
            "evidence": clean_evidence,
            "reviewed_at": row["qa_reviewed_at"] or _iso_now(),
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

        reviewed_at = result["reviewed_at"]
        conn.execute(
            """
            UPDATE issues
            SET qa_verdict=?, qa_findings=?, qa_evidence=?, qa_reviewed_at=?,
                qa_reviewer=?, state=?, started_at=COALESCE(started_at, ?),
                completed_at=?
            WHERE id=?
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
        if row["qa_verdict"] != verdict:
            _write_history(
                conn, identifier, "qa_verdict", row["qa_verdict"], verdict, reviewer
            )
        conn.commit()
        if state in _TERMINAL_STATES and row["parent_id"] is not None:
            _rollup_terminal_parents(identifier, row["parent_id"])
        return result
    finally:
        conn.close()


def update_priority(identifier: str, priority: int, actor: str = "elara") -> dict:
    if _use_dynamo():
        import dynamo_service

        return dynamo_service.update_priority(identifier, priority, actor)
    if _use_postgres():
        import pg_service

        return pg_service.update_priority(identifier, priority, actor)
    if not 0 <= priority <= 4:
        raise ValueError("priority must be between 0 and 4")

    conn = get_connection()
    try:
        row = conn.execute(
            "SELECT priority FROM issues WHERE id=?",
            (identifier,),
        ).fetchone()

        if not row:
            raise ValueError(f"issue {identifier} not found")

        old_priority = row["priority"]
        conn.execute(
            "UPDATE issues SET priority=? WHERE id=?",
            (priority, identifier),
        )

        if old_priority != priority:
            _write_history(
                conn,
                identifier,
                "priority",
                old_priority,
                priority,
                actor,
            )
            # Write governance audit entry (fail-soft)
            try:
                import governance_audit
                governance_audit.write_audit_entry(
                    story_id=identifier,
                    field="priority",
                    old_value=str(old_priority) if old_priority is not None else None,
                    new_value=str(priority),
                    actor=actor,
                    source="api",
                )
            except Exception as exc:
                import logging
                logging.getLogger(__name__).error(
                    "governance audit write failed for %s.priority: %s",
                    identifier,
                    exc,
                )

        conn.commit()
        return {"identifier": identifier, "priority": priority}
    finally:
        conn.close()


def delete_issue(identifier: str) -> dict:
    if _use_dynamo():
        import dynamo_service

        return dynamo_service.delete_issue(identifier)
    if _use_postgres():
        import pg_service

        return pg_service.delete_issue(identifier)
    conn = get_connection()
    try:
        cursor = conn.execute(
            "DELETE FROM issues WHERE id=?",
            (identifier,),
        )
        conn.commit()
        return {
            "identifier": identifier,
            "deleted": cursor.rowcount > 0,
        }
    finally:
        conn.close()


def find_user_by_email(email: str) -> dict | None:
    if _use_dynamo():
        import dynamo_service

        return dynamo_service.find_user_by_email(email)
    if _use_postgres():
        import pg_service

        return pg_service.find_user_by_email(email)
    conn = get_connection()
    try:
        row = conn.execute(
            """
            SELECT id, name, email
            FROM users
            WHERE lower(email) = lower(?)
            """,
            (email,),
        ).fetchone()

        if not row:
            return None

        return {
            "id": row["id"],
            "name": row["name"],
            "email": row["email"],
        }
    finally:
        conn.close()


def update_assignee(identifier: str, email: str, actor: str = "elara") -> dict:
    if _use_dynamo():
        import dynamo_service

        return dynamo_service.update_assignee(identifier, email, actor)
    if _use_postgres():
        import pg_service

        return pg_service.update_assignee(identifier, email, actor)
    user = find_user_by_email(email)
    if not user:
        raise ValueError(f"user {email} not found")

    conn = get_connection()
    try:
        row = conn.execute(
            "SELECT assignee FROM issues WHERE id=?",
            (identifier,),
        ).fetchone()

        if not row:
            raise ValueError(f"issue {identifier} not found")

        conn.execute(
            "UPDATE issues SET assignee=? WHERE id=?",
            (user["name"], identifier),
        )

        _write_history(
            conn,
            identifier,
            "assignee",
            row["assignee"],
            user["name"],
            actor,
        )

        conn.commit()
        return {
            "identifier": identifier,
            "assignee": user["name"],
        }
    finally:
        conn.close()


def _require_issue(conn, identifier: str) -> None:
    if not conn.execute("SELECT id FROM issues WHERE id=?", (identifier,)).fetchone():
        raise ValueError(f"issue {identifier} not found")


def get_activity(identifier: str) -> dict:
    if _use_dynamo():
        import dynamo_service

        return dynamo_service.get_activity(identifier)
    if _use_postgres():
        import pg_service

        return pg_service.get_activity(identifier)
    conn = get_connection()
    try:
        conn.execute("BEGIN")
        row = conn.execute(
            "SELECT state FROM issues WHERE id=?", (identifier,)
        ).fetchone()
        if not row:
            raise ValueError(f"issue {identifier} not found")
        activity = read_issue_activity(conn, identifier, row["state"])
        activity["comments"].sort(key=lambda row: activity_sort_key(row, "created_at"))
        activity["history"].sort(key=lambda row: activity_sort_key(row, "at"))
        return activity
    finally:
        conn.close()


def add_comment(identifier: str, body: str, author: str) -> dict:
    if _use_dynamo():
        import dynamo_service

        return dynamo_service.add_comment(identifier, body, author)
    if _use_postgres():
        import pg_service

        return pg_service.add_comment(identifier, body, author)
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        _require_issue(conn, identifier)

        created_at = _iso_now()
        timestamp = datetime.fromisoformat(created_at)
        comment_id = f"{identifier}#c{created_at}"
        while conn.execute(
            "SELECT id FROM issue_comments WHERE id=?", (comment_id,)
        ).fetchone():
            timestamp += timedelta(microseconds=1)
            comment_id = f"{identifier}#c{timestamp.isoformat()}"

        conn.execute(
            """
            INSERT INTO issue_comments (id, issue_id, author, body, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (comment_id, identifier, author, body, created_at),
        )
        conn.commit()
        return {
            "id": comment_id,
            "issue_id": identifier,
            "author": author,
            "body": body,
            "created_at": created_at,
        }
    finally:
        conn.close()


def add_label(identifier: str, label: str, actor: str = "elara") -> None:
    if _use_dynamo():
        import dynamo_service

        return dynamo_service.add_label(identifier, label, actor)
    if _use_postgres():
        import pg_service

        return pg_service.add_label(identifier, label, actor)
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        _require_issue(conn, identifier)
        cursor = conn.execute(
            "INSERT OR IGNORE INTO issue_labels (issue_id, label) VALUES (?, ?)",
            (identifier, label),
        )
        if cursor.rowcount > 0:
            _write_history(conn, identifier, "label", None, label, actor)
        conn.commit()
    finally:
        conn.close()


def remove_label(identifier: str, label: str, actor: str = "elara") -> None:
    if _use_dynamo():
        import dynamo_service

        return dynamo_service.remove_label(identifier, label, actor)
    if _use_postgres():
        import pg_service

        return pg_service.remove_label(identifier, label, actor)
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        _require_issue(conn, identifier)
        cursor = conn.execute(
            "DELETE FROM issue_labels WHERE issue_id=? AND label=?",
            (identifier, label),
        )
        if cursor.rowcount > 0:
            _write_history(conn, identifier, "label", label, None, actor)
        conn.commit()
    finally:
        conn.close()
