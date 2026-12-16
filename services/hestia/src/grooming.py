"""Apollo smallness grooming pass (COM-997 / C3).

A story is small iff Apollo code_analysis.get_analysis(identifier) reports
effort == "S" AND affected_files <= 3. Runs on a 25-minute CronJob via
POST /internal/grooming/pass; additive only (finisher and suggest_next untouched).
"""

import json
import logging

from code_analysis import get_analysis
from grooming_models import GroomingPassResponse, GroomingStoryResult
from issue_client import add_comment, add_label, create_issue, get_backlog, update_state
from pythia_client import generate_text
from story_states import normalize_state

logger = logging.getLogger(__name__)
TODO_STATE = "Todo"
GROOMING_STATE = "Grooming"
BLOCKED_STATE = "Blocked"
SMALL_EFFORT = "S"
MAX_SMALL_AFFECTED_FILES = 3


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


def clarification_questions(story: dict, analysis: dict | None) -> list[str]:
    questions = []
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
                questions.extend(
                    q.strip() for q in explicit if isinstance(q, str) and q.strip()
                )

    if flagged and not questions:
        questions.append(
            "Scope or acceptance criteria are ambiguous; confirm scope and acceptance criteria before grooming or splitting."
        )
    if not isinstance(analysis, dict):
        questions.append(
            "Apollo analysis is unavailable; confirm scope, acceptance criteria, and affected files before grooming or splitting."
        )
    elif analysis.get("code_inspected") is False:
        questions.append(
            "Apollo has not inspected the code; confirm affected files and scope before grooming or splitting."
        )
    else:
        effort = str(analysis.get("effort") or "").strip().upper()
        if effort not in {"S", "M", "L"}:
            questions.append(
                "Apollo analysis does not report a valid effort size (S/M/L); confirm scope before grooming or splitting."
            )
        files = analysis.get("affected_files")
        if files is not None and not isinstance(files, list):
            questions.append(
                "Apollo analysis does not report an affected_files list; confirm scope before grooming or splitting."
            )
    return list(dict.fromkeys(questions))


def format_clarification_comment(questions: list[str]) -> str:
    bullets = "\n".join(f"- {question}" for question in questions)
    return (
        "Grooming clarification needed before this story can be sized or split:\n\n"
        f"Open questions:\n{bullets}\n\n"
        "Moved to Blocked by the grooming pass. Please answer the open questions "
        "and move the story back to Todo to resume grooming."
    )


def classify_story(story: dict, analysis: dict | None) -> dict:
    state = normalize_state(story.get("state"))
    result = {
        "identifier": str(story.get("identifier") or ""),
        "title": str(story.get("title") or ""),
        "previous_state": state,
        "new_state": state,
        "small": False,
        "questions": [],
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
        reason = "needs clarification: " + "; ".join(questions)
    elif small:
        if state == TODO_STATE:
            decision = "unchanged"
            reason = "small: effort S and <=3 affected files"
        else:
            decision, new_state = "groomed", TODO_STATE
            reason = "groomed: small story returned to Todo"
    else:
        # Clarification checks have already verified the sizing fields.
        effort = str((analysis or {}).get("effort") or "").strip().upper()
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


async def run_grooming_pass() -> dict:
    backlog = await get_backlog()
    response = GroomingPassResponse(total=len(backlog))
    for story in backlog:
        state = normalize_state(story.get("state")) if isinstance(story, dict) else ""
        if state not in (TODO_STATE, GROOMING_STATE):
            response.skipped += 1
            continue

        identifier = str(story.get("identifier") or "")
        try:
            analysis = await get_analysis(identifier)
            result = GroomingStoryResult(**classify_story(story, analysis))
            if result.new_state != state:
                await update_state(identifier, result.new_state)
                logger.info(
                    "grooming: %s %s -> %s (%s)",
                    identifier,
                    state,
                    result.new_state,
                    result.decision,
                )
            if result.decision == "blocked" and result.questions:
                await add_comment(
                    identifier, format_clarification_comment(result.questions)
                )
                logger.info(
                    "grooming: %s moved to Blocked with clarification comment",
                    identifier,
                )
        except Exception as exc:
            logger.error("grooming: story %s failed: %s", identifier, exc)
            response.results.append(
                GroomingStoryResult(
                    identifier=identifier,
                    title=str(story.get("title") or ""),
                    previous_state=state,
                    new_state=state,
                    decision="error",
                    reason=f"error: {exc}",
                    error=str(exc),
                )
            )
            response.errors += 1
            continue

        response.results.append(result)
        if result.decision == "flagged":
            response.flagged += 1
        elif result.decision == "groomed":
            response.groomed += 1
        elif result.decision == "unchanged":
            response.unchanged += 1
        elif result.decision == "blocked":
            response.blocked += 1
    return response.model_dump()


SPLIT_EPIC_LABEL = "split-epic"
ARCHIVED_STATE = "Archived"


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
"title" (string), "description" (string), "effort" (the string "S"), and
"affected_files" (an array of strings naming at most 3 affected files).
Every child must meet both limits: effort "S" and at most 3 affected files.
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
    raw = await generate_text(prompt, system=SPLIT_SYSTEM_PROMPT)
    return parse_split_plan(raw)


async def split_story(parent: dict, children: list[dict]) -> dict:
    """Create small children in Todo, then archive and label their parent."""
    identifier = str(parent.get("identifier") or "")
    state = normalize_state(parent.get("state"))
    labels = set(parent.get("labels") or [])
    if state == ARCHIVED_STATE or SPLIT_EPIC_LABEL in labels:
        return {
            "identifier": identifier,
            "created": [],
            "rejected": [],
            "archived": False,
            "skipped": True,
            "reason": "already split",
        }

    valid, rejected = partition_children(children)
    rejected_titles = []
    for child in rejected:
        title = child.get("title") if isinstance(child, dict) else None
        rejected_titles.append(str(title or "").strip() or "untitled")

    created = []
    priority = parent.get("priority")
    for child in valid:
        issue = await create_issue(
            child["title"].strip(), child.get("description") or "", priority, identifier
        )
        child_id = issue["identifier"]
        await update_state(child_id, TODO_STATE)
        created.append(child_id)
        logger.info("split: created child %s of %s in Todo", child_id, identifier)

    if not created:
        return {
            "identifier": identifier,
            "created": [],
            "rejected": rejected_titles,
            "archived": False,
            "skipped": False,
            "reason": "no small children to create",
        }

    await update_state(identifier, ARCHIVED_STATE)
    await add_label(identifier, SPLIT_EPIC_LABEL)
    return {
        "identifier": identifier,
        "created": created,
        "rejected": rejected_titles,
        "archived": True,
        "skipped": False,
    }


async def run_split_pass() -> dict:
    """Plan and execute splits for Grooming stories, isolating per-story failures."""
    backlog = await get_backlog()
    results = []
    for story in backlog:
        if (
            not isinstance(story, dict)
            or normalize_state(story.get("state")) != GROOMING_STATE
        ):
            continue

        identifier = str(story.get("identifier") or "")
        try:
            analysis = await get_analysis(identifier)
            children = await plan_split(story, analysis)
            outcome = await split_story(story, children)
        except Exception as exc:
            logger.error("split: story %s failed: %s", identifier, exc)
            outcome = {"identifier": identifier, "error": str(exc)}
        results.append(outcome)

    return {
        "total": len(results),
        "split": sum(bool(outcome.get("created")) for outcome in results),
        "results": results,
    }
