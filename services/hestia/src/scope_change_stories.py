"""Create backlog stories from approved scope change requests."""

import logging
from datetime import datetime, timezone

import issue_client
from athena_client import UpstreamError
from clio_client import put_item
from scope_allocation import select_creation_profile
from scope_change_lifecycle import STATUS_APPROVED, normalize_status
from scope_change_request import CHANGE_REQUESTS_APP, get_change_request
from scope_profiles import DEFAULT_ALLOCATIONS, get_allocations

from shared.profiles import DEFAULT_STORY_PROFILE, profile_label

LINK_LABEL_PREFIX = "scope-change:"
STORY_ORIGIN_PREFIX = "Originating scope change request:"
logger = logging.getLogger(__name__)


class ScopeChangeNotApprovedError(ValueError):
    pass


def origin_label(request_id: str) -> str:
    return f"{LINK_LABEL_PREFIX}{request_id.strip()}"


def story_description_with_origin(
    description: str, request_id: str, acceptance_criteria: str = ""
) -> str:
    sections = []
    if description := description.strip():
        sections.append(description)
    if acceptance_criteria := acceptance_criteria.strip():
        sections.append(f"## Acceptance criteria\n{acceptance_criteria}")
    sections.append(f"{STORY_ORIGIN_PREFIX} {request_id}")
    return "\n\n".join(sections)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize_story(item: dict, fallback_index: int) -> dict:
    title = item.get("title")
    if not isinstance(title, str) or not title.strip():
        raise ValueError(f"story {fallback_index} title is required")
    priority = item.get("priority")
    if priority is None:
        priority = 3
    if (
        isinstance(priority, bool)
        or not isinstance(priority, int)
        or priority not in (1, 2, 3, 4)
    ):
        raise ValueError("story priority must be between 1 and 4")
    parent = item.get("parent") or item.get("parent_id")
    return {
        "title": title.strip(),
        "description": str(item.get("description") or "").strip(),
        "acceptance_criteria": str(item.get("acceptance_criteria") or "").strip(),
        "priority": priority,
        "parent": (parent.strip() or None) if isinstance(parent, str) else None,
    }


async def _persist_links(
    request: dict, request_id: str, links: list[dict], *, now: str
) -> dict:
    updated_fields = {k: v for k, v in request.items() if k not in {"app", "id"}}
    updated_fields.update(linked_stories=links, updated_at=now)
    await put_item(CHANGE_REQUESTS_APP, request_id, **updated_fields)
    return {"id": request_id, **updated_fields}


async def create_stories_for_change_request(
    request_id: str, stories: list[dict]
) -> dict:
    request_id = str(request_id or "").strip()
    if not request_id:
        raise ValueError("request_id is required")
    request = await get_change_request(request_id)
    if request is None:
        raise UpstreamError("change request not found")
    status = normalize_status(str(request.get("status") or ""))
    if status != STATUS_APPROVED:
        raise ScopeChangeNotApprovedError(
            f"scope change request must be Approved before creating stories (current: {status or 'Unknown'})"
        )

    if not isinstance(stories, list) or not stories:
        raise ValueError("at least one story is required")
    normalized = []
    for index, item in enumerate(stories, start=1):
        if not isinstance(item, dict):
            raise ValueError(f"story {index} must be an object")
        normalized.append(_normalize_story(item, index))

    label = origin_label(request_id)
    existing = request.get("linked_stories")
    links = (
        [dict(link) for link in existing if isinstance(link, dict)]
        if isinstance(existing, list)
        else []
    )
    try:
        allocations = dict(await get_allocations())
    except Exception as exc:  # noqa: BLE001 — never block story creation
        logger.warning(
            "scope change %s could not read allocations; using defaults: %s",
            request_id,
            exc,
        )
        allocations = dict(DEFAULT_ALLOCATIONS)
    try:
        backlog = await issue_client.get_backlog()
    except Exception as exc:  # noqa: BLE001 — never block story creation
        logger.warning(
            "scope change %s could not read backlog for quota: %s", request_id, exc
        )
        backlog = []
    chosen_profiles: list[str] = []
    created_links = []
    now = _now()
    try:
        for index, story in enumerate(normalized, start=1):
            title, priority, parent = story["title"], story["priority"], story["parent"]
            description = story_description_with_origin(
                story["description"], request_id, story["acceptance_criteria"]
            )
            try:
                profile_choice = select_creation_profile(
                    backlog, allocations, extra_profiles=chosen_profiles
                )
            except Exception as exc:  # noqa: BLE001 — never block story creation
                logger.warning(
                    "scope change %s quota profile selection failed: %s",
                    request_id,
                    exc,
                )
                profile_choice = {
                    "profile": DEFAULT_STORY_PROFILE,
                    "reason": "quota selection failed; fell back to default profile",
                    "source": "fallback",
                }
            profile = profile_choice["profile"]
            chosen_profiles.append(profile)
            story_labels = [label, profile_label(profile)]
            try:
                if parent:
                    issue = await issue_client.create_issue(
                        title,
                        description,
                        priority,
                        parent_id=parent,
                        labels=story_labels,
                    )
                else:
                    issue = await issue_client.create_issue(
                        title, description, priority, labels=story_labels
                    )
            except Exception as exc:
                raise UpstreamError(f"failed to create story {index}: {exc}") from exc

            identifier = issue.get("identifier") if isinstance(issue, dict) else None
            if not isinstance(identifier, str) or not identifier.strip():
                raise UpstreamError(f"story {index} creation returned no identifier")
            created_links.append(
                {
                    "identifier": identifier.strip(),
                    "title": title,
                    "url": issue.get("url"),
                    "priority": priority,
                    "profile": profile,
                    "profile_choice": profile_choice,
                    "created_at": now,
                }
            )
    except UpstreamError as exc:
        if created_links:
            try:
                await _persist_links(
                    request, request_id, links + created_links, now=now
                )
            except Exception as persist_exc:
                logger.warning(
                    "failed to persist partial story links for scope change %s: %s",
                    request_id,
                    persist_exc,
                )
        logger.error("scope change %s story creation failed: %s", request_id, exc)
        raise

    try:
        updated_request = await _persist_links(
            request, request_id, links + created_links, now=now
        )
    except Exception as exc:
        logger.error(
            "failed to persist story links for scope change %s: %s", request_id, exc
        )
        raise UpstreamError(
            "failed to persist linked stories on change request"
        ) from exc

    logger.info(
        "scope change %s created %d linked story(s)", request_id, len(created_links)
    )
    return {"request": updated_request, "created": created_links}
