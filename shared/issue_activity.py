import hashlib
import json
from datetime import datetime, timezone


def parse_iso(value: str | None) -> datetime:
    if not isinstance(value, str):
        raise ValueError("Expected an ISO date or datetime")
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    timestamp = datetime.fromisoformat(value)
    if timestamp.tzinfo is None:
        return timestamp.replace(tzinfo=timezone.utc)
    try:
        return timestamp.astimezone(timezone.utc)
    except OverflowError as exc:
        raise ValueError("Timestamp is outside the UTC datetime range") from exc


def activity_sort_key(row: dict, field: str) -> tuple[bool, datetime | None, str]:
    try:
        timestamp = parse_iso(row.get(field))
    except ValueError:
        timestamp = None
    return timestamp is None, timestamp, row["id"]


def read_issue_activity(conn, identifier: str, state: str) -> dict:
    """Read evidence on the caller's transaction, in canonical revision order."""
    comments = [
        dict(row)
        for row in conn.execute(
            "SELECT id, issue_id, author, body, created_at "
            "FROM issue_comments WHERE issue_id=? ORDER BY id",
            (identifier,),
        )
    ]
    history = [
        dict(row)
        for row in conn.execute(
            "SELECT id, issue_id, field, old_value, new_value, actor, at "
            "FROM issue_history WHERE issue_id=? ORDER BY id",
            (identifier,),
        )
    ]
    activity = {"state": state, "comments": comments, "history": history}
    encoded = json.dumps(activity, sort_keys=True, separators=(",", ":")).encode()
    return {**activity, "revision": hashlib.sha256(encoded).hexdigest()}
