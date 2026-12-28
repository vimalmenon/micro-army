#!/usr/bin/env python3
"""Auto-create improvement proposals from agent self-improvement reviews.

Reads recent daily digest suggestions from Clio and creates improvement proposals
via the Hestia improvements module. Deduplicates by checking if the same suggestion already exists.

Runs as a cron job after the daily digest (2 AM HKT).
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
from datetime import datetime, timedelta, timezone

from clio_client import query_items
from improvements import create_improvement, list_improvements
from improvement_models import ImprovementCreate

REVIEWS_APP = "agent-self-improvement-reviews"
logger = logging.getLogger(__name__)


def _suggestion_hash(agent_id: str, suggestion_text: str) -> str:
    """Generate a stable hash for deduplication."""
    content = f"{agent_id}:{suggestion_text}"
    return hashlib.sha256(content.encode()).hexdigest()[:16]


def _map_area_to_category(area: str) -> str:
    """Map suggestion area to improvement category."""
    mapping = {
        "prompt": "prompt-engineering",
        "skills": "skill-improvement",
        "data": "data-quality",
        "objectives": "process-improvement",
    }
    return mapping.get(area, "general-improvement")


def _map_area_to_priority(area: str, metrics: dict) -> str:
    """Map suggestion to priority based on area and metrics."""
    # High priority for critical issues
    if area == "data" and metrics.get("total_outcomes", 0) == 0:
        return "high"
    
    success_rate = metrics.get("success_rate")
    quality = metrics.get("outcome_quality")
    
    if area == "prompt" and success_rate is not None and success_rate < 0.5:
        return "high"
    if area == "skills" and quality is not None and quality < 0.3:
        return "high"
    
    # Medium priority for moderate issues
    if success_rate is not None and success_rate < 0.7:
        return "medium"
    if metrics.get("feedback_total", 0) == 0:
        return "medium"
    
    # Low priority for minor suggestions
    return "low"


def _build_improvement_from_suggestion(
    agent_id: str,
    suggestion: dict,
    metrics: dict,
    review_date: str,
) -> dict:
    """Build an improvement proposal from a suggestion."""
    area = suggestion.get("area", "general")
    suggestion_text = suggestion.get("suggestion", "")
    
    # Generate title from suggestion
    title = f"[{agent_id}] {suggestion_text[:80]}"
    if len(suggestion_text) > 80:
        title += "..."
    
    # Build description
    description = f"""## Suggestion from {agent_id}

**Area:** {area}
**Generated:** {review_date}

### Suggestion
{suggestion_text}

### Context
This suggestion was automatically generated from the daily self-improvement digest based on the agent's recent performance metrics and objectives review.
"""
    
    # Build acceptance criteria
    acceptance_criteria = f"""- [ ] Review the suggestion and assess feasibility
- [ ] Determine scope (admin, home, or vimalmenon)
- [ ] If approved, convert to epic/stories for implementation
- [ ] If rejected, document reasoning for future reference
"""
    
    # Build evidence
    evidence = f"""**Agent:** {agent_id}
**Review Date:** {review_date}
**Performance Metrics:**
- Total outcomes: {metrics.get('total_outcomes', 0)}
- Success rate: {metrics.get('success_rate', 'N/A')}
- Outcome quality: {metrics.get('outcome_quality', 'N/A')}
- Feedback total: {metrics.get('feedback_total', 0)}

**Source:** Daily self-improvement digest (agent-self-improvement-reviews)
"""
    
    return {
        "title": title,
        "description": description,
        "acceptance_criteria": acceptance_criteria,
        "priority": _map_area_to_priority(area, metrics),
        "category": _map_area_to_category(area),
        "scope": "admin",  # Default to admin; user can change during approval
        "evidence": evidence,
        "proposer": agent_id,
    }


async def _check_duplicate(improvement_data: dict) -> bool:
    """Check if a similar improvement already exists."""
    try:
        # Check by title (first 50 chars)
        title_prefix = improvement_data["title"][:50]
        items, _ = await list_improvements(limit=10)
        
        # Check if any existing improvement has similar title and proposer
        for item in items:
            if (
                item.proposer == improvement_data["proposer"]
                and title_prefix in item.title
            ):
                return True
        return False
    except Exception as exc:
        logger.warning("Failed to check for duplicates: %s", exc)
        return False


async def _create_improvement(improvement_data: dict) -> dict | None:
    """Create an improvement via the improvements module."""
    try:
        data = ImprovementCreate(**improvement_data)
        result = await create_improvement(data)
        return {"id": result.id, "title": result.title}
    except Exception as exc:
        logger.error("Failed to create improvement: %s", exc)
        return None


async def process_recent_reviews(hours_back: int = 24, agents: list[str] | None = None) -> dict:
    """Process recent agent reviews and create improvement proposals."""
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours_back)
    
    # Query recent reviews from Clio
    try:
        reviews = await query_items(
            REVIEWS_APP,
        )
    except Exception as exc:
        logger.error("Failed to query reviews: %s", exc)
        return {"error": str(exc), "created": 0, "skipped": 0}
    
    created = 0
    skipped = 0
    errors = 0
    
    for review in reviews:
        # Filter by date
        review_date = review.get("updated_at", "")
        if review_date:
            try:
                review_dt = datetime.fromisoformat(review_date.replace("Z", "+00:00"))
                if review_dt < cutoff:
                    continue
            except Exception:
                continue
        
        agent_id = review.get("agent_id", "unknown")
        
        # Filter by agents if specified
        if agents and agent_id not in agents:
            continue
        
        suggestions = review.get("suggestions", [])
        metrics = review.get("performance_metrics", {})
        
        for suggestion in suggestions:
            # Build improvement proposal
            improvement = _build_improvement_from_suggestion(
                agent_id, suggestion, metrics, review_date
            )
            
            # Check for duplicates
            if await _check_duplicate(improvement):
                skipped += 1
                continue
            
            # Create improvement
            result = await _create_improvement(improvement)
            if result:
                created += 1
                logger.info(
                    "Created improvement %s for %s",
                    result.get("id"),
                    agent_id,
                )
            else:
                errors += 1
    
    return {
        "created": created,
        "skipped": skipped,
        "errors": errors,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


async def main():
    """Main entry point for cron job."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    
    logger.info("Starting auto-improvement proposal creation")
    result = await process_recent_reviews(hours_back=24)
    logger.info("Completed: %s", result)
    return result


if __name__ == "__main__":
    asyncio.run(main())
