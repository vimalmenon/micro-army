import logging
import re
from datetime import datetime, timedelta, timezone

from auth import VALID_STATES
from db import get_connection
from fastapi import HTTPException

logger = logging.getLogger(__name__)


def _iso_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _next_identifier(conn) -> str:
    row = conn.execute("SELECT value FROM seq WHERE id='issue-seq'").fetchone()
    nxt = (row[0] if row else 0) + 1
    conn.execute("UPDATE seq SET value=? WHERE id='issue-seq'", (nxt,))
    return f"COM-{nxt}"


def build_issue_dict(conn, row) -> dict:
    labels = conn.execute(
        "SELECT label FROM issue_labels WHERE issue_id=? ORDER BY label",
        (row["id"],),
    ).fetchall()
    return {
        "identifier": row["id"],
        "title": row["title"],
        "description": row["description"],
        "created_at": row["created_at"],
        "created_by": row["created_by"],
        "started_at": row["started_at"],
        "completed_at": row["completed_at"],
        "state": row["state"],
        "priority": row["priority"],
        "assignee": row["assignee"] or None,
        "parent": row["parent_id"] or None,
        "url": row["url"] or None,
        "labels": [label["label"] for label in labels],
    }


def list_issues(state: str | None = None, limit: int = 50, offset: int = 0) -> dict:
    conn = get_connection()
    try:
        where = " WHERE state = ?" if state is not None else ""
        params = (state,) if state is not None else ()

        total = conn.execute(f"SELECT COUNT(*) FROM issues{where}", params).fetchone()[
            0
        ]

        rows = conn.execute(
            f"""
            SELECT id, title, description, state, priority, parent_id, url,
                   created_at, created_by, started_at, completed_at, assignee, linear_id
            FROM issues{where}
            ORDER BY created_at DESC, id DESC
            LIMIT ? OFFSET ?
            """,
            (*params, limit, offset),
        ).fetchall()

        return {
            "items": [build_issue_dict(conn, row) for row in rows],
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
) -> dict:
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        identifier = _next_identifier(conn)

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

        conn.commit()
        return {"identifier": identifier, "url": None, "created_by": actor}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def import_issues(issues: list[dict]) -> dict:
    """Upsert a batch of full-fidelity issues (idempotent by identifier).

    Preserves state/priority/parent/url/timestamps/assignee/linear_id verbatim,
    and deterministically replaces labels and comments for each issue so a
    re-run of the same payload leaves the database unchanged.
    """
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        imported = updated = max_number = 0

        for issue in issues:
            identifier = issue["identifier"]
            if conn.execute(
                "SELECT id FROM issues WHERE id=?", (identifier,)
            ).fetchone():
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
                {**issue, "created_by": issue.get("created_by")},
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
            None if old_value is None else str(old_value),
            None if new_value is None else str(new_value),
            actor,
            _iso_now(),
        ),
    )


def get_issue(identifier: str) -> dict | None:
    conn = get_connection()
    try:
        row = conn.execute(
            """
            SELECT id, title, description, state, priority, parent_id, url,
                   created_at, created_by, started_at, completed_at, assignee, linear_id
            FROM issues
            WHERE id=?
            """,
            (identifier,),
        ).fetchone()
        return build_issue_dict(conn, row) if row else None
    finally:
        conn.close()


def update_issue(
    identifier: str, title: str | None = None, description: str | None = None
) -> dict:
    if title is None and description is None:
        return {"identifier": identifier}

    conn = get_connection()
    try:
        row = conn.execute(
            "SELECT title, description FROM issues WHERE id=?",
            (identifier,),
        ).fetchone()

        if not row:
            raise ValueError(f"issue {identifier} not found")

        new_title = row["title"] if title is None else title
        new_description = row["description"] if description is None else description

        conn.execute(
            "UPDATE issues SET title=?, description=? WHERE id=?",
            (new_title, new_description, identifier),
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

        conn.commit()
        return {"identifier": identifier, "title": new_title}
    finally:
        conn.close()


def update_state(identifier: str, state: str, actor: str = "elara") -> dict:
    if state not in VALID_STATES:
        raise HTTPException(status_code=400, detail=f"invalid state '{state}'")

    conn = get_connection()
    try:
        row = conn.execute(
            "SELECT state, started_at, completed_at FROM issues WHERE id=?",
            (identifier,),
        ).fetchone()

        if not row:
            raise ValueError(f"issue {identifier} not found")

        started_at = row["started_at"]
        completed_at = row["completed_at"]

        if state in {"In Progress", "In Review"} and started_at is None:
            started_at = _iso_now()

        if state in {"Done", "Canceled", "Archived", "Duplicate"}:
            if completed_at is None:
                completed_at = _iso_now()

        conn.execute(
            """
            UPDATE issues
            SET state=?, started_at=?, completed_at=?
            WHERE id=?
            """,
            (state, started_at, completed_at, identifier),
        )

        if row["state"] != state:
            _write_history(conn, identifier, "state", row["state"], state, actor)

        conn.commit()
        return {"identifier": identifier, "state": state}
    finally:
        conn.close()


def update_priority(identifier: str, priority: int, actor: str = "elara") -> dict:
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

        conn.execute(
            "UPDATE issues SET priority=? WHERE id=?",
            (priority, identifier),
        )

        if row["priority"] != priority:
            _write_history(
                conn,
                identifier,
                "priority",
                row["priority"],
                priority,
                actor,
            )

        conn.commit()
        return {"identifier": identifier, "priority": priority}
    finally:
        conn.close()


def delete_issue(identifier: str) -> dict:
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


def add_comment(identifier: str, body: str, author: str) -> dict:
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
