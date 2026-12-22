"""Apollo service change and decomposition advisor."""

import json
import logging
import uuid
from datetime import datetime, timezone

import pythia_client
from agent_lessons import inject_lessons
from athena_client import get_article
from clio_client import get_item, put_item, query_items
from fail_soft import fail_soft, fail_soft_call

logger = logging.getLogger(__name__)

PROPOSALS_APP = "service-proposals"
ADVISOR_AGENT_ID = "service-advisor"
DECOMPOSITION_APP = "decomposition-reports"

K8S_CHECKLIST = (
    "resource requests/limits set; liveness+readiness+startup probes; "
    "HPA/replicas; PodDisruptionBudget; securityContext "
    "(non-root, readOnlyRootFilesystem); NetworkPolicy; config/secret hygiene; "
    "single-responsibility per service; stateless pods with externalized state "
    "(Clio/DynamoDB); independent deployability; bounded context / data ownership"
)

DECOMPOSITION_PRINCIPLES = (
    "single responsibility, bounded context, independent scaling & deploy, "
    "data-per-service, reduce chatty coupling, avoid shared database, "
    "avoid god-service (Sam Newman decomposition patterns, 12-factor)"
)


@fail_soft(
    default="",
    logger=logger,
    message="could not load homelab topology",
    level=logging.WARNING,
)
async def _wiki_headings() -> str:
    """Return the cluster topology article content, failing softly."""
    article = await get_article("homelab-topology")
    return (article.get("content") or "")[:3000]


@fail_soft(
    default=[],
    logger=logger,
    message="malformed model output discarded",
    level=logging.WARNING,
)
def _parse_json_array(raw) -> list[dict]:
    """Parse a JSON array from model output."""
    candidate = str(raw).strip()
    if candidate.startswith("```"):
        lines = candidate.splitlines()
        if lines and lines[0].strip().startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        candidate = "\n".join(lines).strip()

    parsed = json.loads(candidate)
    return [item for item in parsed if isinstance(item, dict)]


@fail_soft(
    default={},
    logger=logger,
    message="malformed model output discarded",
    level=logging.WARNING,
)
def _parse_json_object(raw) -> dict:
    """Parse a JSON object from model output."""
    candidate = str(raw).strip()
    if candidate.startswith("```"):
        lines = candidate.splitlines()
        if lines and lines[0].strip().startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        candidate = "\n".join(lines).strip()

    parsed = json.loads(candidate)
    return parsed if isinstance(parsed, dict) else {}


async def propose_service_changes(service: str, focus: str = "") -> list[dict]:
    """Propose read-only code and Kubernetes change sets for a service."""
    topology = await _wiki_headings()
    focus_text = f"\nAdditional focus:\n{focus}" if focus else ""
    prompt = (
        "You are Apollo. Given the service name and the cluster/service topology, "
        "propose concrete CHANGE SETS for this microservice and its Kubernetes "
        "manifests. Honor these best practices: "
        f"{K8S_CHECKLIST}.\n\n"
        f"Service name: {service}\n"
        f"Cluster/service topology:\n{topology or '(unavailable)'}"
        f"{focus_text}\n\n"
        "Return a STRICT JSON array; each item keys: "
        '{"title": str, "target_service": str, "kind": one of ["code","k8s"], '
        '"files": [str], "change_summary": str (precise edit description), '
        "\"diff_sketch\": str (optional unified-diff-like sketch or ''), "
        '"rationale": str, "risk": "low|medium|high", "effort": "S|M|L", '
        '"test_plan": str}. '
        "Ground files in real paths (micro-army/services/<svc>/... for code; "
        "homelab-army/services/<svc>/... for k8s). Return only the JSON array."
    )
    system = await inject_lessons(
        ADVISOR_AGENT_ID,
        "You are Apollo, a precise microservice and Kubernetes architecture "
        "advisor. Return only strict JSON.",
    )
    raw = await pythia_client.generate_text(prompt, system=system)

    proposals = []
    for proposal in _parse_json_array(raw):
        files = proposal.get("files")
        if isinstance(files, list):
            files = [str(path) for path in files]
        elif files:
            files = [str(files)]
        else:
            files = []

        item = {
            "id": f"sp-{uuid.uuid4().hex[:12]}",
            "title": str(proposal.get("title") or ""),
            "target_service": service,
            "kind": str(proposal.get("kind") or "k8s"),
            "files": files,
            "change_summary": str(proposal.get("change_summary") or ""),
            "diff_sketch": str(proposal.get("diff_sketch") or ""),
            "rationale": str(proposal.get("rationale") or ""),
            "risk": str(proposal.get("risk") or "medium"),
            "effort": str(proposal.get("effort") or "M"),
            "test_plan": str(proposal.get("test_plan") or ""),
            "status": "pending",
            "created_at": datetime.now(timezone.utc).isoformat(),
        }

        await fail_soft_call(
            put_item,
            PROPOSALS_APP,
            item["id"],
            default=None,
            logger=logger,
            message=f"could not store service proposal {item['id']}",
            level=logging.WARNING,
            **item,
        )
        proposals.append(item)

    return proposals


async def suggest_decomposition() -> dict:
    """Suggest read-only microservice decomposition candidates."""
    topology = await _wiki_headings()
    prompt = (
        "Analyse the cluster/service topology and propose which functionality "
        "should be extracted into NEW microservices (or merged). Use these "
        f"principles: {DECOMPOSITION_PRINCIPLES}.\n\n"
        f"Cluster/service topology:\n{topology or '(unavailable)'}\n\n"
        "Return a STRICT JSON object "
        '{"summary": str, "candidates": [ {"name": str, "split_from": str, '
        '"why": str, "principle": str, "effort": "S|M|L", '
        '"migration_sketch": str, "risk": "low|medium|high"} ], '
        '"anti_patterns": [ {"service": str, "issue": str, '
        '"recommendation": str} ]}. '
        "Ground in the topology. Return only the JSON object."
    )
    system = await inject_lessons(
        ADVISOR_AGENT_ID,
        "You are Apollo, a microservice decomposition advisor using Sam Newman "
        "decomposition patterns and 12-factor. Return only strict JSON.",
    )
    raw = await pythia_client.generate_text(prompt, system=system)
    parsed = _parse_json_object(raw)

    candidates = []
    for candidate in parsed.get("candidates") or []:
        if not isinstance(candidate, dict):
            continue
        candidates.append(
            {
                "name": str(candidate.get("name") or ""),
                "split_from": str(candidate.get("split_from") or ""),
                "why": str(candidate.get("why") or ""),
                "principle": str(candidate.get("principle") or ""),
                "effort": str(candidate.get("effort") or "M"),
                "migration_sketch": str(candidate.get("migration_sketch") or ""),
                "risk": str(candidate.get("risk") or "medium"),
            }
        )

    anti_patterns = []
    for anti_pattern in parsed.get("anti_patterns") or []:
        if not isinstance(anti_pattern, dict):
            continue
        anti_patterns.append(
            {
                "service": str(anti_pattern.get("service") or ""),
                "issue": str(anti_pattern.get("issue") or ""),
                "recommendation": str(anti_pattern.get("recommendation") or ""),
            }
        )

    report = {
        "id": f"dc-{uuid.uuid4().hex[:12]}",
        "summary": str(parsed.get("summary") or ""),
        "candidates": candidates,
        "anti_patterns": anti_patterns,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "status": "pending",
    }

    await fail_soft_call(
        put_item,
        DECOMPOSITION_APP,
        report["id"],
        default=None,
        logger=logger,
        message=f"could not store decomposition report {report['id']}",
        level=logging.WARNING,
        **{key: value for key, value in report.items() if key not in {"id", "app"}},
    )

    return report


async def list_service_proposals(status: str | None = None) -> list[dict]:
    """List persisted service proposals, optionally filtered by status."""
    items = await query_items(PROPOSALS_APP)
    proposals = [
        {
            "id": item.get("id"),
            **{key: value for key, value in item.items() if key not in {"app", "id"}},
        }
        for item in items
    ]
    if status is not None:
        proposals = [item for item in proposals if item.get("status") == status]
    return proposals


async def accept_service_proposal(proposal_id: str) -> dict:
    """Create a Linear story for a proposal and mark it accepted."""
    item = await get_item(PROPOSALS_APP, proposal_id)
    if item is None:
        raise ValueError("proposal not found")

    files = item.get("files") or []
    description = (
        f"{item.get('change_summary') or ''}\n\n"
        f"{item.get('rationale') or ''}\n\n"
        "Proposed by Apollo (service advisor): "
        f"{', '.join(str(path) for path in files)}"
    )

    from po import create_story

    created = await create_story(item.get("title") or "", description, 3)
    updated = {
        **item,
        "status": "accepted",
        "created_identifier": created.get("identifier"),
    }
    await put_item(
        PROPOSALS_APP,
        proposal_id,
        **{key: value for key, value in updated.items() if key not in {"app", "id"}},
    )

    return {
        "identifier": created.get("identifier"),
        "url": created.get("url"),
        "proposal_id": proposal_id,
    }


async def dismiss_service_proposal(proposal_id: str) -> dict:
    """Mark a persisted service proposal as dismissed."""
    item = await get_item(PROPOSALS_APP, proposal_id)
    if item is None:
        raise ValueError("proposal not found")

    updated = {**item, "status": "dismissed"}
    await put_item(
        PROPOSALS_APP,
        proposal_id,
        **{key: value for key, value in updated.items() if key not in {"app", "id"}},
    )
    return {"proposal_id": proposal_id, "status": "dismissed"}


async def list_decomposition_reports() -> list[dict]:
    """List decomposition reports, newest first."""
    items = await query_items(DECOMPOSITION_APP)
    reports = [
        {
            "id": item.get("id"),
            **{key: value for key, value in item.items() if key not in {"app", "id"}},
        }
        for item in items
    ]
    return sorted(
        reports,
        key=lambda item: str(item.get("created_at") or ""),
        reverse=True,
    )


async def accept_decomposition_candidate(report_id: str, candidate_index: int) -> dict:
    """Create a Linear story from one decomposition candidate and stamp the report."""
    report = await get_item(DECOMPOSITION_APP, report_id)
    if report is None:
        raise ValueError("decomposition report not found")

    candidates = report.get("candidates") or []
    if candidate_index < 0 or candidate_index >= len(candidates):
        raise ValueError("candidate index out of range")

    candidate = candidates[candidate_index]
    name = candidate.get("name") or "Untitled service"
    split_from = candidate.get("split_from") or ""
    title = f"Extract {name} microservice" + (
        f" (from {split_from})" if split_from else ""
    )

    description = (
        f"{candidate.get('why') or ''}\n\n"
        f"Principle: {candidate.get('principle') or 'n/a'}\n"
        f"Effort: {candidate.get('effort') or 'M'} · Risk: "
        f"{candidate.get('risk') or 'medium'}\n\n"
        f"Migration sketch:\n{candidate.get('migration_sketch') or ''}\n\n"
        "Proposed by Apollo (decomposition advisor)."
    )

    from po import create_story

    created = await create_story(title, description, 3)

    created_map = dict(report.get("created_stories") or {})
    created_map[str(candidate_index)] = created.get("identifier") or ""
    updated = {
        **report,
        "created_stories": created_map,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    await put_item(
        DECOMPOSITION_APP,
        report_id,
        **{key: value for key, value in updated.items() if key not in {"app", "id"}},
    )

    return {
        "identifier": created.get("identifier"),
        "url": created.get("url"),
        "report_id": report_id,
        "candidate_index": candidate_index,
    }
