"""Apollo smallness grooming pass (COM-997 / C3).

A story is small iff Apollo code_analysis.get_analysis(identifier) reports
effort == "S" AND affected_files <= 3. Runs on a 25-minute CronJob via
POST /internal/grooming/pass; additive only (finisher and suggest_next untouched).
"""

import logging

from code_analysis import get_analysis
from grooming_models import GroomingPassResponse, GroomingStoryResult
from issue_client import add_comment, get_backlog, update_state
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
