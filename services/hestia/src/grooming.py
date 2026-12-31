"""Apollo smallness grooming and splitting (COM-997 / C3, COM-1140).

A story is small iff Apollo code_analysis.get_analysis(identifier) reports
effort == "S" AND affected_files <= 3. The existing homelab CronJob calls
POST /internal/grooming/pass every 25 minutes, including the split pass.
Parents stay as main stories, grouped via po.group_backlog and
po.main_story_workstream rather than archived or labeled split-epic.
"""

import json
import logging
import re
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from time import time
from typing import Any
from uuid import uuid4

import scope_profiles
from agent_lessons import inject_lessons
from athena_client import UpstreamError
from clio_client import ClioConflictError, query_items, update_item_fields
from code_analysis import analyze_story, get_analysis, list_analyses
from grooming_models import (
    GroomingPassResponse,
    GroomingStoryResult,
    ProposedSplitItem,
    SplitPassResponse,
)
from grooming_status_store import persist_grooming_status
from issue_client import add_comment, create_issue, get_backlog, update_state
from models import ClarificationQuestion, QuestionOption
from pythia_client import generate_text
from readiness import readiness_checklist, story_acceptance_criteria
from scope_allocation import select_creation_profile
from scope_profiles import DEFAULT_ALLOCATIONS, get_allocations
from story_states import (
    ARCHIVED_STATE,
    BACKLOG_STATE,
    BLOCKED_STATE,
    GROOMING_STATE,
    PENDING_STATE,
    READY_STATE,
    STORY_STATES,
    TODO_STATE,
    normalize_state,
)
from story_structure import validate_story_structure

from shared.profiles import profile_label, profile_labels

logger = logging.getLogger(__name__)

GROOMING_AGENT_ID = "story-groomer"
SMALL_EFFORT = "S"
MAX_SMALL_AFFECTED_FILES = 3
MAX_SPLITS_PER_PASS = 10
_SPLIT_PREVIEW: ContextVar[bool] = ContextVar("split_preview", default=False)
_SPLIT_QUOTA_BACKLOG: ContextVar[list[dict] | None] = ContextVar(
    "split_quota_backlog", default=None
)


@contextmanager
def split_preview_mode():
    token = _SPLIT_PREVIEW.set(True)
    try:
        yield
    finally:
        _SPLIT_PREVIEW.reset(token)


def affected_file_count(analysis: dict | None) -> int:
    files = analysis.get("affected_files") if isinstance(analysis, dict) else None
    return len(files) if isinstance(files, list) else 0


def is_small(analysis: dict | None) -> bool:
    if not isinstance(analysis, dict) or analysis.get("code_inspected") is False:
        return False
    if str(analysis.get("effort") or "").strip().upper() != SMALL_EFFORT:
        return False
    files = analysis.get("affected_files")
    if files is not None and not isinstance(files, list):
        return False
    return affected_file_count(analysis) <= MAX_SMALL_AFFECTED_FILES


def clarification_questions(story: dict, analysis: dict | None) -> list[dict[str, Any]]:
    questions: dict[str, dict[str, Any]] = {}

    def add_question(text: str, options: list | None = None) -> None:
        question = build_clarification_question(text, options)
        questions.setdefault(question["text"], question)

    flagged = False
    for source in (story, analysis):
        if not isinstance(source, dict):
            continue
        flagged = flagged or any(
            source.get(key)
            for key in ("needs_clarification", "clarification_needed", "ambiguous")
        )
        for key in ("clarification_questions", "open_questions"):
            explicit = source.get(key)
            if isinstance(explicit, str):
                explicit = [explicit]
            if isinstance(explicit, list):
                for item in explicit:
                    if isinstance(item, str):
                        text, options = item, None
                    elif isinstance(item, dict):
                        text, options = item.get("text"), item.get("options")
                    else:
                        text = getattr(item, "text", None)
                        options = getattr(item, "options", None)
                    if isinstance(text, str) and text.strip():
                        add_question(
                            text,
                            (
                                list(options)
                                if isinstance(options, (list, tuple))
                                else None
                            ),
                        )

    if flagged and not questions:
        add_question(
            "Scope or acceptance criteria are ambiguous; confirm scope and acceptance criteria before grooming or splitting."
        )
    if not isinstance(analysis, dict):
        return list(questions.values())
    if analysis.get("code_inspected") is False:
        add_question(
            "Apollo has not inspected the code; confirm affected files and scope before grooming or splitting."
        )
    else:
        effort = str(analysis.get("effort") or "").strip().upper()
        if effort not in {"S", "M", "L"}:
            add_question(
                "Apollo analysis does not report a valid effort size (S/M/L); confirm scope before grooming or splitting."
            )
        files = analysis.get("affected_files")
        if files is not None and not isinstance(files, list):
            add_question(
                "Apollo analysis does not report an affected_files list; confirm scope before grooming or splitting."
            )
        elif (
            analysis.get("code_inspected") is True
            and isinstance(files, list)
            and not files
        ):
            add_question(
                "Apollo inspected the code but found no affected files for this story; "
                "its target files or components may not exist. Confirm the target or cancel the story."
            )
        elif (
            analysis.get("code_inspected") is True
            and isinstance(files, list)
            and all("*" in str(path) for path in files)
        ):
            add_question(
                "Apollo reported only glob/pattern paths with no concrete files; "
                "confirm the exact affected files before grooming or splitting."
            )
    return list(questions.values())


def build_clarification_question(
    text: str,
    options: list[dict[str, Any] | tuple[str, bool] | str] | None = None,
) -> dict[str, Any]:
    """Build a structured clarification question capped at four options.

    Options are normalised to ``{label, recommended}``, the recommended option
    (when present) is placed first deterministically, and ``allow_other`` is
    always ``True``.
    """
    normalised: list[dict[str, Any]] = []
    for option in options or []:
        if isinstance(option, dict):
            label = option.get("label")
            recommended = bool(option.get("recommended"))
        elif isinstance(option, (tuple, list)) and len(option) == 2:
            label, recommended = option[0], bool(option[1])
        elif isinstance(option, str):
            label, recommended = option, False
        else:
            label = getattr(option, "label", None)
            recommended = bool(getattr(option, "recommended", False))
        if isinstance(label, str) and label.strip():
            normalised.append({"label": label.strip(), "recommended": recommended})
    ordered = [opt for opt in normalised if opt["recommended"]] + [
        opt for opt in normalised if not opt["recommended"]
    ]
    return {"text": text.strip(), "options": ordered[:4], "allow_other": True}


def build_structured_clarification_question(
    text: str,
    options: list[dict[str, Any] | tuple[str, bool] | str] | None = None,
    recommended: str | None = None,
) -> ClarificationQuestion:
    """Build a clarification model, prioritizing an explicit label in the capped options."""
    result = build_clarification_question(text, options)
    ordered = result["options"]
    if recommended is not None:
        for index, option in enumerate(ordered):
            if option["label"] == recommended:
                option["recommended"] = True
                ordered.insert(0, ordered.pop(index))
                break

    recommended_label = next(
        (option["label"] for option in ordered if option["recommended"]), None
    )
    return ClarificationQuestion(
        question=result["text"],
        options=[QuestionOption(**option) for option in ordered],
        allow_other=True,
        recommended=recommended_label,
    )


build_clarification_question_model = build_structured_clarification_question


def _clarification_question_parts(
    question,
) -> tuple[str, list[tuple[str, bool]]] | None:
    """Return (text, options) for a structured question; None for plain strings."""
    if isinstance(question, str):
        return None
    if isinstance(question, dict):
        text = question.get("text")
        raw_options = question.get("options")
    else:
        text = getattr(question, "text", None)
        raw_options = getattr(question, "options", None)
    if not isinstance(text, str) or not text.strip():
        return None
    options: list[tuple[str, bool]] = []
    if isinstance(raw_options, (list, tuple)):
        for option in raw_options:
            if isinstance(option, dict):
                label = option.get("label")
                recommended = bool(option.get("recommended"))
            else:
                label = getattr(option, "label", None)
                recommended = bool(getattr(option, "recommended", False))
            if isinstance(label, str) and label.strip():
                options.append((label.strip(), recommended))
    return text.strip(), options


def format_clarification_comment(questions: list) -> str:
    """Render the Blocked clarification comment as numbered questions/options.
    Structured questions (dicts or model objects with ``text`` and ``options``
    carrying ``label``/``recommended``) become a numbered list (1., 2., ...)
    with numbered options and a ``(Recommended)`` marker on the recommended
    option. Plain string questions keep the legacy bullet rendering so existing
    Blocked comments and the recovery script still match.
    """
    lines: list[str] = []
    structured_number = 0
    for question in questions or []:
        parts = _clarification_question_parts(question)
        if parts is None:
            if isinstance(question, str) and question.strip():
                lines.append(f"- {question.strip()}")
            continue
        text, options = parts
        structured_number += 1
        lines.append(f"{structured_number}. {text}")
        for option_number, (label, recommended) in enumerate(options, start=1):
            marker = " (Recommended)" if recommended else ""
            lines.append(f"   {option_number}. {label}{marker}")

    bullets = "\n".join(lines)
    return (
        "Grooming clarification needed before this story can be sized or split:\n\n"
        f"Open questions:\n{bullets}\n\n"
        f"Moved to {BLOCKED_STATE} by the grooming pass. Please answer the open questions "
        f"and move the story back to {TODO_STATE} to resume grooming."
    )


def structure_violations(story: dict, children=None, specs=None) -> list[dict]:
    result = validate_story_structure(
        story,
        sub_stories=children,
        acceptance_criteria=story_acceptance_criteria(story, specs),
    )
    return [violation.model_dump() for violation in result.violations]


def classify_story(
    story: dict, analysis: dict | None, *, children=None, specs=None
) -> dict:
    state = normalize_state(story.get("state"))
    violations = structure_violations(story, children, specs)
    result = {
        "identifier": str(story.get("identifier") or ""),
        "title": str(story.get("title") or ""),
        "previous_state": state,
        "new_state": state,
        "small": False,
        "questions": [],
        "structure_violations": violations,
        "structure_compliant": not any(v["blocking"] for v in violations),
    }
    if state not in (TODO_STATE, GROOMING_STATE):
        return {
            **result,
            "decision": "skipped",
            "reason": f"state '{state or 'unknown'}' is outside grooming scope",
        }

    questions = clarification_questions(story, analysis)
    small = is_small(analysis)
    new_state = state
    if questions:
        decision, new_state = "blocked", BLOCKED_STATE
        reason = "needs clarification: " + "; ".join(q["text"] for q in questions)
    elif not isinstance(analysis, dict):
        # Split-pass children stay in the todo state until Apollo analyzes them.
        decision = "unchanged"
        reason = "analysis unavailable: leaving story unchanged"
    elif small:
        if state == TODO_STATE:
            decision = "unchanged"
            reason = "small: effort S and <=3 affected files"
        else:
            decision, new_state = "groomed", TODO_STATE
            reason = f"groomed: small story returned to {TODO_STATE}"
    else:
        # Clarification checks have already verified the sizing fields.
        effort = str(analysis.get("effort") or "").strip().upper()
        sizing = f"effort={effort} affected_files={affected_file_count(analysis)}"
        if state == TODO_STATE:
            decision, new_state = "flagged", GROOMING_STATE
            reason = f"not small: {sizing}"
        else:
            decision = "unchanged"
            reason = f"not small yet: {sizing}"

    return {
        **result,
        "new_state": new_state,
        "decision": decision,
        "reason": reason,
        "small": small,
        "questions": questions,
    }


def _fail_detail(exc: BaseException) -> str:
    """Describe an exception without ever rendering an empty message.

    httpx timeouts have an empty str(), so ``%s`` logged nothing. Keep non-empty
    messages verbatim for compatibility, otherwise name the type and failing URL.
    """
    detail = str(exc).strip()
    if detail:
        return detail
    detail = type(exc).__name__
    request = getattr(exc, "request", None)
    url = getattr(request, "url", None)
    if url is not None:
        detail = f"{detail} calling {url}"
    return detail


async def _load_pass_inputs() -> tuple[list[dict], dict[str, dict], list[dict]]:
    """Read the three upstream inputs the pass needs, naming the one that failed.

    An unguarded httpx.ReadTimeout here has an empty str(), so the route logged
    nothing useful and answered an opaque 502.
    """
    try:
        backlog = await get_backlog()
    except Exception as exc:
        logger.error("grooming: backlog fetch failed: %r", exc, exc_info=True)
        raise UpstreamError(
            f"grooming pass aborted: backlog fetch failed "
            f"({type(exc).__name__}{f': {exc}' if str(exc) else ''})"
        ) from exc
    try:
        specs_by_id = {
            item["id"].removeprefix("specs:"): item
            for item in await query_items("po", id_prefix="specs:", strict=True)
            if item.get("id", "").startswith("specs:")
        }
    except Exception as exc:
        logger.error("grooming: specs fetch failed: %r", exc, exc_info=True)
        raise UpstreamError(
            f"grooming pass aborted: specs fetch failed "
            f"({type(exc).__name__}{f': {exc}' if str(exc) else ''})"
        ) from exc
    try:
        analyses_raw = await list_analyses()
    except Exception as exc:
        logger.error("grooming: analyses fetch failed: %r", exc, exc_info=True)
        raise UpstreamError(
            f"grooming pass aborted: analyses fetch failed "
            f"({type(exc).__name__}{f': {exc}' if str(exc) else ''})"
        ) from exc
    return backlog, specs_by_id, analyses_raw


async def run_grooming_pass() -> dict:
    backlog, specs_by_id, analyses_raw = await _load_pass_inputs()
    blocker_states = {
        item["identifier"]: item.get("state")
        for item in backlog
        if isinstance(item, dict) and item.get("identifier")
    }
    children_by_parent: dict[str, list[dict]] = {}
    for story in backlog:
        parent = story.get("parent") if isinstance(story, dict) else None
        if (
            isinstance(parent, str)
            and parent.strip()
            and parent.strip() != str(story.get("identifier") or "").strip()
        ):
            children_by_parent.setdefault(parent.strip(), []).append(story)

    analyses = {item["identifier"]: item for item in analyses_raw}
    response = GroomingPassResponse(total=len(backlog))
    for story in backlog:
        state = normalize_state(story.get("state")) if isinstance(story, dict) else ""
        if not isinstance(story, dict) or (
            state in STORY_STATES and state not in (TODO_STATE, GROOMING_STATE)
        ):
            response.skipped += 1
            continue

        identifier = str(story.get("identifier") or "")
        result = None
        current_state = state
        try:
            analysis = (
                analyses.get(identifier)
                if state in (TODO_STATE, GROOMING_STATE)
                else None
            )
            result = GroomingStoryResult(
                **classify_story(
                    story,
                    analysis,
                    children=children_by_parent.get(identifier, []),
                    specs=specs_by_id.get(identifier),
                )
            )
            if result.new_state != state:
                await update_state(identifier, result.new_state)
                current_state = result.new_state
                logger.info(
                    "grooming: %s %s -> %s (%s)",
                    identifier,
                    state,
                    result.new_state,
                    result.decision,
                )
            story["state"] = result.new_state
            if (
                result.decision in ("unchanged", "groomed")
                and result.new_state == TODO_STATE
                and result.small
            ):
                checklist = readiness_checklist(
                    story,
                    specs=specs_by_id.get(identifier),
                    children=children_by_parent.get(identifier, []),
                    blocker_states=blocker_states,
                )
                if checklist["ready"]:
                    await update_state(identifier, READY_STATE)
                    result.new_state = READY_STATE
                    result.decision = "promoted"
                    result.reason = "ready: DoR passed and story is small"
                    story["state"] = READY_STATE
            if result.decision == "blocked" and result.questions:
                await add_comment(
                    identifier, format_clarification_comment(result.questions)
                )
                logger.info(
                    "grooming: %s moved to Blocked with clarification comment",
                    identifier,
                )
        except Exception as exc:
            logger.error("grooming: story %s failed: %s", identifier, _fail_detail(exc))
            response.results.append(
                GroomingStoryResult(
                    identifier=identifier,
                    title=str(story.get("title") or ""),
                    previous_state=state,
                    new_state=current_state,
                    decision="error",
                    reason=f"error: {_fail_detail(exc)}",
                    error=_fail_detail(exc),
                    structure_compliant=result.structure_compliant if result else None,
                    structure_violations=result.structure_violations if result else [],
                )
            )
            response.errors += 1
            continue

        response.results.append(result)
        if result.decision == "flagged":
            response.flagged += 1
        elif result.decision == "groomed":
            response.groomed += 1
        elif result.decision == "promoted":
            response.promoted += 1
        elif result.decision == "unchanged":
            response.unchanged += 1
        elif result.decision == "blocked":
            response.blocked += 1
        elif result.decision == "skipped":
            response.skipped += 1
    try:
        split_result = await run_split_pass(backlog, limit=MAX_SPLITS_PER_PASS)
    except Exception as exc:
        logger.error("grooming: split pass failed: %s", _fail_detail(exc))
        split_result = {"error": _fail_detail(exc)}
    response.split = SplitPassResponse(**split_result)
    try:
        await persist_grooming_status(
            promoted=response.promoted,
            flagged=response.flagged,
            split=int(getattr(response.split, "split", 0) or 0),
        )
    except Exception as exc:
        logger.error("grooming: status persist failed: %s", _fail_detail(exc))
    return response.model_dump()


SPLIT_EPIC_LABEL = "split-epic"
_SPLIT_APP = "grooming-split"
_SPLIT_LEASE_SECONDS = 600


async def _checkpoint_split(identifier: str, owner: str, **fields) -> dict:
    return await update_item_fields(
        _SPLIT_APP,
        identifier,
        {**fields, "split_owner_expires_at": int(time()) + _SPLIT_LEASE_SECONDS},
        condition_expression="split_owner = :owner",
        condition_attr_values={":owner": owner},
    )


@asynccontextmanager
async def claim_split_parent(identifier: str):
    owner = uuid4().hex

    async def acquire():
        now = int(time())
        return await update_item_fields(
            _SPLIT_APP,
            identifier,
            {
                "split_owner": owner,
                "split_owner_expires_at": now + _SPLIT_LEASE_SECONDS,
            },
            condition_expression=(
                "attribute_not_exists(split_owner) OR split_owner = :owner "
                "OR attribute_not_exists(split_owner_expires_at) OR split_owner_expires_at <= :now"
            ),
            condition_attr_values={":owner": owner, ":now": now},
        )

    release = True
    try:
        try:
            try:
                progress = await acquire()
            except ClioConflictError:
                raise
            except UpstreamError:
                # Retry with the same owner if Clio committed but lost the reply.
                progress = await acquire()
        except ClioConflictError:
            release = False
            progress = None
        yield progress
    finally:
        if release:
            try:
                await update_item_fields(
                    _SPLIT_APP,
                    identifier,
                    {},
                    remove_fields=["split_owner", "split_owner_expires_at"],
                    condition_expression="split_owner = :owner",
                    condition_attr_values={":owner": owner},
                )
            except ClioConflictError:
                pass  # The claim was never acquired or has already been replaced.
            except UpstreamError:
                logger.warning(
                    "split: could not release claim for %s", identifier, exc_info=True
                )


def is_small_child(child: dict) -> bool:
    """Check that the child has a title and meets Apollo's smallness rule."""
    if not isinstance(child, dict):
        return False
    title = child.get("title")
    return isinstance(title, str) and bool(title.strip()) and is_small(child)


def partition_children(children: list[dict]) -> tuple[list[dict], list[dict]]:
    """Separate valid and rejected child specs, preserving their order."""
    valid, rejected = [], []
    for child in children:
        if is_small_child(child):
            valid.append(child)
        else:
            rejected.append(child)
    return valid, rejected


SPLIT_SYSTEM_PROMPT = """Decompose the oversized story into small child stories.
Return a strict JSON array. Each object must have exactly these keys:
"title" (string), "description" (string), "effort" (the string "S"),
"affected_files" (an array of strings naming at most 3 affected files), and
"acceptance_criteria" (a non-empty array of short checkable statements or a
non-empty string with checkable criteria).
Use the owner's sizing rule: small means about 5 minutes of agent work, one
coherent change, effort "S", at most 3 affected files, and checkable acceptance criteria.
Return only the JSON array, with no prose or Markdown fences."""


def parse_split_plan(raw: str) -> list[dict]:
    """Parse a JSON split plan, accepting fenced output and keeping only objects."""
    try:
        if isinstance(raw, str):
            raw = raw.strip()
            if raw.startswith("```") and raw.endswith("```"):
                raw = raw[3:-3].strip().removeprefix("json").strip()
        plan = json.loads(raw)
    except (ValueError, json.JSONDecodeError, TypeError):
        return []
    return (
        [child for child in plan if isinstance(child, dict)]
        if isinstance(plan, list)
        else []
    )


async def plan_split(story: dict, analysis: dict | None) -> list[dict]:
    """Ask Pythia for a split plan using the story and Apollo analysis."""
    prompt = (
        f"Title: {story.get('title') or ''}\n"
        f"Description: {story.get('description') or ''}\n"
    )
    if analysis is None:
        prompt += "Apollo analysis is unavailable."
    else:
        prompt += (
            f"Apollo affected files: {analysis.get('affected_files')}\n"
            f"Apollo notes: {analysis.get('notes') or ''}"
        )
    system = await inject_lessons(GROOMING_AGENT_ID, SPLIT_SYSTEM_PROMPT)
    raw = await generate_text(prompt, system=system)
    return parse_split_plan(raw)


_ACCEPTANCE_HEADING = re.compile(
    r"(?im)^[ \t]{0,3}#{1,6}[ \t]+acceptance criteria[ \t]*:?[ \t]*#*[ \t]*$"
)
_MARKDOWN_HEADING = re.compile(r"(?m)^[ \t]{0,3}#{1,6}[ \t]+")
_TEST_PLAN_HEADING = re.compile(r"(?im)^[ \t]{0,3}#{1,6}[ \t]+test[ \t]+plan")
DEFAULT_TEST_PLAN = (
    "## Test Plan\n"
    "- Run the focused unit tests for the affected files and verify every "
    "acceptance criterion."
)


def child_description(child: dict) -> str:
    """Keep the scope and consolidate acceptance criteria into one section."""
    description = str(child.get("description") or "").strip()
    criteria = child.get("acceptance_criteria")
    if isinstance(criteria, (list, tuple)):
        criteria = "\n".join(
            f"- {item.strip()}"
            for item in criteria
            if isinstance(item, str) and item.strip()
        )
    criteria = criteria.strip() if isinstance(criteria, str) else ""

    body, *sections = _ACCEPTANCE_HEADING.split(description)
    body_parts = [body.strip()]
    criteria_parts = [part.strip() for part in _ACCEPTANCE_HEADING.split(criteria)]
    for section in sections:
        heading = _MARKDOWN_HEADING.search(section)
        if heading:
            body_parts.append(section[heading.start() :].strip())
            section = section[: heading.start()]
        criteria_parts.append(section.strip())

    criteria = "\n\n".join(dict.fromkeys(filter(None, criteria_parts)))
    if not criteria:
        criteria = (
            f"- Implement the scoped change: {child['title'].strip()}.\n"
            "- Verify the change with a focused test or documented check.\n"
            "- Keep the change at effort S and within 3 affected files."
        )
    description = "\n\n".join(
        filter(None, [*body_parts, f"## Acceptance criteria\n{criteria}"])
    )
    if not _TEST_PLAN_HEADING.search(description):
        description += f"\n\n{DEFAULT_TEST_PLAN}"
    return description


def _skipped_split(
    identifier: str, reason: str, existing_children: list[str] | None = None
) -> dict:
    outcome = {
        "identifier": identifier,
        "created": [],
        "rejected": [],
        "archived": False,
        "main_story": True,
        "skipped": True,
        "reason": reason,
    }
    if existing_children:
        outcome["existing_children"] = existing_children
    return outcome


async def split_story(
    parent: dict,
    children: list[dict],
    existing_children: list[str] | None = None,
    *,
    progress: dict | None = None,
    siblings: list[dict] | None = None,
) -> dict:
    """Create small child stories in the todo state; PO groups them under the unchanged main story."""
    identifier = str(parent.get("identifier") or "")
    state = normalize_state(parent.get("state"))
    raw_labels = list(parent.get("labels") or [])
    labels = set(raw_labels)
    if state == ARCHIVED_STATE or SPLIT_EPIC_LABEL in labels:
        return _skipped_split(identifier, "already split")
    if existing_children:
        return _skipped_split(identifier, "already has children", existing_children)

    # Find the ancestor epic to use as the parent for child stories
    # This prevents deep nesting: stories should be directly under epics, not under other stories
    from po import find_ancestor_epic
    ancestor_epic = await find_ancestor_epic(identifier)
    epic_parent_id = ancestor_epic if ancestor_epic else identifier
    
    if epic_parent_id != identifier:
        logger.info(
            "split_story: using ancestor epic %s as parent instead of story %s",
            epic_parent_id,
            identifier,
        )

    valid, rejected = partition_children(children)
    rejected_titles = []
    for child in rejected:
        title = child.get("title") if isinstance(child, dict) else None
        rejected_titles.append(str(title or "").strip() or "untitled")

    created = []
    inherited = profile_labels(raw_labels)[:1]
    if inherited:
        child_labels = inherited
    else:
        try:
            allocations = dict(await get_allocations())
        except Exception as exc:  # noqa: BLE001 — never block split creation
            logger.warning(
                "grooming: could not read allocations for split profile: %s", exc
            )
            allocations = dict(DEFAULT_ALLOCATIONS)
        try:
            context_backlog = _SPLIT_QUOTA_BACKLOG.get()
            if context_backlog is not None:
                quota_backlog = list(context_backlog)
            else:
                quota_backlog = await get_backlog()
        except Exception as exc:  # noqa: BLE001 — never block split creation
            logger.warning("grooming: could not read backlog for split quota: %s", exc)
            quota_backlog = []
        if not isinstance(quota_backlog, list):
            quota_backlog = []
        try:
            child_labels = [
                profile_label(
                    select_creation_profile(quota_backlog, allocations)["profile"]
                )
            ]
        except Exception as exc:  # noqa: BLE001 — never block split creation
            logger.warning("grooming: quota profile selection failed: %s", exc)
            child_labels = [
                profile_label(await scope_profiles.get_active_story_profile())
            ]
    priority = parent.get("priority")
    child_ids = dict((progress or {}).get("child_ids", {}))
    prepared = list((progress or {}).get("prepared", []))
    siblings_by_id = {item["identifier"]: item for item in siblings or []}
    for index, child in enumerate(valid):
        position = str(index)
        title, description = child["title"].strip(), child_description(child)
        child_id = child_ids.get(position)
        if child_id in prepared:
            continue
        if progress is not None:
            await _checkpoint_split(identifier, progress["split_owner"])
        existing = siblings_by_id.get(child_id)
        if not child_id:
            # Recover a creation whose response or checkpoint was lost.
            existing = next(
                (
                    sibling
                    for identifier_, sibling in siblings_by_id.items()
                    if identifier_ not in child_ids.values()
                    and sibling.get("title") == title
                    and sibling.get("description") == description
                ),
                None,
            )
            if existing is None:
                issue = await create_issue(
                    title, description, priority, epic_parent_id, child_labels
                )
                child_id = issue["identifier"]
            else:
                child_id = existing["identifier"]
            child_ids[position] = child_id
            if progress is not None:
                await _checkpoint_split(
                    identifier, progress["split_owner"], child_ids=child_ids
                )
        analysis = await get_analysis(child_id)
        if not analysis or analysis.get("code_inspected") is False:
            analysis = await analyze_story(child_id, require_storage=True)
        if analysis.get("code_inspected") is False:
            raise UpstreamError(
                f"code inspection incomplete for split child {child_id}"
            )
        if progress is not None:
            await _checkpoint_split(identifier, progress["split_owner"])
        if existing is None or normalize_state(existing.get("state")) in {
            "",
            BACKLOG_STATE,
            PENDING_STATE,
            "Triage",
        }:
            await update_state(child_id, TODO_STATE)
        prepared.append(child_id)
        if progress is not None:
            await _checkpoint_split(
                identifier, progress["split_owner"], prepared=prepared
            )
        created.append(child_id)
        logger.info(
            "split: prepared child %s of %s in %s", child_id, identifier, TODO_STATE
        )

    outcome = {
        "identifier": identifier,
        "created": created,
        "rejected": rejected_titles,
        "archived": False,
        "main_story": bool(child_ids),
        "skipped": False,
    }
    if not child_ids:
        outcome["reason"] = "no small children to create"
    return outcome


async def _split_family(identifier: str) -> tuple[dict | None, list[dict]]:
    backlog = await get_backlog()
    parent = next(
        (item for item in backlog if item.get("identifier") == identifier), None
    )
    siblings = [
        item
        for item in backlog
        if item.get("parent") == identifier
        and item.get("identifier")
        and item["identifier"] != identifier
    ]
    return parent, siblings


async def _split_with_claim(story: dict) -> dict:
    identifier = story["identifier"]
    if SPLIT_EPIC_LABEL in (story.get("labels") or []):
        return _skipped_split(identifier, "already split")
    async with claim_split_parent(identifier) as progress:
        if progress is None:
            return _skipped_split(identifier, "split in progress")
        current, siblings = await _split_family(identifier)
        if not current or normalize_state(current.get("state")) != GROOMING_STATE:
            return _skipped_split(identifier, f"parent no longer in {GROOMING_STATE}")
        if progress.get("split_done"):
            if siblings:
                return _skipped_split(
                    identifier,
                    "already has children",
                    sorted(item["identifier"] for item in siblings),
                )
            progress = await _checkpoint_split(
                identifier,
                progress["split_owner"],
                split_done=False,
                split_plan=None,
                child_ids={},
                prepared=[],
            )
        plan = progress.get("split_plan")
        if siblings and plan is None:
            return _skipped_split(
                identifier,
                "already has children",
                sorted(item["identifier"] for item in siblings),
            )
        if plan is None:
            analysis = await get_analysis(identifier)
            if not isinstance(analysis, dict):
                return _skipped_split(identifier, "analysis unavailable")
            plan = await plan_split(current, analysis)
            current, siblings = await _split_family(identifier)
            if not current or normalize_state(current.get("state")) != GROOMING_STATE:
                return _skipped_split(identifier, "parent no longer in Grooming")
            if siblings:
                return _skipped_split(
                    identifier,
                    "already has children",
                    sorted(item["identifier"] for item in siblings),
                )
            if partition_children(plan)[0]:
                await _checkpoint_split(
                    identifier, progress["split_owner"], split_plan=plan
                )
        outcome = await split_story(current, plan, progress=progress, siblings=siblings)
        if outcome["main_story"]:
            await _checkpoint_split(
                identifier, progress["split_owner"], split_done=True
            )
        return outcome


async def _run_split_preview_pass(
    backlog: list[dict] | None = None, *, limit: int | None = None
) -> dict:
    """Plan splits without claiming parents or writing issues."""
    if backlog is None:
        backlog = await get_backlog()

    children_by_parent: dict[str, list[str]] = {}
    for story in backlog:
        if not isinstance(story, dict):
            continue
        parent, child = story.get("parent"), story.get("identifier")
        if isinstance(parent, str) and parent and child and parent != child:
            children_by_parent.setdefault(parent, []).append(child)

    results = []
    all_proposed: list[ProposedSplitItem] = []
    processed = 0
    for story in backlog:
        if (
            not isinstance(story, dict)
            or normalize_state(story.get("state")) != GROOMING_STATE
        ):
            continue

        identifier = str(story.get("identifier") or "")
        if limit is not None and processed >= limit:
            break
        items: list[ProposedSplitItem] = []
        try:
            if SPLIT_EPIC_LABEL in (story.get("labels") or []):
                outcome = _skipped_split(identifier, "already split")
            elif children := children_by_parent.get(identifier):
                outcome = _skipped_split(
                    identifier, "already has children", sorted(children)
                )
            else:
                analysis = await get_analysis(identifier)
                if not isinstance(analysis, dict):
                    outcome = _skipped_split(identifier, "analysis unavailable")
                else:
                    plan = await plan_split(story, analysis)
                    valid, rejected = partition_children(plan)
                    rejected_titles = [
                        str(
                            (child.get("title") if isinstance(child, dict) else None)
                            or ""
                        ).strip()
                        or "untitled"
                        for child in rejected
                    ]
                    items = [
                        ProposedSplitItem(
                            title=child["title"].strip(),
                            parent=identifier,
                            parent_group=identifier,
                        )
                        for child in valid
                    ]
                    outcome = {
                        "identifier": identifier,
                        "created": [],
                        "rejected": rejected_titles,
                        "archived": False,
                        "main_story": bool(items),
                        "skipped": False,
                    }
        except Exception as exc:
            logger.error("split: story %s failed: %s", identifier, _fail_detail(exc))
            outcome = {"identifier": identifier, "error": _fail_detail(exc)}
        results.append(outcome)
        all_proposed.extend(items)
        if not outcome.get("skipped"):
            processed += 1

    return {
        "total": len(results),
        "split": 0,
        "results": results,
        "proposed": [item.model_dump() for item in all_proposed],
    }


async def run_split_pass(
    backlog: list[dict] | None = None, *, limit: int | None = None
) -> dict:
    """Split Grooming stories without children, isolating per-story failures."""
    if _SPLIT_PREVIEW.get():
        return await _run_split_preview_pass(backlog, limit=limit)

    if backlog is None:
        backlog = await get_backlog()
    results = []
    processed = 0
    quota_backlog_token = _SPLIT_QUOTA_BACKLOG.set(list(backlog))
    try:
        for story in backlog:
            if (
                not isinstance(story, dict)
                or normalize_state(story.get("state")) != GROOMING_STATE
            ):
                continue

            identifier = str(story.get("identifier") or "")
            if limit is not None and processed >= limit:
                break
            try:
                outcome = await _split_with_claim(story)
            except Exception as exc:
                logger.error(
                    "split: story %s failed: %s", identifier, _fail_detail(exc)
                )
                outcome = {"identifier": identifier, "error": _fail_detail(exc)}
            results.append(outcome)
            if not outcome.get("skipped"):
                processed += 1
    finally:
        _SPLIT_QUOTA_BACKLOG.reset(quota_backlog_token)

    return {
        "total": len(results),
        "split": sum(bool(outcome.get("created")) for outcome in results),
        "results": results,
    }
