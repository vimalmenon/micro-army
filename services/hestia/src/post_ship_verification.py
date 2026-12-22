"""Post-ship verification: recapture shipped UX screens and grade suggestions."""

import asyncio
import base64
import json
import logging
import re
from datetime import datetime, timezone

import design_profiles
import po_status
import screenshot_client
import vision_client
from agent_outcomes import record_outcome

from shared.profiles import STORY_PROFILES, validate_profile_if_present

logger = logging.getLogger(__name__)

VERIFIED = "verified"
NOT_LANDED = "not_landed"
INCONCLUSIVE = "inconclusive"
PENDING = "pending"
VERDICTS = (VERIFIED, NOT_LANDED, INCONCLUSIVE)
SIGNAL_BY_VERDICT = {
    VERIFIED: "suggestion_verified",
    NOT_LANDED: "suggestion_not_landed",
    INCONCLUSIVE: "suggestion_inconclusive",
}
OUTCOME_AGENT_ID = "ux-designer"
CAPTURE_TIMEOUT = 0.5
_PROFILE_WEBSITES = {
    "completeautomate": "complete-automate",
    "vimalmenon": "vimal-menon",
    "admin": "admin",
}


def _now(now: datetime | str | None = None) -> str:
    if isinstance(now, str):
        return now
    return (now or datetime.now(timezone.utc)).isoformat()


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _lower(value: object) -> str:
    return _text(value).casefold()


def website_for_profile(profile: str) -> str:
    name = _lower(profile)
    return _PROFILE_WEBSITES.get(name, name)


def capture_profile(capture: dict) -> str:
    if not isinstance(capture, dict):
        return ""
    explicit = _lower(capture.get("profile"))
    if explicit in STORY_PROFILES:
        return explicit
    website = _lower(capture.get("website"))
    aliases = {
        "admin": "admin",
        "completeautomate": "completeautomate",
        "complete-automate": "completeautomate",
        "vimalmenon": "vimalmenon",
        "vimal-menon": "vimalmenon",
    }
    if website in aliases:
        return aliases[website]
    try:
        resolved = design_profiles.profile_for_screenshot(capture)
    except Exception:  # noqa: BLE001 - profile matching is best-effort
        resolved = ""
    return resolved if resolved in STORY_PROFILES else ""


def _baseline_usable(capture: object) -> bool:
    if not isinstance(capture, dict) or not _text(capture.get("id")):
        return False
    return _lower(capture.get("capture_status")) not in {"pending", "running", "failed"}


def _before_suggestion(capture: dict, suggestion: dict) -> bool:
    cutoff = _text(suggestion.get("accepted_at")) or _text(suggestion.get("created_at"))
    created = _text(capture.get("created_at"))
    if cutoff and created:
        return created <= cutoff
    return True


def _screen_matches(suggestion: dict, capture: dict) -> bool:
    wanted = _text(suggestion.get("screen"))
    if not wanted:
        return True
    normalized = wanted.casefold().rstrip("/")
    for value in (
        capture.get("screen"),
        capture.get("scene"),
        capture.get("source_url"),
        capture.get("name"),
        capture.get("id"),
    ):
        candidate = _text(value).casefold().rstrip("/")
        if candidate and candidate == normalized:
            return True
    return False


def recapture_payload(suggestion: dict, baseline: dict) -> dict:
    """Build the Argus URL-capture payload for the affected screen viewport."""
    profile = _lower(suggestion.get("profile")) or capture_profile(baseline)
    url = _text(baseline.get("source_url"))
    if not url:
        screen = _text(suggestion.get("screen"))
        if screen.startswith(("http://", "https://")):
            url = screen
    if not url:
        raise ValueError("baseline capture has no source_url for recapture")
    viewport = (
        _text(suggestion.get("viewport"))
        or _text(baseline.get("viewport"))
        or "desktop"
    )
    scene = (
        _text(suggestion.get("screen"))
        or _text(baseline.get("scene"))
        or _text(baseline.get("name"))
    )
    return {
        "url": url,
        "scene": scene,
        "website": website_for_profile(profile),
        "viewport": viewport,
        "scope": "screen",
    }


async def find_baseline_capture(
    suggestion: dict,
    *,
    screenshots: list[dict] | None = None,
    get_screenshot_fn=None,
) -> dict | None:
    """Locate the pre-change capture for a suggestion, else None."""
    shots = (
        screenshots
        if isinstance(screenshots, list)
        else await screenshot_client.list_screenshots()
    )
    shots = [shot for shot in shots if isinstance(shot, dict)]
    by_id = {_text(shot.get("id")): shot for shot in shots if _text(shot.get("id"))}
    fetcher = get_screenshot_fn or screenshot_client.get_screenshot
    for shot_id in suggestion.get("evidence_screenshot_ids") or []:
        shot_id = _text(shot_id)
        if not shot_id:
            continue
        match = by_id.get(shot_id)
        if match is None:
            try:
                match = await fetcher(shot_id)
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "post-ship: could not fetch baseline capture %s: %s",
                    shot_id,
                    exc,
                )
                match = None
        if _baseline_usable(match) and (
            not suggestion.get("profile")
            or not capture_profile(match)
            or capture_profile(match) == _lower(suggestion.get("profile"))
        ):
            return match
    profile = _lower(suggestion.get("profile"))
    viewport = _lower(suggestion.get("viewport"))
    candidates = [
        shot
        for shot in shots
        if _baseline_usable(shot)
        and _before_suggestion(shot, suggestion)
        and (not profile or capture_profile(shot) == profile)
        and (not viewport or _lower(shot.get("viewport")) == viewport)
        and _screen_matches(suggestion, shot)
    ]
    if not candidates:
        return None
    candidates.sort(
        key=lambda shot: (_text(shot.get("created_at")), _text(shot.get("id")))
    )
    return candidates[-1]


def parse_comparison_response(raw: object) -> dict:
    text = raw.strip() if isinstance(raw, str) else ""
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].strip().lower() in {"```", "```json"}:
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    try:
        parsed = json.loads(text)
    except (TypeError, ValueError):
        return {
            "verdict": INCONCLUSIVE,
            "reason": "comparison response was not valid JSON",
        }
    if not isinstance(parsed, dict):
        return {
            "verdict": INCONCLUSIVE,
            "reason": "comparison response was not an object",
        }
    verdict = re.sub(
        r"[\s-]+", "_", _lower(parsed.get("verdict") or parsed.get("status"))
    )
    aliases = {"landed": VERIFIED, "fixed": VERIFIED, "unverified": INCONCLUSIVE}
    verdict = aliases.get(verdict, verdict)
    reason = _text(parsed.get("reason") or parsed.get("evidence"))[:300]
    if verdict not in VERDICTS:
        return {
            "verdict": INCONCLUSIVE,
            "reason": reason or "comparison returned an unrecognized verdict",
        }
    return {"verdict": verdict, "reason": reason}


def _comparison_prompt(suggestion: dict, baseline_id: str, post_id: str) -> str:
    return (
        "You are verifying whether a shipped UX improvement landed. "
        f"Image 1 is the BEFORE capture ({baseline_id}); image 2 is the AFTER "
        f"capture ({post_id}).\n\n"
        f"Original suggestion: {suggestion.get('title') or ''}\n"
        f"Description: {suggestion.get('description') or ''}\n"
        f"Component: {suggestion.get('component') or ''}\n"
        f"Standard: {suggestion.get('standard') or ''}\n\n"
        "Return ONLY a JSON object: "
        '{"verdict": "verified|not_landed|inconclusive", "reason": "..."}.\n'
        "verified = the after capture clearly implements the suggestion; "
        "not_landed = the screen is unchanged or the change does not address "
        "the suggestion; inconclusive = the images cannot establish either."
    ).strip()


async def compare_capture_images(
    baseline: dict,
    post: dict,
    suggestion: dict,
    *,
    image_fetcher=None,
    vision_fn=None,
) -> dict:
    baseline_id, post_id = _text(baseline.get("id")), _text(post.get("id"))
    evidence_ids = [value for value in (baseline_id, post_id) if value]
    fetcher = image_fetcher or screenshot_client.get_screenshot_image
    try:
        baseline_bytes = await fetcher(baseline_id)
        post_bytes = await fetcher(post_id)
    except Exception as exc:  # noqa: BLE001
        return {
            "verdict": INCONCLUSIVE,
            "reason": f"could not load capture images: {exc}",
            "evidence_capture_ids": evidence_ids,
        }
    if not isinstance(baseline_bytes, bytes) or not baseline_bytes:
        return {
            "verdict": INCONCLUSIVE,
            "reason": "baseline capture image unavailable",
            "evidence_capture_ids": evidence_ids,
        }
    if not isinstance(post_bytes, bytes) or not post_bytes:
        return {
            "verdict": INCONCLUSIVE,
            "reason": "post-ship capture image unavailable",
            "evidence_capture_ids": evidence_ids,
        }
    data_urls = [
        f"data:image/png;base64,{base64.b64encode(raw).decode('ascii')}"
        for raw in (baseline_bytes, post_bytes)
    ]
    analyze = vision_fn or vision_client.analyze_images
    try:
        raw = await analyze(
            data_urls, _comparison_prompt(suggestion, baseline_id, post_id)
        )
    except Exception as exc:  # noqa: BLE001
        return {
            "verdict": INCONCLUSIVE,
            "reason": f"comparison failed: {exc}",
            "evidence_capture_ids": evidence_ids,
        }
    parsed = parse_comparison_response(raw)
    return {**parsed, "evidence_capture_ids": evidence_ids}


async def _record_verification_outcome(
    suggestion: dict,
    *,
    verdict: str,
    reason: str,
    evidence_capture_ids: list[str],
    baseline_id: str,
    post_id: str,
    story_id: str,
    timestamp: str,
    profile: str,
    screen: str,
    viewport: str,
) -> None:
    signal = SIGNAL_BY_VERDICT.get(verdict)
    if not signal:
        return
    try:
        await asyncio.wait_for(
            record_outcome(
                agent_id=OUTCOME_AGENT_ID,
                source=_text(suggestion.get("id")) or "ux-suggestion",
                signal=signal,
                timestamp=timestamp,
                evidence=(
                    reason
                    or f"Post-ship {verdict} for {suggestion.get('title') or 'UX suggestion'}"
                )[:300],
                details={
                    "suggestion_id": _text(suggestion.get("id")),
                    "verdict": verdict,
                    "story_id": story_id,
                    "profile": profile,
                    "screen": screen,
                    "viewport": viewport,
                    "baseline_capture_id": baseline_id,
                    "post_capture_id": post_id,
                    "evidence_capture_ids": evidence_capture_ids,
                },
            ),
            CAPTURE_TIMEOUT,
        )
    except Exception as exc:  # noqa: BLE001 - outcome telemetry is fail-soft
        logger.warning(
            "post-ship: could not record %s outcome for %s: %s",
            verdict,
            suggestion.get("id"),
            exc,
        )


async def _persist_verdict(
    suggestion: dict,
    *,
    verdict: str,
    reason: str,
    evidence_capture_ids: list[str],
    baseline_id: str,
    post_id: str,
    story_id: str,
    now: str,
    status: str | None = None,
) -> dict:
    suggestion_id = _text(suggestion.get("id"))
    profile = _lower(suggestion.get("profile"))
    screen = _text(suggestion.get("screen"))
    viewport = _text(suggestion.get("viewport")) or "desktop"
    updated = await po_status.record_suggestion_verification(
        suggestion_id,
        verdict=verdict,
        status=status or verdict or PENDING,
        reason=reason,
        evidence_capture_ids=evidence_capture_ids,
        baseline_capture_id=baseline_id,
        post_capture_id=post_id,
        story_id=story_id,
        updated_at=now,
    )
    if verdict in VERDICTS:
        await _record_verification_outcome(
            {**suggestion, **updated},
            verdict=verdict,
            reason=reason,
            evidence_capture_ids=evidence_capture_ids,
            baseline_id=baseline_id,
            post_id=post_id,
            story_id=story_id,
            timestamp=now,
            profile=profile,
            screen=screen,
            viewport=viewport,
        )
    return updated


def _result(
    suggestion: dict,
    *,
    status: str,
    verdict: str | None,
    reason: str,
    evidence_capture_ids: list[str],
    baseline_id: str = "",
    post_id: str = "",
    story_id: str = "",
    updated: dict | None = None,
) -> dict:
    return {
        "suggestion_id": _text(suggestion.get("id")),
        "status": status,
        "verdict": verdict,
        "reason": reason,
        "evidence_capture_ids": evidence_capture_ids,
        "baseline_capture_id": baseline_id,
        "post_capture_id": post_id,
        "profile": _lower(suggestion.get("profile")),
        "screen": _text(suggestion.get("screen")),
        "viewport": _text(suggestion.get("viewport")),
        "story_id": story_id,
        "suggestion": updated,
    }


async def verify_suggestion(
    suggestion: str | dict,
    *,
    story_identifier: str = "",
    screenshots: list[dict] | None = None,
    recapture=None,
    comparator=None,
    image_fetcher=None,
    vision_fn=None,
    get_screenshot_fn=None,
    now: datetime | str | None = None,
    force: bool = False,
) -> dict:
    """Recapture a shipped UX suggestion and record its comparison verdict."""
    if isinstance(suggestion, dict):
        item = suggestion
    else:
        item = await po_status._get_suggestion(_text(suggestion))
    normalized = po_status.normalize_ux_suggestion(item)
    suggestion_id = normalized["id"]
    if not force and normalized["verification_status"] in {
        *VERDICTS,
        PENDING,
    }:
        return _result(
            normalized,
            status="skipped",
            verdict=normalized["verification_status"] or None,
            reason="already_verified",
            evidence_capture_ids=normalized["verification_evidence_capture_ids"],
            baseline_id=normalized["verification_baseline_capture_id"],
            post_id=normalized["verification_post_capture_id"],
            story_id=normalized["verification_story_id"] or story_identifier,
        )
    story_id = story_identifier or normalized["created_identifier"] or ""
    baseline = await find_baseline_capture(
        normalized,
        screenshots=screenshots,
        get_screenshot_fn=get_screenshot_fn,
    )
    if baseline is None:
        return _result(
            normalized,
            status="skipped",
            verdict=None,
            reason="no_baseline_capture",
            evidence_capture_ids=[],
            story_id=story_id,
        )
    baseline_id = _text(baseline.get("id"))
    now_iso = _now(now)
    try:
        payload = recapture_payload(normalized, baseline)
        recapture_fn = recapture or screenshot_client.add_screenshot
        post = await recapture_fn(payload)
    except Exception as exc:  # noqa: BLE001
        reason = f"recapture failed: {exc}"
        updated = await _persist_verdict(
            normalized,
            verdict=INCONCLUSIVE,
            reason=reason,
            evidence_capture_ids=[baseline_id],
            baseline_id=baseline_id,
            post_id="",
            story_id=story_id,
            now=now_iso,
        )
        return _result(
            normalized,
            status=INCONCLUSIVE,
            verdict=INCONCLUSIVE,
            reason=reason,
            evidence_capture_ids=[baseline_id],
            baseline_id=baseline_id,
            story_id=story_id,
            updated=updated,
        )
    post = post if isinstance(post, dict) else {}
    post_id = _text(post.get("id")) or _text(post.get("screenshot_id"))
    if not post_id:
        reason = "recapture returned no capture id"
        updated = await _persist_verdict(
            normalized,
            verdict=INCONCLUSIVE,
            reason=reason,
            evidence_capture_ids=[baseline_id],
            baseline_id=baseline_id,
            post_id="",
            story_id=story_id,
            now=now_iso,
        )
        return _result(
            normalized,
            status=INCONCLUSIVE,
            verdict=INCONCLUSIVE,
            reason=reason,
            evidence_capture_ids=[baseline_id],
            baseline_id=baseline_id,
            story_id=story_id,
            updated=updated,
        )
    evidence_ids = list(dict.fromkeys([baseline_id, post_id]))
    post_status = _lower(post.get("capture_status"))
    if post_status in {"pending", "running"}:
        updated = await _persist_verdict(
            normalized,
            verdict="",
            status=PENDING,
            reason="recapture capture pending",
            evidence_capture_ids=evidence_ids,
            baseline_id=baseline_id,
            post_id=post_id,
            story_id=story_id,
            now=now_iso,
        )
        return _result(
            normalized,
            status=PENDING,
            verdict=None,
            reason="recapture capture pending",
            evidence_capture_ids=evidence_ids,
            baseline_id=baseline_id,
            post_id=post_id,
            story_id=story_id,
            updated=updated,
        )
    if post_status == "failed":
        reason = f"recapture capture failed: {_text(post.get('capture_error'))}".strip()
        updated = await _persist_verdict(
            normalized,
            verdict=INCONCLUSIVE,
            reason=reason,
            evidence_capture_ids=evidence_ids,
            baseline_id=baseline_id,
            post_id=post_id,
            story_id=story_id,
            now=now_iso,
        )
        return _result(
            normalized,
            status=INCONCLUSIVE,
            verdict=INCONCLUSIVE,
            reason=reason,
            evidence_capture_ids=evidence_ids,
            baseline_id=baseline_id,
            post_id=post_id,
            story_id=story_id,
            updated=updated,
        )
    compare_fn = comparator or compare_capture_images
    try:
        compared = await compare_fn(baseline, post, normalized)
        if isinstance(compared, str):
            compared = parse_comparison_response(compared)
        elif not isinstance(compared, dict):
            compared = {
                "verdict": INCONCLUSIVE,
                "reason": "comparison returned no result",
            }
        verdict = _lower(compared.get("verdict"))
        if verdict not in VERDICTS:
            verdict = INCONCLUSIVE
        reason = _text(compared.get("reason"))[:300]
        extra_ids = [
            _text(value)
            for value in (compared.get("evidence_capture_ids") or [])
            if _text(value)
        ]
        evidence_ids = list(dict.fromkeys([*evidence_ids, *extra_ids]))
    except Exception as exc:  # noqa: BLE001
        verdict, reason = INCONCLUSIVE, f"comparison failed: {exc}"
    updated = await _persist_verdict(
        normalized,
        verdict=verdict,
        reason=reason,
        evidence_capture_ids=evidence_ids,
        baseline_id=baseline_id,
        post_id=post_id,
        story_id=story_id,
        now=now_iso,
    )
    return _result(
        normalized,
        status=verdict,
        verdict=verdict,
        reason=reason,
        evidence_capture_ids=evidence_ids,
        baseline_id=baseline_id,
        post_id=post_id,
        story_id=story_id,
        updated=updated,
    )


async def verify_story_completion(
    story_identifier: str,
    *,
    story: dict | None = None,
    profile: str | None = None,
    suggestions: list[dict] | None = None,
    **kwargs,
) -> dict:
    """Verify all UX suggestions created from a completed story."""
    identifier = _text(story_identifier)
    if not identifier:
        raise ValueError("story_identifier is required")
    resolved_profile = _lower(profile)
    if not resolved_profile and isinstance(story, dict):
        try:
            resolved_profile = validate_profile_if_present(story.get("labels")) or ""
        except ValueError:
            resolved_profile = ""
    items = (
        suggestions
        if isinstance(suggestions, list)
        else await po_status.list_suggestions(status=None)
    )
    results = []
    for suggestion in items:
        if not isinstance(suggestion, dict):
            continue
        if _lower(suggestion.get("created_identifier")) != identifier.casefold():
            continue
        if resolved_profile and _lower(suggestion.get("profile")) != resolved_profile:
            continue
        results.append(
            await verify_suggestion(
                suggestion,
                story_identifier=identifier,
                **kwargs,
            )
        )
    return {
        "story_id": identifier,
        "profile": resolved_profile,
        "suggestions": len(results),
        "verified": sum(item.get("status") == VERIFIED for item in results),
        "not_landed": sum(item.get("status") == NOT_LANDED for item in results),
        "inconclusive": sum(item.get("status") == INCONCLUSIVE for item in results),
        "pending": sum(item.get("status") == PENDING for item in results),
        "results": results,
    }


async def finalize_pending_verification(
    suggestion: dict,
    *,
    post_capture: dict | None = None,
    get_screenshot_fn=None,
    comparator=None,
    image_fetcher=None,
    vision_fn=None,
    now: datetime | str | None = None,
) -> dict | None:
    normalized = po_status.normalize_ux_suggestion(suggestion)
    if normalized["verification_status"] != PENDING:
        return None
    baseline_id = normalized["verification_baseline_capture_id"]
    post_id = normalized["verification_post_capture_id"]
    if not baseline_id or not post_id:
        return None
    fetcher = get_screenshot_fn or screenshot_client.get_screenshot
    try:
        baseline = await fetcher(baseline_id)
        post = (
            post_capture if isinstance(post_capture, dict) else await fetcher(post_id)
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("post-ship: pending verification lookup failed: %s", exc)
        return None
    if not isinstance(baseline, dict) or not isinstance(post, dict):
        return None
    post_status = _lower(post.get("capture_status"))
    if post_status in {"pending", "running"}:
        return _result(
            normalized,
            status=PENDING,
            verdict=None,
            reason="recapture capture pending",
            evidence_capture_ids=[baseline_id, post_id],
            baseline_id=baseline_id,
            post_id=post_id,
            story_id=normalized["verification_story_id"],
        )
    if post_status == "failed":
        verdict, reason = INCONCLUSIVE, "recapture capture failed"
    else:
        compare_fn = comparator or compare_capture_images
        try:
            compared = await compare_fn(baseline, post, normalized)
            if isinstance(compared, str):
                compared = parse_comparison_response(compared)
            verdict = _lower((compared or {}).get("verdict"))
            if verdict not in VERDICTS:
                verdict = INCONCLUSIVE
            reason = _text((compared or {}).get("reason"))[:300]
        except Exception as exc:  # noqa: BLE001
            verdict, reason = INCONCLUSIVE, f"comparison failed: {exc}"
    updated = await _persist_verdict(
        normalized,
        verdict=verdict,
        reason=reason,
        evidence_capture_ids=[baseline_id, post_id],
        baseline_id=baseline_id,
        post_id=post_id,
        story_id=normalized["verification_story_id"],
        now=_now(now),
    )
    return _result(
        normalized,
        status=verdict,
        verdict=verdict,
        reason=reason,
        evidence_capture_ids=[baseline_id, post_id],
        baseline_id=baseline_id,
        post_id=post_id,
        story_id=normalized["verification_story_id"],
        updated=updated,
    )


async def finalize_pending_verifications(
    post_capture_id: str,
    *,
    suggestions: list[dict] | None = None,
    post_capture: dict | None = None,
    **kwargs,
) -> dict:
    post_id = _text(post_capture_id)
    if not post_id:
        return {"post_capture_id": "", "finalized": 0, "results": []}
    items = (
        suggestions
        if isinstance(suggestions, list)
        else await po_status.list_suggestions(status=None)
    )
    results = []
    for suggestion in items:
        if not isinstance(suggestion, dict):
            continue
        normalized = po_status.normalize_ux_suggestion(suggestion)
        if normalized["verification_post_capture_id"] != post_id:
            continue
        result = await finalize_pending_verification(
            suggestion,
            post_capture=post_capture,
            **kwargs,
        )
        if result is not None:
            results.append(result)
    return {
        "post_capture_id": post_id,
        "finalized": sum(item.get("verdict") in VERDICTS for item in results),
        "results": results,
    }


async def capture_story_completion(
    identifier: str, *, story: dict | None = None, profile: str | None = None
) -> dict | None:
    """Fail-soft hook called when a story reaches Done."""
    try:
        resolved_profile = profile
        if not resolved_profile and isinstance(story, dict):
            try:
                resolved_profile = validate_profile_if_present(story.get("labels"))
            except ValueError:
                resolved_profile = None
        return await verify_story_completion(
            identifier, story=story, profile=resolved_profile
        )
    except Exception as exc:  # noqa: BLE001 - post-ship hook must never fail QA
        logger.warning("post-ship verification failed for %s: %s", identifier, exc)
        return None


trigger_story_verification = capture_story_completion


async def reconcile_pending_verifications(
    *,
    suggestions: list[dict] | None = None,
    get_screenshot_fn=None,
    comparator=None,
    image_fetcher=None,
    vision_fn=None,
    now: datetime | str | None = None,
) -> dict:
    """Daily reconciliation for pending verifications whose callback was missed."""
    items = (
        suggestions
        if isinstance(suggestions, list)
        else await po_status.list_suggestions(status=None)
    )
    results = []
    for suggestion in items:
        if not isinstance(suggestion, dict):
            continue
        normalized = po_status.normalize_ux_suggestion(suggestion)
        if normalized["verification_status"] != PENDING:
            continue
        if not normalized["verification_post_capture_id"]:
            continue
        result = await finalize_pending_verification(
            suggestion,
            get_screenshot_fn=get_screenshot_fn,
            comparator=comparator,
            image_fetcher=image_fetcher,
            vision_fn=vision_fn,
            now=now,
        )
        if result is not None:
            results.append(result)
    return {
        "checked": sum(
            po_status.normalize_ux_suggestion(item)["verification_status"] == PENDING
            for item in items
            if isinstance(item, dict)
        ),
        "finalized": sum(item.get("verdict") in VERDICTS for item in results),
        "results": results,
    }


async def capture_reconcile_pending() -> dict | None:
    """Fail-soft daily reconciliation hook."""
    try:
        return await reconcile_pending_verifications()
    except Exception as exc:  # noqa: BLE001
        logger.warning("post-ship pending reconciliation failed: %s", exc)
        return None


async def capture_finalize_pending(post_capture_id: str) -> dict | None:
    """Fail-soft hook called after a recaptured screenshot uploads."""
    try:
        return await asyncio.wait_for(
            finalize_pending_verifications(post_capture_id), 40.0
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "post-ship pending verification failed for %s: %s",
            post_capture_id,
            exc,
        )
        return None


verify_post_ship = verify_suggestion
verify_ux_suggestion = verify_suggestion
verify_suggestion_after_story = verify_suggestion
