"""One-off recovery of split children blocked for missing Apollo analysis."""

import argparse
import json
import os
import re
import sqlite3
import sys
from contextlib import closing, nullcontext
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import HTTPRedirectHandler, Request, build_opener

if __name__ == "__main__" and __package__ is None:
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

# isort: split
from shared.issue_activity import activity_sort_key, parse_iso, read_issue_activity

DEFAULT_BASE_URL = "http://mnemosyne.microservices.svc.cluster.local:8000"
MISSING_ANALYSIS_QUESTION = (
    "apollo analysis is unavailable; confirm scope, acceptance criteria, "
    "and affected files before grooming or splitting."
)
CLARIFICATION_HEADER = (
    "grooming clarification needed before this story can be sized or split:"
)
CLARIFICATION_FOOTER = (
    "moved to blocked by the grooming pass. please answer the open questions "
    "and move the story back to todo to resume grooming."
)
# Match Hestia's legacy readiness headings without importing service dependencies.
ACCEPTANCE_CRITERIA_SECTION = re.compile(
    r"^[ \t]*##(?:[ \t]+\d+\.)?[ \t]+acceptance[ \t]+criteria[ \t]*\r?\n"
    r"(.*?)(?=^[ \t]*#{1,2}[ \t]|\Z)",
    re.IGNORECASE | re.MULTILINE | re.DOTALL,
)


def has_acceptance_criteria_section(description):
    return isinstance(description, str) and any(
        match[1].strip() for match in ACCEPTANCE_CRITERIA_SECTION.finditer(description)
    )


def is_base_candidate(issue, *, since=None):
    if (
        (issue.get("state") or "").strip().casefold() != "blocked"
        or not (issue.get("parent") or "").strip()
        or not has_acceptance_criteria_section(issue.get("description"))
    ):
        return False
    if since is not None:
        cutoff = parse_iso(since)
        try:
            created = parse_iso(issue.get("created_at") or "")
        except ValueError:
            return False
        if created < cutoff:
            return False

    return True


def normalized_state(value):
    return value.strip().casefold() if isinstance(value, str) else None


def has_current_missing_analysis_question(identifier, activity):
    clarification = None
    for comment in activity["comments"]:
        lines = [
            " ".join(line.casefold().split())
            for line in comment["body"].splitlines()
            if line.strip()
        ]
        if CLARIFICATION_HEADER not in lines:
            continue
        try:
            timestamp = parse_iso(comment.get("created_at"))
        except ValueError as exc:
            raise RuntimeError(
                f"{identifier}: invalid clarification timestamp"
            ) from exc
        if lines[-1] == CLARIFICATION_FOOTER:
            lines.pop()
        clarification = (timestamp, lines)

    transition = None
    for entry in activity["history"]:
        if entry["field"] != "state":
            continue
        try:
            timestamp = parse_iso(entry.get("at"))
        except ValueError as exc:
            raise RuntimeError(
                f"{identifier}: invalid state history timestamp"
            ) from exc
        transition = (timestamp, normalized_state(entry.get("new_value")))

    if clarification is None or transition is None:
        return False
    clarified_at, lines = clarification
    changed_at, state = transition
    return (
        normalized_state(activity["state"]) == "blocked"
        and state == "blocked"
        and clarified_at >= changed_at
        and lines
        == [CLARIFICATION_HEADER, "open questions:", f"- {MISSING_ANALYSIS_QUESTION}"]
    )


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Do not forward the API key to a redirected destination.
        return None


open_url = build_opener(NoRedirect()).open


def request_json(base_url, headers, path, *, payload=None):
    data = json.dumps(payload).encode() if payload is not None else None
    request = Request(base_url.rstrip("/") + path, data=data, headers=headers)
    method = request.get_method()
    try:
        with open_url(request, timeout=30) as response:
            if not 200 <= response.status < 300:
                raise RuntimeError(f"{method} failed: HTTP {response.status}")
            body = response.read()
    except HTTPError as exc:
        exc.close()
        raise RuntimeError(f"{method} failed: HTTP {exc.code}") from exc
    except (URLError, OSError, HTTPException) as exc:
        raise RuntimeError(f"{method} failed: connection or protocol error") from exc

    if not body.strip():
        return {}
    try:
        result = json.loads(body)
    except ValueError as exc:
        raise RuntimeError(f"{method} returned invalid JSON") from exc
    if not isinstance(result, dict):
        raise RuntimeError(f"{method} did not return a JSON object")
    return result


def fetch_blocked_snapshot(base_url, headers):
    offset = 0
    snapshot = {}
    while True:
        page = request_json(
            base_url, headers, f"/api/v1/issues?state=Blocked&limit=250&offset={offset}"
        )
        items = page.get("items")
        if not isinstance(items, list) or not all(
            isinstance(item, dict) for item in items
        ):
            raise RuntimeError("GET issues did not return an issue list")
        for item in items:
            identifier = item.get("identifier")
            if not isinstance(identifier, str) or not identifier.strip():
                raise RuntimeError("GET issues returned an issue without an identifier")
            if identifier in snapshot:
                raise RuntimeError(
                    f"Duplicate identifier in Blocked issue list: {identifier}"
                )
            snapshot[identifier] = item
        cursor = page.get("next_cursor")
        if cursor is None:
            return snapshot
        if not re.fullmatch(r"[0-9]+", str(cursor)) or int(cursor) <= offset:
            raise RuntimeError("GET issues returned an invalid pagination cursor")
        offset = int(cursor)


def list_blocked_issues(base_url, headers):
    for _ in range(3):
        first = fetch_blocked_snapshot(base_url, headers)
        second = fetch_blocked_snapshot(base_url, headers)
        if list(first) == list(second):
            return list(second.values())
    raise RuntimeError("Blocked issue list changed during scan")


def get_activity(base_url, headers, identifier, db):
    if db is not None:
        with db:
            db.execute("BEGIN")
            row = db.execute(
                "SELECT state FROM issues WHERE id=?", (identifier,)
            ).fetchone()
            if row is None:
                raise RuntimeError(f"{identifier}: issue not found in SQLite")
            activity = read_issue_activity(db, identifier, row["state"])
    else:
        path = f"/api/v1/issues/{quote(identifier, safe='')}/activity"
        activity = request_json(base_url, headers, path)

    revision = activity.get("revision")
    if (
        not isinstance(revision, str)
        or not revision.strip()
        or not isinstance(activity.get("state"), str)
    ):
        raise RuntimeError(f"{identifier}: activity is missing a state or revision")
    for collection, required, timestamp in (
        ("comments", "body", "created_at"),
        ("history", "field", "at"),
    ):
        rows = activity.get(collection)
        if not isinstance(rows, list) or not all(
            isinstance(row, dict)
            and isinstance(row.get("id"), str)
            and isinstance(row.get(required), str)
            for row in rows
        ):
            raise RuntimeError(f"{identifier}: invalid activity {collection}")
        activity[collection] = sorted(
            rows, key=lambda row: activity_sort_key(row, timestamp)
        )
    return activity


def move_to_todo(base_url, headers, identifier, revision):
    path = f"/api/v1/issues/{quote(identifier, safe='')}"
    result = request_json(
        base_url,
        headers,
        path + "/state",
        payload={
            "state": "Todo",
            "expected_state": "Blocked",
            "expected_revision": revision,
        },
    )
    state = result.get("state")
    if state is None:
        state = request_json(base_url, headers, path).get("state")
    if state != "Todo":
        raise RuntimeError("Mnemosyne did not confirm the Todo state")


def find_candidates(base_url, headers, *, since, db):
    candidates = []
    for issue in list_blocked_issues(base_url, headers):
        if not is_base_candidate(issue, since=since):
            continue
        identifier = issue["identifier"]
        activity = get_activity(base_url, headers, identifier, db)
        if has_current_missing_analysis_question(identifier, activity):
            candidates.append((identifier, activity["revision"]))
    return candidates


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--dry-run", action="store_true", help="List candidates (default)"
    )
    mode.add_argument("--apply", action="store_true", help="Move candidates to Todo")
    parser.add_argument(
        "--since", help="Only include issues created on or after this ISO date/time"
    )
    parser.add_argument(
        "--db", type=Path, help="Local Mnemosyne SQLite DB for activity verification"
    )
    parser.add_argument(
        "--base-url", default=os.environ.get("MNEMOSYNE_SVC_URL") or DEFAULT_BASE_URL
    )
    parser.add_argument("--api-key", default=os.environ.get("MNEMOSYNE_API_KEY"))
    parser.add_argument(
        "--host-header", default=os.environ.get("MNEMOSYNE_HOST_HEADER")
    )
    args = parser.parse_args(argv)
    if not args.api_key:
        parser.error("--api-key or MNEMOSYNE_API_KEY is required")
    if args.since is not None:
        try:
            parse_iso(args.since)
        except ValueError:
            parser.error("--since must be an ISO date or datetime")

    headers = {
        "X-API-Key": args.api_key,
        "Content-Type": "application/json",
        "X-Actor": "elara",
    }
    if args.host_header:
        headers["Host"] = args.host_header
    try:
        with (
            closing(sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True))
            if args.db is not None
            else nullcontext()
        ) as db:
            if db is not None:
                db.row_factory = sqlite3.Row
            candidates = find_candidates(
                args.base_url, headers, since=args.since, db=db
            )
    except (RuntimeError, sqlite3.Error) as exc:
        print(f"Could not select candidates: {exc}", file=sys.stderr)
        return 1

    print(f"{len(candidates)} candidate(s){'' if args.apply else ' (dry run)'}")
    if not args.apply:
        for identifier, _ in candidates:
            print(identifier)
        return 0

    failures = 0
    for identifier, revision in candidates:
        try:
            move_to_todo(args.base_url, headers, identifier, revision)
        except RuntimeError as exc:
            print(f"{identifier}: {exc}", file=sys.stderr)
            failures += 1
    print(f"Applied: {len(candidates) - failures}; failures: {failures}")
    return int(bool(failures))


if __name__ == "__main__":
    sys.exit(main())
