"""Mnemosyne REST client for issue management."""

import asyncio
import logging

import httpx
from athena_client import UpstreamError
from config import settings

from shared.correlation import correlation_headers

logger = logging.getLogger(__name__)


class IssueNotFoundError(UpstreamError):
    pass


def _headers() -> dict[str, str]:
    return correlation_headers(
        {
            "X-API-Key": settings.mnemosyne_api_key,
            "Content-Type": "application/json",
        }
    )


def _url(path: str) -> str:
    return f"{settings.mnemosyne_svc_url.rstrip('/')}{path}"


def _require_api_key() -> None:
    if not settings.mnemosyne_api_key:
        raise UpstreamError("MNEMOSYNE_API_KEY not set")


# The old 24 sequential 250-item pages took ~46s. Server-side pagination
# fills one request for today's backlog; the cursor still handles overflow.
BACKLOG_PAGE_SIZE = 10000
# Mnemosyne answers in ~50ms but its SQLite (NFS-backed) stalls for seconds under a
# write burst, so a 15s page timeout turned one slow page into a 502 for the whole
# grooming pass. Retry transport failures instead of failing the pass.
BACKLOG_TIMEOUT = 30.0
PAGE_ATTEMPTS = 3
PAGE_RETRY_DELAYS = (1.0, 3.0)


async def _fetch_page(
    client: httpx.AsyncClient,
    cursor: str | None = None,
    state: str | None = None,
    label: str | None = None,
    compact: bool = False,
) -> dict:
    """Fetch one page of the Mnemosyne backlog, retrying transport hiccups."""
    params: dict[str, int | str] = {"limit": BACKLOG_PAGE_SIZE}
    if cursor is not None:
        params["cursor"] = cursor
    if state is not None:
        params["state"] = state
    if label is not None:
        params["label"] = label
    if compact:
        params["compact"] = "true"
    last_exc: Exception | None = None
    for attempt in range(PAGE_ATTEMPTS):
        try:
            resp = await client.get(
                _url("/api/v1/issues"),
                params=params,
                headers=_headers(),
            )
            if not 200 <= resp.status_code < 300:
                raise UpstreamError(f"mnemosyne returned {resp.status_code}")
            return resp.json()
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            last_exc = exc
            if attempt < PAGE_ATTEMPTS - 1:
                await asyncio.sleep(PAGE_RETRY_DELAYS[attempt])
    raise UpstreamError(
        f"mnemosyne page at cursor {cursor!r} failed after {PAGE_ATTEMPTS} attempts "
        f"({type(last_exc).__name__})"
    )


async def get_backlog(
    *,
    strict: bool = False,
    state: str | None = None,
    label: str | None = None,
    compact: bool = False,
) -> list[dict]:
    if not settings.mnemosyne_api_key:
        if strict:
            _require_api_key()
        logger.warning("MNEMOSYNE_API_KEY not set; returning empty backlog")
        return []

    # GROOM_SCOPE_LABEL narrows the board read to one label so a maintenance
    # sweep (e.g. one epic) finishes inside the CronJob's budget instead of
    # walking all ~4.3k stories. Empty = whole board.
    scope_label = label if label is not None else (settings.groom_scope_label or None)

    async with httpx.AsyncClient(timeout=BACKLOG_TIMEOUT) as client:
        page = await _fetch_page(
            client, state=state, label=scope_label, compact=compact
        )
        items: list[dict] = list(page.get("items", []))
        while (cursor := page.get("next_cursor")) is not None:
            page = await _fetch_page(
                client, cursor, state, scope_label, compact=compact
            )
            items.extend(page.get("items", []))
        return items


async def get_issues() -> list[dict]:
    """Read all Mnemosyne issues (alias of the paginated backlog read)."""
    return await get_backlog()


async def _get_issue_identifiers() -> list[str]:
    return [
        issue["identifier"]
        for issue in await get_backlog()
        if isinstance(issue, dict) and issue.get("identifier")
    ]


async def get_issue_history(identifiers: list[str] | None = None) -> list[dict]:
    """Read issue_history entries for the selected issues, or all issues."""
    if identifiers is None:
        identifiers = await _get_issue_identifiers()
    history: list[dict] = []
    async with httpx.AsyncClient(timeout=15.0) as client:
        for identifier in identifiers:
            resp = await client.get(
                _url(f"/api/v1/issues/{identifier}/activity"),
                headers=_headers(),
            )
            if not 200 <= resp.status_code < 300:
                raise UpstreamError(f"mnemosyne returned {resp.status_code}")
            data = resp.json()
            entries = data.get("history") if isinstance(data, dict) else None
            if isinstance(entries, list):
                history.extend(entries)
    return history


async def get_issue_comments(identifiers: list[str] | None = None) -> list[dict]:
    """Read comments for the selected issues, or all issues."""
    if identifiers is None:
        identifiers = await _get_issue_identifiers()
    comments: list[dict] = []
    async with httpx.AsyncClient(timeout=15.0) as client:
        for identifier in identifiers:
            resp = await client.get(
                _url(f"/api/v1/issues/{identifier}/comments"),
                headers=_headers(),
            )
            if not 200 <= resp.status_code < 300:
                raise UpstreamError(f"mnemosyne returned {resp.status_code}")
            data = resp.json()
            items = data.get("items") if isinstance(data, dict) else None
            if isinstance(items, list):
                comments.extend(items)
    return comments


async def get_issue_timestamps() -> list[dict]:
    """Read per-issue lifecycle timestamps from the Mnemosyne backlog."""
    issues = await get_backlog()
    timestamps: list[dict] = []
    for issue in issues:
        if not isinstance(issue, dict) or not issue.get("identifier"):
            continue
        entry = {
            "identifier": issue["identifier"],
            "grooming_started_at": issue.get("grooming_started_at"),
            "grooming_completed_at": issue.get("grooming_completed_at"),
            "started_at": issue.get("started_at"),
            "completed_at": issue.get("completed_at"),
        }
        timestamps.append(entry)
    return timestamps


async def get_qa_verdict(issues: list[dict] | None = None) -> list[str]:
    """Read non-empty qa_verdict values across Mnemosyne issues."""
    if issues is None:
        issues = await get_backlog()
    return [
        issue["qa_verdict"]
        for issue in issues
        if isinstance(issue, dict)
        and isinstance(issue.get("qa_verdict"), str)
        and issue.get("qa_verdict")
    ]


async def get_qa_reviewer(issues: list[dict] | None = None) -> list[str]:
    """Read non-empty qa_reviewer values across Mnemosyne issues."""
    if issues is None:
        issues = await get_backlog()
    return [
        issue["qa_reviewer"]
        for issue in issues
        if isinstance(issue, dict)
        and isinstance(issue.get("qa_reviewer"), str)
        and issue.get("qa_reviewer")
    ]


async def get_qa_evidence(issues: list[dict] | None = None) -> list[str]:
    """Read qa_evidence entries across Mnemosyne issues."""
    if issues is None:
        issues = await get_backlog()
    evidence: list[str] = []
    for issue in issues:
        if not isinstance(issue, dict):
            continue
        value = issue.get("qa_evidence")
        if isinstance(value, (list, tuple)):
            evidence.extend(item for item in value if isinstance(item, str) and item)
        elif isinstance(value, str) and value:
            evidence.append(value)
    return evidence


get_comments = get_issue_comments
get_timestamps = get_issue_timestamps


async def get_labels() -> list[str]:
    """Read the distinct labels across all Mnemosyne issues."""
    issues = await get_backlog()
    labels: set[str] = set()
    for issue in issues:
        if not isinstance(issue, dict):
            continue
        issue_labels = issue.get("labels")
        if not isinstance(issue_labels, list):
            continue
        for label in issue_labels:
            if isinstance(label, str) and label.strip():
                labels.add(label.strip())
    return sorted(labels)


async def get_priority() -> int | None:
    """Read the highest priority (lowest number) across Mnemosyne issues."""
    issues = await get_backlog()
    priorities = [
        issue.get("priority")
        for issue in issues
        if isinstance(issue, dict) and isinstance(issue.get("priority"), int)
    ]
    if not priorities:
        return None
    return min(priorities)


async def create_issue(
    title: str,
    description: str = "",
    priority: int | None = None,
    parent_id: str | None = None,
    labels: list[str] | None = None,
) -> dict:
    _require_api_key()

    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            _url("/api/v1/issues"),
            json={
                "title": title,
                "description": description,
                "priority": priority,
                "parent_id": parent_id,
                "labels": list(labels or []),
            },
            headers=_headers(),
        )

    if not 200 <= resp.status_code < 300:
        raise UpstreamError(f"mnemosyne returned {resp.status_code}")

    data = resp.json()
    return {"identifier": data["identifier"], "url": data.get("url")}


async def update_state(identifier: str, state_name: str) -> dict:
    _require_api_key()

    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            _url(f"/api/v1/issues/{identifier}/state"),
            json={"state": state_name},
            headers=_headers(),
        )

    if not 200 <= resp.status_code < 300:
        raise UpstreamError(f"mnemosyne returned {resp.status_code}")

    data = resp.json()
    return {"identifier": data["identifier"], "state": data["state"]}


async def record_qa_review(
    identifier: str,
    verdict: str,
    findings: str = "",
    evidence: list[str] | str | None = None,
    reviewer: str = "quality-analyst",
    *,
    submission_token: str | None = None,
) -> dict:
    _require_api_key()
    if not settings.mnemosyne_qa_api_key or (
        settings.mnemosyne_qa_api_key == settings.mnemosyne_api_key
    ):
        raise UpstreamError("a distinct MNEMOSYNE_QA_API_KEY is required")
    if not submission_token:
        raise UpstreamError("QA submission token is required")

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                _url(f"/api/v1/issues/{identifier}/qa-review"),
                json={
                    "verdict": verdict,
                    "findings": findings,
                    "evidence": evidence or [],
                    "reviewer": reviewer,
                    "submission_token": submission_token,
                },
                headers={**_headers(), "X-QA-API-Key": settings.mnemosyne_qa_api_key},
            )
    except httpx.RequestError as exc:
        raise UpstreamError(f"mnemosyne QA review request failed: {exc}") from exc

    if not 200 <= resp.status_code < 300:
        detail = resp.text.strip()
        message = f"mnemosyne returned {resp.status_code}"
        raise UpstreamError(f"{message}: {detail}" if detail else message)

    return resp.json()


async def add_comment(identifier: str, body: str) -> dict:
    _require_api_key()

    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            _url(f"/api/v1/issues/{identifier}/comments"),
            json={"body": body},
            headers=_headers(),
        )

    if not 200 <= resp.status_code < 300:
        logger.error(
            "mnemosyne add_comment for %s returned %s", identifier, resp.status_code
        )
        raise UpstreamError(f"mnemosyne returned {resp.status_code}")

    return resp.json()


async def add_label(identifier: str, label: str) -> dict:
    """Add a label and return the updated issue."""
    _require_api_key()

    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            _url(f"/api/v1/issues/{identifier}/labels"),
            json={"label": label},
            headers=_headers(),
        )

    if not 200 <= resp.status_code < 300:
        raise UpstreamError(f"mnemosyne returned {resp.status_code}")

    return resp.json()


async def delete_issue(identifier: str) -> dict:
    _require_api_key()

    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.delete(
            _url(f"/api/v1/issues/{identifier}"),
            headers=_headers(),
        )

    if not 200 <= resp.status_code < 300:
        raise UpstreamError(f"mnemosyne returned {resp.status_code}")

    data = resp.json()
    return {"identifier": data["identifier"], "deleted": data["deleted"]}


async def get_issue(identifier: str) -> dict:
    _require_api_key()

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.get(
                _url(f"/api/v1/issues/{identifier}"),
                headers=_headers(),
            )
    except httpx.HTTPError as exc:
        raise UpstreamError(f"Mnemosyne issue lookup failed: {exc}") from exc

    if resp.status_code == 404:
        raise IssueNotFoundError(f"issue {identifier} not found")
    if not 200 <= resp.status_code < 300:
        raise UpstreamError(f"mnemosyne returned {resp.status_code}")

    data = resp.json()
    return {
        "identifier": data["identifier"],
        "title": data["title"],
        "description": data["description"],
        "created_at": data.get("created_at"),
        "created_by": data.get("created_by"),
        "state": data["state"],
        "assignee_id": None,
        "assignee": data.get("assignee"),
        "parent": data.get("parent"),
        "started_at": data.get("started_at"),
        "completed_at": data.get("completed_at"),
        "picked_at": data.get("picked_at"),
        "finished_at": data.get("finished_at"),
        "acceptance_criteria": data.get("acceptance_criteria") or "",
        **{key: value for key, value in data.items() if key.startswith("qa_")},
    }


async def update_issue(
    identifier: str,
    title: str | None = None,
    description: str | None = None,
    *,
    parent_id: str | None = None,
    invalidate_qa: bool = False,
    qa_specs_revision: str | None = None,
    expected_qa_specs_revision: str | None = None,
) -> dict:
    _require_api_key()

    if (
        title is None
        and description is None
        and parent_id is None
        and not invalidate_qa
        and qa_specs_revision is None
    ):
        return {"identifier": identifier}

    payload = {}
    if title is not None:
        payload["title"] = title
    if description is not None:
        payload["description"] = description
    if parent_id is not None:
        payload["parent_id"] = parent_id
    if invalidate_qa:
        payload["invalidate_qa"] = True
    if qa_specs_revision is not None:
        payload["qa_specs_revision"] = qa_specs_revision
        payload["expected_qa_specs_revision"] = expected_qa_specs_revision

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.patch(
                _url(f"/api/v1/issues/{identifier}"),
                json=payload,
                headers=_headers(),
            )
    except httpx.HTTPError as exc:
        raise UpstreamError(f"Mnemosyne issue update failed: {exc}") from exc

    if resp.status_code == 404:
        raise IssueNotFoundError(f"issue {identifier} not found")
    if not 200 <= resp.status_code < 300:
        raise UpstreamError(f"mnemosyne returned {resp.status_code}")

    data = resp.json()
    if (
        qa_specs_revision is not None
        and data.get("qa_specs_revision") != qa_specs_revision
    ):
        raise UpstreamError("Mnemosyne did not confirm the specs publication revision")
    if invalidate_qa and (
        data.get("state") == "In Review"
        or data.get("qa_submission_token") is not None
        or data.get("qa_verdict") is not None
    ):
        raise UpstreamError("Mnemosyne did not invalidate the QA submission")
    return {"identifier": data["identifier"], "title": data["title"]}


async def update_priority(identifier: str, priority: int) -> dict:
    _require_api_key()

    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            _url(f"/api/v1/issues/{identifier}/priority"),
            json={"priority": priority},
            headers=_headers(),
        )

    if not 200 <= resp.status_code < 300:
        raise UpstreamError(f"mnemosyne returned {resp.status_code}")

    data = resp.json()
    return {"identifier": data["identifier"], "priority": data["priority"]}


async def find_user_by_email(email: str) -> dict:
    _require_api_key()

    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.get(
            _url("/api/v1/users/by-email"),
            params={"email": email},
            headers=_headers(),
        )

    if resp.status_code == 404:
        return {}
    if not 200 <= resp.status_code < 300:
        raise UpstreamError(f"mnemosyne returned {resp.status_code}")

    data = resp.json()
    return {"id": data["id"], "name": data["name"], "email": data["email"]}


async def update_assignee(identifier: str, user_id: str) -> dict:
    """Mnemosyne's user id equals the user's email."""
    _require_api_key()

    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            _url(f"/api/v1/issues/{identifier}/assignee"),
            json={"email": user_id},
            headers=_headers(),
        )

    if not 200 <= resp.status_code < 300:
        raise UpstreamError(f"mnemosyne returned {resp.status_code}")

    data = resp.json()
    return {"identifier": data["identifier"], "assignee": data["assignee"]}


async def import_issues(issues: list[dict]) -> dict:
    _require_api_key()

    async with httpx.AsyncClient(timeout=60.0) as client:
        resp = await client.post(
            _url("/api/v1/issues/import"),
            json={"issues": issues},
            headers=_headers(),
        )

    if not 200 <= resp.status_code < 300:
        raise UpstreamError(f"mnemosyne returned {resp.status_code}")

    return resp.json()
