"""
Hestia — admin backend microservice.

Goddess of the hearth, home, and central order.
Provides admin read/update endpoints for messages (from Clio) and leads (from Pythia),
decoupling the Helios admin dashboard from Angelos and Pythia.
"""

import hmac
import logging
import os
from contextlib import asynccontextmanager
from datetime import date, datetime, timezone
from typing import Any
from urllib.parse import quote as url_quote

import clio_client
import httpx
import mnemosyne_client
import po
import post_ship_verification
import retro
from actions import execute_action, list_action_log, log_action
from activity import query_activity
from admin_routes import router as admin_router
from agent_lessons import (
    SCOPE_SHARED,
    AgentLessonNotFoundError,
    add_lesson,
    demote_lesson,
    get_lesson_kill_switch,
    lessons_precedence,
    list_lessons,
    promote_lesson,
    retire_lesson,
    set_lesson_kill_switch,
)
from agent_lessons_digest import (
    DEFAULT_DIGEST_LESSONS,
    LessonSetNotFoundError,
    digest_lessons_for_agent,
    list_lesson_sets,
    rollback_lessons,
    run_lessons_digests,
)
from agent_lessons_models import (
    AgentLesson,
    AgentLessonAddRequest,
    AgentLessonDemoteRequest,
    AgentLessonListResponse,
    AgentLessonPrecedenceResponse,
    AgentLessonPromoteRequest,
    AgentLessonRollbackRequest,
    AgentLessonsDigestRunRequest,
    AgentSelfImprovementDailyRequest,
    LessonKillSwitchRequest,
    LessonKillSwitchResponse,
)
from agent_objectives import AgentNotFoundError as AgentObjectiveAgentNotFoundError
from agent_objectives import UnknownProfileError as AgentObjectiveUnknownProfileError
from agent_improvement_trends import build_improvement_trends
from agent_objectives import get_effective_objectives
from agent_objectives import refresh_objectives as refresh_agent_objectives
from agent_objectives import set_objectives as set_agent_objectives
from agent_objective_inheritance import (
    get_objectives_with_inheritance,
    set_objective_inheritance,
)
from agent_objectives_models import (
    AgentObjectivesInheritanceRequest,
    AgentObjectivesRefreshRequest,
    AgentObjectivesResponse,
    AgentObjectivesSetRequest,
)
from agent_outcome_models import AgentOutcomeListResponse
from agent_outcomes import list_outcomes
from agent_performance import (
    build_agent_performance,
    build_performance_summary,
    list_performance_events,
    record_performance_event,
)
from agent_performance_models import (
    AgentPerformanceListResponse,
    AgentPerformanceMetrics,
    PerformanceEventListResponse,
    PerformanceEventRequest,
    PerformanceEventResponse,
)
from agent_self_improvement import (
    build_agent_summary,
    check_agent_self_improvement_and_notify,
)
from agent_self_improvement_daily import run_daily_self_improvement
from agent_hierarchy import (
    get_agent_ancestors,
    get_agent_children,
    get_agent_descendants,
    get_hierarchy_summary,
    get_hierarchy_tree,
    get_inherited_requirements,
)
from agent_registry import (
    AgentRegistryRecord,
    delete_agent_record,
    get_agent_record,
    list_agent_records,
    migrate_existing_agents,
    save_agent_record,
    seed_default_registry,
)
from agent_skills import AgentNotFoundError as AgentSkillAgentNotFoundError
from agent_skills import SkillNotFoundError as AgentSkillNotFoundError
from agent_skills import add_skill as add_agent_skill
from agent_skills import (
    get_agent_skill_summary,
    get_skill_kill_switch,
    list_effective_prompt_snapshots,
)
from agent_skills import list_skills as list_agent_skills
from agent_skills import resolve_skills as resolve_agent_skills
from agent_skills import retire_skill as retire_agent_skill
from agent_skills import set_skill_kill_switch
from agent_skills import update_skill as update_agent_skill
from agent_skills_models import (
    AgentSkill,
    AgentSkillAddRequest,
    AgentSkillListResponse,
    AgentSkillSummary,
    AgentSkillSummaryItem,
    AgentSkillUpdateRequest,
    EffectivePromptSnapshot,
    EffectivePromptSnapshotListResponse,
    ResolvedSkillsResponse,
    SkillKillSwitchRequest,
    SkillKillSwitchResponse,
)
from alert_center import acknowledge, get_alerts, mute, snooze
from alert_routing import get_all_routing, update_routing
from analytics_models import AnalyticsResponse
from athena_client import UpstreamError
from auth.cognito import CognitoClaims
from auth.dependencies import (
    require_admin,
    require_admin_or_internal,
    require_admin_strict,
    require_internal,
)
from backlog_cleanup import run_cleanup
from backup_routes import router as backup_router
from backup_status import get_backup_status
from capture_suggestions import generate_capture_suggestions, get_capture_suggestions
from cluster_nodes import get_cluster_nodes
from cluster_schedules import list_cluster_cronjobs
from code_sweep import run_sweep
from qa_feature_scanner import run_qa_feature_scan
from config import settings
from daily_digest import get_config, get_latest, run_digest, set_config
from delivery_outcomes import capture_pr_outcomes
from designer_agent import run_designer_review
from event_schema import EventIngestRequest, EventIngestResponse
from events_client import push_events
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse, Response
from feature_catalog import build_feature_catalog, upsert_feature_catalog_entry
from feature_classifier import (
    classify_backlog,
    feature_stories,
    list_story_features,
    rollup_story_features,
)
from focus_areas import (
    activate_focus_area,
    add_focus_area,
    clear_active_focus,
    delete_focus_area,
    derive_profile_focus,
    list_focus_areas,
    migrate_focus_store,
)
from grooming import (
    child_description,
    format_clarification_comment,
    run_grooming_pass,
    run_split_pass,
    split_preview_mode,
)
from grooming_models import (
    GroomingPassResponse,
    GroomingStatusResponse,
    SplitPassResponse,
)
from grooming_status_store import build_grooming_status
from health_alerts import check_self_health_and_notify
from health_probe_runner import (
    snapshot_probe_results,
    start_probe_runner,
    stop_probe_runner,
)
from horae_client import (
    HoraeValidationError,
    dispatch_job,
    get_job,
    list_jobs,
    preview_cron,
    set_enabled,
    update_job,
)
from integration_routes import router as integration_router
from issue_client import (
    add_comment,
    create_issue,
    delete_issue,
    get_backlog,
    update_state,
)
from linear_importer import run_import_and_verify
from log_explorer import search_logs
from loki_client import list_app_labels
from metrics_dashboard import build_analytics, get_service_metrics
from models import (
    AnswerPayload,
    AnswerRequest,
    BlockedQuestionsRequest,
    HealthResponse,
    MessageDeleteResponse,
    MessageDetail,
    MessageListResponse,
    MessageUpdateResponse,
    PortfolioResponse,
    ScheduleEnableRequest,
    SchedulePreviewRequest,
    SchedulePreviewResponse,
    ScheduleUpdateRequest,
)
from openapi_aggregation import AGGREGATED_MARKER, build_aggregated_openapi
from oracle import (
    answer_question,
    apply_proposal,
    ask_question,
    delete_guideline,
    digest_po_updates,
    flag_decision,
    focus_chat,
    gap_report,
    get_guideline,
    get_knowledge,
    get_knowledge_context,
    list_decisions,
    list_guidelines,
    list_proposals,
    list_questions,
    oracle_focus,
    propose_improvements,
    query_oracle,
    run_parameter_review,
    upsert_guideline,
)
from oracle_parameters import (
    RISK_APPETITE_VALUES,
    get_parameters,
)
from oracle_parameters import list_versions as list_parameter_versions
from oracle_parameters import rollback_parameter, seed_parameters, set_parameter
from oracle_scope import (
    ScopeVersionConflict,
    diff_versions,
    get_scope,
    get_version,
    list_versions,
    patch_scope,
    rollback_scope,
    seed_profile_scopes,
    set_scope,
)
from po import record_state_attribution
from portfolio import get_portfolio
from profile_guardrail_models import (
    AgentRunAuditListResponse,
    ProfileGuardrailReport,
)
from profile_guardrails import build_guardrail_report, list_run_audits
from profile_progress import build_profile_progress
from profile_progress_chat import (
    UnknownProfileError,
    generate_and_record_profile_progress_feed,
    get_profile_progress_answer,
    list_profile_progress_feeds,
)
from pydantic import AliasChoices, BaseModel, ConfigDict, Field
from qa_wiki import seed_qa_wiki_articles
from rag_proxy import router as rag_proxy_router
from release_notes import get_release_notes
from scope_allocation import compute_quota, select_creation_profile
from scope_allocation_apply import apply_proposal as apply_allocation_proposal
from scope_allocation_job import list_proposals as list_allocation_proposals
from scope_allocation_job import reject_proposal as reject_allocation_proposal
from scope_allocation_job import run_proposal_job as run_allocation_proposal_job
from scope_approval import ScopeDriftError, approve_simulation, reject_simulation
from scope_audit import list_audit_events, record_parameter_change
from scope_change_duplicates import (
    DuplicateFlagConflictError,
    DuplicateFlagNotFoundError,
    resolve_duplicate_flag,
)
from scope_change_intake import (
    IntakeApprovalError,
    IntakeSignOffRequiredError,
    ReviewerNotAssignedError,
    apply_scope_change_intake,
    approve_scope_change_intake,
    assign_reviewers,
    create_scope_change_intake,
    get_scope_change_intake_request,
    list_scope_change_intake_requests,
    reject_scope_change_intake,
    transition_scope_change_intake,
)
from scope_change_lifecycle import (
    ReviewerRequiredError,
    TransitionConflictError,
    list_decision_records,
    transition_change_request,
)
from scope_change_models import (
    ScopeChangeDuplicateResolutionRequest,
    ScopeChangeDuplicateResolutionResponse,
    ScopeChangeStoriesCreateRequest,
    ScopeChangeStoryConversionResponse,
    ScopeChangeTransitionRequest,
    ScopeChangeTransitionResponse,
    ScopeDecisionListResponse,
    ScopeDecisionRecord,
)
from scope_change_request import (
    approve_change_request,
    create_change_request,
    get_change_request,
    list_change_requests,
    preview_change_request_impact,
    reject_change_request,
)
from scope_change_stories import (
    ScopeChangeNotApprovedError,
    create_stories_for_change_request,
)
from scope_drift import run_profile_drift_check, run_scope_drift_check
from dependency_map_drift import run_dependency_map_drift_check
from scope_events import list_scope_change_events
from scope_events_models import ScopeChangeEvent, ScopeChangeEventListResponse
from scope_profile_health import run_profile_health_check
from scope_profile_schema import (
    SCOPE_PROFILE_SCHEMA,
    SCOPE_PROFILE_SCHEMA_VERSION,
    ProfileValidationError,
)
from scope_profiles import (
    DEFAULT_ALLOCATIONS,
    ActivationConfirmationRequired,
    ProfileVersionConflict,
    UnknownScopeProfileError,
    activate_profile,
    clone_profile,
    create_profile,
    delete_profile,
    get_active_profile,
    get_active_story_profile,
    get_allocations,
    get_profile,
    list_profiles,
    preview_profile_activation,
    seed_scope_profiles,
    update_profile,
)
from scope_simulation import apply_simulation, get_simulation, simulate_scope_change
from scope_timeline import build_profile_timeline
from scope_validation import ScopeConflictError
from screenshot_client import (
    add_screenshot,
    delete_screenshot,
    get_screenshot,
    get_screenshot_image,
    get_viewport_coverage,
    list_screenshots,
)
from secrets_routes import router as secrets_router
from self_health import get_self_health
from service_health import ServiceStatus, check_all_services
from service_history import get_service_history
from site_review import SiteFetchError, UnsupportedSiteError
from site_suggestions import (
    SiteSuggestionRunRequest,
    SuggestionNotFoundError,
    create_story_from_suggestion,
    dismiss_suggestion,
    list_site_suggestions,
    run_site_review,
)
from qa_gap_models import (
    QaGap,
    QaGapListResponse,
    QaGapScanResponse,
    QaGapTriageRequest,
)
from qa_gaps import (
    QaGapNotFoundError,
    QaGapValidationError,
    get_gap as get_qa_gap,
    list_gaps as list_qa_gaps,
    run_gap_scan as run_qa_gap_scan,
    triage_gap as triage_qa_gap,
)
from qa_gaps_issues import (
    QAGapCreateRequest,
    QAGapListResponse,
    QAGapResponse,
    QAGapUpdateRequest,
    create_qa_gap as create_issues_qa_gap,
    delete_qa_gap as delete_issues_qa_gap,
    get_qa_gap as get_issues_qa_gap,
    get_qa_gap_categories,
    list_qa_gaps as list_issues_qa_gaps,
    update_qa_gap as update_issues_qa_gap,
)
from sophia_models import (
    ActionRunRequest,
    ActivityEventItem,
    ActivityEventUser,
    ActivityQueryResponse,
    AlertActionRequest,
    AlertRoutingUpdateRequest,
    AllocationProposal,
    AllocationProposalListResponse,
    CaptureSuggestionsRequest,
    CaptureSuggestionsResponse,
    DesignerReviewRunRequest,
    DesignerReviewRunResponse,
    DesignSuggestion,
    DesignSuggestResponse,
    DigestConfigRequest,
    DigestLatestResponse,
    FeatureCatalogEntry,
    FeatureCatalogListResponse,
    FeatureCatalogUpsertRequest,
    FocusAreaActivateRequest,
    FocusAreaAddRequest,
    FocusAreaClearRequest,
    FocusAreaDeleteRequest,
    FocusAreaDeriveRequest,
    FocusAreasResponse,
    GapItem,
    GapReportResponse,
    Guideline,
    GuidelineListResponse,
    GuidelineUpsertRequest,
    LogQueryRequest,
    OracleAnswerRequest,
    OracleDecision,
    OracleDecisionResponse,
    OracleDigestResponse,
    OracleFocusChatRequest,
    OracleFocusChatResponse,
    OracleFocusResponse,
    OracleKnowledgeResponse,
    OracleParameter,
    OracleParameterListResponse,
    OracleParameterReviewResponse,
    OracleParameterRollbackRequest,
    OracleParameterUpdate,
    OracleParameterVersion,
    OracleParameterVersionListResponse,
    OracleQueryRequest,
    OracleQuestion,
    OracleQuestionListResponse,
    OracleQuestionRequest,
    OracleScope,
    OracleScopeDiff,
    OracleScopePatchRequest,
    OracleScopeRollbackRequest,
    OracleScopeUpdateRequest,
    OracleScopeVersion,
    OracleScopeVersionListResponse,
    ProfileProgressQuestion,
    ProfileProgressResponse,
    Proposal,
    ProposalListResponse,
    ScopeAllocations,
    ScopeApprovalRequest,
    ScopeAuditEvent,
    ScopeAuditEventListResponse,
    ScopeChangeIntakeApplyRequest,
    ScopeChangeIntakeAssignReviewersRequest,
    ScopeChangeIntakeCreate,
    ScopeChangeIntakeListResponse,
    ScopeChangeIntakeRequest,
    ScopeChangeIntakeReviewRequest,
    ScopeChangeIntakeTransitionRequest,
    ScopeChangeRequest,
    ScopeChangeRequestCreate,
    ScopeChangeRequestListResponse,
    ScopeChangeRequestReview,
    ScopeConflict,
    ScopeDriftDormantFeature,
    ScopeDriftResponse,
    ScopeDriftStory,
    ScopeImpactPreview,
    ScopeProfile,
    ScopeProfileActivateRequest,
    ScopeProfileActivateResponse,
    ScopeProfileActivationConfirmation,
    ScopeProfileActivationPreview,
    ScopeProfileCloneRequest,
    ScopeProfileCreate,
    ScopeProfileDrift,
    ScopeProfileDriftResponse,
    ScopeProfileHealthResponse,
    ScopeProfileListResponse,
    ScopeProfileSchemaResponse,
    ScopeProfileTimelineResponse,
    ScopeProfileUpdate,
    ScopeProfileValidationDetail,
    ScopeQuotaResponse,
    ScopeRejectRequest,
    ScopeValidationError,
    ScreenshotListResponse,
    ScreenshotRecord,
    ScreenshotUploadRequest,
    SimulationApplyRequest,
    SimulationRequest,
    SimulationResult,
    StoryAttributionRequest,
    StoryAttributionResponse,
    StoryFeatureClassifyRequest,
    StoryFeatureClassifyResponse,
    StoryFeatureRollupResponse,
    StoryFeaturesResponse,
    StoryFeatureStoriesResponse,
    StoryFeatureStory,
    TelemetryCountsResponse,
    TelemetryEventRequest,
    TelemetryRecordResponse,
    UnifiedSearchRequest,
    ViewportCoverageResponse,
)
from sophia_routes import router as sophia_router
from starlette.middleware.gzip import GZipMiddleware
from story_template_routes import router as story_templates_router
from suggest_snapshot import refresh_in_progress_snapshot, refresh_snapshots
from telemetry import get_telemetry, record_event
from unified_search import search_all
from upstreams import load_upstreams
from ux_guardrails import (
    build_ux_summary,
    check_ux_guardrails_and_notify,
    list_ux_review_audits,
)
from ux_story_generator import run_ux_story_generation
from ux_story_generator_models import UxStoryGeneratorResponse

from shared.correlation import CorrelationIdMiddleware, correlation_headers
from shared.log_config import setup_logging
from shared.metrics import MetricsMiddleware, metrics_handler
from shared.profiles import profile_label, profile_labels
from shared.qa_evidence import (
    QAResult,
    is_http_url,
    tally_qa_results,
)

setup_logging("hestia")
logger = logging.getLogger(__name__)

# DynamoDB partition key for contact submissions (same as Angelos)
APP_PARTITION = "CA#ContactSubmission"

WEIGHT_CHECK_REMINDER_TEXT = (
    "⚖️ <b>Weekly weight check reminder</b>\nPlease log this week's weight."
)

KOKORO_MEDIA_TYPES = {
    "mp3": "audio/mpeg",
    "wav": "audio/wav",
    "opus": "audio/ogg",
    "ogg": "audio/ogg",
    "flac": "audio/flac",
    "pcm": "audio/wav",
}


class KokoroSpeechRequest(BaseModel):
    input: str | None = None
    text: str | None = None
    model: str = "kokoro"
    voice: str = "af_heart"
    response_format: str = "mp3"


async def synthesize_kokoro_speech(
    text: str,
    *,
    voice: str = "af_heart",
    response_format: str = "mp3",
    model: str = "kokoro",
    timeout: float = 30.0,
) -> bytes | None:
    """Return Kokoro speech audio bytes, or None if synthesis fails."""
    url = f"{settings.kokoro_svc_url.rstrip('/')}/v1/audio/speech"
    payload = {
        "model": model,
        "input": text,
        "voice": voice,
        "response_format": response_format,
    }
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(url, json=payload, headers=correlation_headers())
        if resp.status_code != 200:
            logger.error(
                "Kokoro speech returned %s: %s",
                resp.status_code,
                getattr(resp, "text", "")[:200],
            )
            return None
        logger.info("Kokoro speech synthesized: %d bytes", len(resp.content))
        return resp.content
    except Exception as exc:
        logger.error("Kokoro speech failed: %s", exc)
        return None


kokoro_speech = synthesize_kokoro_speech
request_kokoro_speech = synthesize_kokoro_speech
build_kokoro_speech_client = synthesize_kokoro_speech


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Starting hestia...")
    app.state.upstreams = load_upstreams()
    await start_probe_runner()
    try:
        await seed_scope_profiles()
    except Exception as exc:  # fail-soft: hestia must boot even if Clio is down
        logger.warning("scope profile seeding failed: %s", exc)
    try:
        await seed_profile_scopes()
    except Exception as exc:
        logger.warning("oracle profile scope seeding failed: %s", exc)
    try:
        await migrate_focus_store()
    except Exception as exc:
        logger.warning("focus store migration failed: %s", exc)
    try:
        await seed_parameters()
    except Exception as exc:
        logger.warning("oracle parameter seeding failed: %s", exc)
    if settings.agent_registry_migrate_on_startup:
        try:
            migration = await migrate_existing_agents()
            logger.info(
                "agent registry migration: migrated=%d skipped=%d failed=%d",
                len(migration.get("migrated", [])),
                len(migration.get("skipped", [])),
                len(migration.get("failed", [])),
            )
        except Exception as exc:  # fail-soft: hestia must boot even if Clio is down
            logger.warning("agent registry migration failed: %s", exc)
    try:
        await seed_qa_wiki_articles()
    except Exception as exc:  # fail-soft: hestia boots even if Clio is down
        logger.warning("qa wiki seeding failed: %s", exc)
    yield
    await stop_probe_runner()
    logger.info("Shutting down hestia...")


app = FastAPI(
    title="hestia",
    description="Admin backend, RAG, product-owner, content, and anomaly APIs",
    version="1.0.0",
    lifespan=lifespan,
)

# ─── CORS (Helios admin dashboard only) ──────────
# The admin ingress serves the same UI on admin.completeautomate.com and
# admin.homelab.local, and answers BOTH http and https on both hosts (no
# TLS redirect). A browser on any of those four origins must be accepted,
# so match the set rather than enumerating, anchored so nothing else slips in.
# Origin was the whole bug: a disallowed origin gets a response with no
# Access-Control-Allow-Origin header, the browser discards it, and the
# portfolio/messages/leads pages render empty with no visible error.
app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"^https?://(admin|hestia)\.(completeautomate\.com|homelab\.local)$",
    allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization", "X-API-Key", "X-Correlation-ID"],
    expose_headers=["X-Correlation-ID", "X-Request-ID"],
    max_age=600,
)

app.add_middleware(GZipMiddleware, minimum_size=1000)

# ─── Prometheus metrics ─────────────────────────
app.add_middleware(MetricsMiddleware)
app.add_middleware(CorrelationIdMiddleware)
app.add_route("/metrics", metrics_handler, include_in_schema=False)
app.include_router(sophia_router)
app.include_router(story_templates_router)
app.include_router(rag_proxy_router)
app.include_router(integration_router)
app.include_router(backup_router)
app.include_router(secrets_router)
app.include_router(admin_router)


@app.get(
    "/api/v1/agent-outcomes",
    tags=["agents"],
    dependencies=[Depends(require_admin)],
)
async def list_agent_outcomes_endpoint(
    agent_id: str | None = Query(None),
    signal: str | None = Query(None),
    limit: int = Query(50, ge=1, le=200),
) -> AgentOutcomeListResponse:
    """Return the agent outcome log, newest first."""
    try:
        items = await list_outcomes(agent_id=agent_id, signal=signal, limit=limit)
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return AgentOutcomeListResponse(items=items)


@app.get(
    "/api/v1/agent-outcomes/{agent_id}",
    tags=["agents"],
    dependencies=[Depends(require_admin)],
)
async def list_agent_outcomes_by_agent_endpoint(
    agent_id: str,
    signal: str | None = Query(None),
    limit: int = Query(50, ge=1, le=200),
) -> AgentOutcomeListResponse:
    """Return the agent outcome log for one agent, newest first."""
    return await list_agent_outcomes_endpoint(agent_id, signal, limit)


@app.get(
    "/api/v1/agents/performance",
    response_model=AgentPerformanceListResponse,
    tags=["agents"],
    dependencies=[Depends(require_admin)],
)
@app.get(
    "/api/v1/agent-performance",
    response_model=AgentPerformanceListResponse,
    tags=["agents"],
    dependencies=[Depends(require_admin)],
)
async def list_agent_performance_endpoint(
    agents: str | None = Query(None),
    profile: str | None = Query(None),
) -> AgentPerformanceListResponse:
    """Return role-specific performance metrics for all (or selected) agents."""
    names = (
        [part.strip() for part in agents.split(",") if part.strip()]
        if agents
        else None
    )
    try:
        return AgentPerformanceListResponse(
            **await build_performance_summary(names, profile)
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.get(
    "/api/v1/agents/performance/{agent_id}",
    response_model=AgentPerformanceMetrics,
    tags=["agents"],
    dependencies=[Depends(require_admin)],
)
@app.get(
    "/api/v1/agent-performance/{agent_id}",
    response_model=AgentPerformanceMetrics,
    tags=["agents"],
    dependencies=[Depends(require_admin)],
)
async def get_agent_performance_endpoint(
    agent_id: str,
    profile: str | None = Query(None),
) -> AgentPerformanceMetrics:
    """Return role-specific performance metrics for one agent."""
    try:
        return AgentPerformanceMetrics(
            **await build_agent_performance(agent_id, profile)
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post(
    "/api/v1/agents/performance/{agent_id}/events",
    response_model=PerformanceEventResponse,
    tags=["agents"],
    dependencies=[Depends(require_admin)],
)
@app.post(
    "/api/v1/agent-performance/{agent_id}/events",
    response_model=PerformanceEventResponse,
    tags=["agents"],
    dependencies=[Depends(require_admin)],
)
async def record_agent_performance_event_endpoint(
    agent_id: str,
    body: PerformanceEventRequest,
) -> PerformanceEventResponse:
    """Record a role-specific performance metric event for an agent."""
    try:
        event = await record_performance_event(
            agent_id,
            metric_key=body.metric_key,
            value=body.value,
            profile=body.profile,
            details=body.details,
            timestamp=body.timestamp,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return PerformanceEventResponse(**event)


@app.get(
    "/api/v1/agents/performance/{agent_id}/events",
    response_model=PerformanceEventListResponse,
    tags=["agents"],
    dependencies=[Depends(require_admin)],
)
@app.get(
    "/api/v1/agent-performance/{agent_id}/events",
    response_model=PerformanceEventListResponse,
    tags=["agents"],
    dependencies=[Depends(require_admin)],
)
async def list_agent_performance_events_endpoint(
    agent_id: str,
    metric_key: str | None = Query(None),
    profile: str | None = Query(None),
) -> PerformanceEventListResponse:
    """List stored role-specific performance events for an agent."""
    try:
        items = await list_performance_events(
            agent_id=agent_id, metric_key=metric_key, profile=profile
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return PerformanceEventListResponse(
        items=[PerformanceEventResponse(**item) for item in items],
        count=len(items),
    )


@app.get(
    "/api/v1/profile-guardrails",
    tags=["agents"],
    dependencies=[Depends(require_admin)],
)
async def profile_guardrails_endpoint() -> ProfileGuardrailReport:
    """Return profile focus-inheritance and skill-scope guardrail metrics and alerts."""
    try:
        return ProfileGuardrailReport(**await build_guardrail_report())
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.get(
    "/api/v1/agent-runs",
    tags=["agents"],
    dependencies=[Depends(require_admin)],
)
async def list_agent_runs_endpoint(
    agent_id: str | None = Query(None),
    profile_id: str | None = Query(None),
    mismatch: bool | None = Query(None),
    limit: int = Query(100, ge=1, le=200),
) -> AgentRunAuditListResponse:
    """Return the agent run audit trail, newest first."""
    try:
        items = await list_run_audits(
            agent_id=agent_id,
            profile_id=profile_id,
            mismatch=mismatch,
            limit=limit,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return AgentRunAuditListResponse(items=items)


@app.get(
    "/api/v1/agent-skills/kill-switch",
    tags=["agents"],
    dependencies=[Depends(require_admin)],
)
async def get_skill_kill_switch_endpoint() -> SkillKillSwitchResponse:
    try:
        return SkillKillSwitchResponse(**await get_skill_kill_switch())
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post(
    "/api/v1/agent-skills/kill-switch",
    tags=["agents"],
    dependencies=[Depends(require_admin_strict)],
)
async def set_skill_kill_switch_endpoint(
    body: SkillKillSwitchRequest,
) -> SkillKillSwitchResponse:
    try:
        config = await set_skill_kill_switch(
            body.scope,
            body.scope_id or "",
            disabled=body.disabled,
            reason=body.reason or "",
            agent_id=body.agent_id or "",
            profile_id=body.profile_id or "",
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return SkillKillSwitchResponse(**config)


@app.get(
    "/api/v1/agent-skills/{agent_id}/resolved",
    tags=["agents"],
    dependencies=[Depends(require_admin)],
)
async def resolve_agent_skills_endpoint(
    agent_id: str,
    profile_id: str | None = None,
    digest_run_id: str | None = None,
) -> ResolvedSkillsResponse:
    try:
        resolved = await resolve_agent_skills(
            agent_id, profile_id=profile_id, digest_run_id=digest_run_id
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return ResolvedSkillsResponse(**resolved)


@app.get(
    "/api/v1/agent-skills/{agent_id}/summary",
    tags=["agents"],
    dependencies=[Depends(require_admin)],
    response_model=AgentSkillSummary,
)
async def get_agent_skill_summary_endpoint(
    agent_id: str,
    profile: str | None = None,
    profile_id: str | None = None,
) -> AgentSkillSummary:
    try:
        result = await get_agent_skill_summary(
            agent_id, profile=profile if profile is not None else profile_id
        )
    except (AgentSkillAgentNotFoundError, UnknownScopeProfileError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return AgentSkillSummary(**result)


@app.get(
    "/api/v1/agent-skills/{agent_id}",
    tags=["agents"],
    dependencies=[Depends(require_admin)],
)
async def list_agent_skills_endpoint(
    agent_id: str,
    status: str | None = None,
    profile_id: str | None = None,
    scope: str | None = None,
    scope_id: str | None = None,
) -> AgentSkillListResponse:
    try:
        items = await list_agent_skills(
            agent_id,
            status=status,
            profile_id=profile_id,
            scope=scope,
            scope_id=scope_id or "",
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return AgentSkillListResponse(agent_id=agent_id.strip(), items=items)


@app.post(
    "/api/v1/agent-skills/{agent_id}",
    tags=["agents"],
    dependencies=[Depends(require_admin_strict)],
)
async def add_agent_skill_endpoint(
    agent_id: str, body: AgentSkillAddRequest
) -> AgentSkill:
    try:
        skill = await add_agent_skill(
            agent_id,
            body.name,
            body.content,
            description=body.description or "",
            scope=body.scope,
            scope_id=body.scope_id or "",
            profile_id=body.profile_id or "",
            version=1 if body.version is None else body.version,
            digest_run_id=body.digest_run_id or "",
            actor=body.actor,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return AgentSkill(**skill)


@app.patch(
    "/api/v1/agent-skills/{agent_id}/{skill_id}",
    tags=["agents"],
    dependencies=[Depends(require_admin_strict)],
)
async def update_agent_skill_endpoint(
    agent_id: str,
    skill_id: str,
    body: AgentSkillUpdateRequest,
    profile_id: str | None = None,
    scope: str | None = None,
    scope_id: str | None = None,
) -> AgentSkill:
    try:
        skill = await update_agent_skill(
            agent_id,
            skill_id,
            name=body.name,
            content=body.content,
            description=body.description,
            actor=body.actor,
            profile_id=profile_id or "",
            scope=scope,
            scope_id=scope_id or "",
        )
    except AgentSkillNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return AgentSkill(**skill)


@app.post(
    "/api/v1/agent-skills/{agent_id}/{skill_id}/retire",
    tags=["agents"],
    dependencies=[Depends(require_admin_strict)],
)
async def retire_agent_skill_endpoint(
    agent_id: str,
    skill_id: str,
    profile_id: str | None = None,
    scope: str | None = None,
    scope_id: str | None = None,
) -> AgentSkill:
    try:
        skill = await retire_agent_skill(
            agent_id,
            skill_id,
            profile_id=profile_id or "",
            scope=scope,
            scope_id=scope_id or "",
        )
    except AgentSkillNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return AgentSkill(**skill)


@app.get(
    "/api/v1/agent-objectives/{agent_id}",
    tags=["agents"],
    dependencies=[Depends(require_admin)],
)
async def get_agent_objectives_endpoint(
    agent_id: str, profile: str | None = None
) -> AgentObjectivesResponse:
    try:
        result = await get_effective_objectives(agent_id, profile=profile)
    except (AgentObjectiveAgentNotFoundError, AgentObjectiveUnknownProfileError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return AgentObjectivesResponse(**result)


@app.post("/api/v1/agent-objectives/{agent_id}", tags=["agents"])
async def set_agent_objectives_endpoint(
    agent_id: str,
    body: AgentObjectivesSetRequest,
    claims: CognitoClaims | None = Depends(require_admin_strict),
) -> AgentObjectivesResponse:
    actor = (
        body.actor
        or (claims.email or claims.username or claims.sub if claims else None)
        or "admin"
    )
    objectives = (
        [
            item if isinstance(item, str) else item.model_dump()
            for item in body.objectives
        ]
        if body.objectives is not None
        else None
    )
    if objectives is None and body.text is not None:
        objectives = [{"text": body.text, "metric": body.metric}]
    try:
        result = await set_agent_objectives(
            agent_id,
            objectives,
            profile_id=body.profile_id or "",
            profile=body.profile,
            actor=actor,
            reason=body.reason or "",
        )
    except (AgentObjectiveAgentNotFoundError, AgentObjectiveUnknownProfileError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return AgentObjectivesResponse(**result)


@app.get(
    "/api/v1/agent-objectives/{agent_id}/inheritance",
    tags=["agents"],
    dependencies=[Depends(require_admin)],
)
@app.get(
    "/api/v1/agent-objectives/{agent_id}/inherited",
    tags=["agents"],
    dependencies=[Depends(require_admin)],
)
async def get_agent_objectives_inheritance_endpoint(
    agent_id: str, profile: str | None = None
) -> dict:
    """Return own, inherited and effective objectives for an agent."""
    try:
        return await get_objectives_with_inheritance(agent_id, profile=profile)
    except (AgentObjectiveAgentNotFoundError, AgentObjectiveUnknownProfileError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post(
    "/api/v1/agent-objectives/{agent_id}/inheritance",
    tags=["agents"],
    dependencies=[Depends(require_admin_strict)],
)
@app.put(
    "/api/v1/agent-objectives/{agent_id}/inheritance",
    tags=["agents"],
    dependencies=[Depends(require_admin_strict)],
)
async def set_agent_objectives_inheritance_endpoint(
    agent_id: str, body: AgentObjectivesInheritanceRequest
) -> dict:
    """Enable or disable objective inheritance for an agent."""
    try:
        return await set_objective_inheritance(agent_id, body.inherits_objectives)
    except AgentObjectiveAgentNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post("/api/v1/agent-objectives/{agent_id}/refresh", tags=["agents"])
@app.post("/api/v1/agent-objectives/{agent_id}/derive", tags=["agents"])
async def refresh_agent_objectives_endpoint(
    agent_id: str,
    payload: AgentObjectivesRefreshRequest | None = None,
    profile: str | None = None,
    claims: CognitoClaims | None = Depends(require_admin_strict),
) -> AgentObjectivesResponse:
    payload = payload or AgentObjectivesRefreshRequest()
    actor = (
        payload.actor
        or (claims.email or claims.username or claims.sub if claims else None)
        or "admin"
    )
    try:
        result = await refresh_agent_objectives(
            agent_id,
            payload.profile or payload.profile_id or profile,
            actor=actor,
            reason=payload.reason or "",
        )
    except (AgentObjectiveAgentNotFoundError, AgentObjectiveUnknownProfileError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return AgentObjectivesResponse(**result)


@app.get(
    "/api/v1/effective-prompt-snapshots",
    tags=["agents"],
    dependencies=[Depends(require_admin)],
)
async def list_effective_prompt_snapshots_endpoint(
    agent_id: str | None = None,
    digest_run_id: str | None = None,
    limit: int = Query(50, ge=1, le=200),
) -> EffectivePromptSnapshotListResponse:
    try:
        items = await list_effective_prompt_snapshots(
            agent_id=agent_id, digest_run_id=digest_run_id, limit=limit
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return EffectivePromptSnapshotListResponse(
        items=[EffectivePromptSnapshot(**item) for item in items]
    )


@app.get(
    "/api/v1/agent-lessons/kill-switch",
    tags=["agents"],
    dependencies=[Depends(require_admin)],
)
async def get_lesson_kill_switch_endpoint() -> LessonKillSwitchResponse:
    try:
        return LessonKillSwitchResponse(**await get_lesson_kill_switch())
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post(
    "/api/v1/agent-lessons/kill-switch",
    tags=["agents"],
    dependencies=[Depends(require_admin_strict)],
)
async def set_lesson_kill_switch_endpoint(
    body: LessonKillSwitchRequest,
) -> LessonKillSwitchResponse:
    try:
        return LessonKillSwitchResponse(
            **await set_lesson_kill_switch(**body.model_dump())
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.get(
    "/api/v1/agent-lessons/{agent_id}",
    tags=["agents"],
    dependencies=[Depends(require_admin)],
)
async def list_agent_lessons_endpoint(
    agent_id: str,
    status: str | None = None,
    scope: str | None = None,
    scope_id: str | None = None,
    profile_id: str | None = None,
) -> AgentLessonListResponse:
    kwargs = {
        key: value
        for key, value in (
            ("scope", scope),
            ("scope_id", scope_id),
            ("profile_id", profile_id),
        )
        if value is not None
    }
    try:
        lessons = await list_lessons(agent_id, status=status, **kwargs)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return AgentLessonListResponse(
        agent_id=agent_id.strip(), items=[AgentLesson(**lesson) for lesson in lessons]
    )


@app.post(
    "/api/v1/agent-lessons/{agent_id}",
    tags=["agents"],
    dependencies=[Depends(require_admin_strict)],
)
async def add_agent_lesson_endpoint(
    agent_id: str, body: AgentLessonAddRequest
) -> AgentLesson:
    kwargs = {
        key: getattr(body, key)
        for key in ("scope", "scope_id", "profile_id", "evidence_count")
        if getattr(body, key) is not None
    }
    try:
        lesson = await add_lesson(
            agent_id,
            body.text,
            source_outcome_id=body.source_outcome_id or "",
            evidence=body.evidence or "",
            provenance=body.provenance,
            **kwargs,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return AgentLesson(**lesson)


@app.delete(
    "/api/v1/agent-lessons/{agent_id}/{lesson_id}",
    tags=["agents"],
    dependencies=[Depends(require_admin_strict)],
)
@app.post(
    "/api/v1/agent-lessons/{agent_id}/{lesson_id}/retire",
    tags=["agents"],
    dependencies=[Depends(require_admin_strict)],
)
async def retire_agent_lesson_endpoint(
    agent_id: str, lesson_id: str, profile_id: str | None = None
) -> AgentLesson:
    kwargs = {"profile_id": profile_id} if profile_id else {}
    try:
        lesson = await retire_lesson(agent_id, lesson_id, **kwargs)
    except AgentLessonNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return AgentLesson(**lesson)


@app.get(
    "/api/v1/agent-lessons/{agent_id}/precedence",
    tags=["agents"],
    dependencies=[Depends(require_admin)],
)
async def agent_lesson_precedence_endpoint(
    agent_id: str, profile_id: str | None = None
) -> AgentLessonPrecedenceResponse:
    try:
        precedence = await lessons_precedence(agent_id, profile_id=profile_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return AgentLessonPrecedenceResponse(**precedence)


@app.post(
    "/api/v1/agent-lessons/{agent_id}/{lesson_id}/promote",
    tags=["agents"],
    dependencies=[Depends(require_admin_strict)],
)
async def promote_agent_lesson_endpoint(
    agent_id: str, lesson_id: str, body: AgentLessonPromoteRequest
) -> AgentLesson:
    try:
        if body.scope.strip() not in ("", SCOPE_SHARED):
            raise ValueError("promotion target must be shared")
        lesson = await promote_lesson(
            agent_id,
            lesson_id,
            approval=body.approval,
            approved_by=body.approved_by or "",
            delegated_by=body.delegated_by or "",
            note=body.note or "",
            profile_id=body.profile_id or body.scope_id or "",
        )
    except AgentLessonNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return AgentLesson(**lesson)


@app.post(
    "/api/v1/agent-lessons/{agent_id}/{lesson_id}/demote",
    tags=["agents"],
    dependencies=[Depends(require_admin_strict)],
)
async def demote_agent_lesson_endpoint(
    agent_id: str, lesson_id: str, body: AgentLessonDemoteRequest
) -> AgentLesson:
    try:
        lesson = await demote_lesson(
            agent_id,
            lesson_id,
            scope=body.scope,
            scope_id=body.scope_id or "",
            profile_id=body.profile_id or "",
            reason=body.reason or "",
            source_profile_id=body.source_profile_id or "",
        )
    except AgentLessonNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return AgentLesson(**lesson)


@app.post(
    "/api/v1/agent-lessons/{agent_id}/digest",
    tags=["agents"],
    dependencies=[Depends(require_admin_strict)],
)
async def digest_agent_lessons_endpoint(
    agent_id: str,
    max_lessons: int = DEFAULT_DIGEST_LESSONS,
    dry_run: bool = False,
    profile_id: str | None = None,
) -> dict:
    kwargs = {} if profile_id is None else {"profile_id": profile_id}
    try:
        return await digest_lessons_for_agent(
            agent_id, max_lessons=max_lessons, dry_run=dry_run, **kwargs
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post(
    "/api/v1/agent-lessons/{agent_id}/rollback",
    tags=["agents"],
    dependencies=[Depends(require_admin_strict)],
)
async def rollback_agent_lessons_endpoint(
    agent_id: str, body: AgentLessonRollbackRequest
) -> dict:
    kwargs = {} if body.profile_id is None else {"profile_id": body.profile_id}
    try:
        return await rollback_lessons(
            agent_id, version=body.version, dry_run=body.dry_run, **kwargs
        )
    except LessonSetNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.get(
    "/api/v1/agent-lessons/{agent_id}/sets",
    tags=["agents"],
    dependencies=[Depends(require_admin)],
)
async def list_agent_lesson_sets_endpoint(
    agent_id: str, profile_id: str | None = None
) -> dict:
    kwargs = {} if profile_id is None else {"profile_id": profile_id}
    try:
        return await list_lesson_sets(agent_id, **kwargs)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post(
    "/api/v1/internal/agent-lessons/digest",
    tags=["system"],
    dependencies=[Depends(require_internal)],
)
async def internal_agent_lessons_digest_endpoint(
    body: AgentLessonsDigestRunRequest | None = None,
) -> dict:
    payload = body or AgentLessonsDigestRunRequest()
    try:
        return await run_lessons_digests(
            payload.agents,
            max_lessons=payload.max_lessons,
            dry_run=payload.dry_run,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post(
    "/api/v1/internal/agent-self-improvement/daily",
    tags=["system"],
    dependencies=[Depends(require_internal)],
)
async def internal_agent_self_improvement_daily_endpoint(
    body: AgentSelfImprovementDailyRequest | None = None,
) -> dict:
    payload = body or AgentSelfImprovementDailyRequest()
    try:
        return await run_daily_self_improvement(
            payload.agents,
            max_lessons=payload.max_lessons,
            dry_run=payload.dry_run,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post(
    "/api/v1/internal/improvements/auto-proposals",
    tags=["system"],
    dependencies=[Depends(require_internal)],
)
async def internal_auto_improvement_proposals_endpoint(
    hours_back: int = 24,
    agents: str | None = None,
) -> dict:
    """Auto-create improvement proposals from agent self-improvement reviews."""
    from auto_improvement_proposals import process_recent_reviews
    
    # Parse agents parameter (comma-separated list)
    agent_list = None
    if agents:
        agent_list = [a.strip() for a in agents.split(",") if a.strip()]
    
    try:
        return await process_recent_reviews(hours_back=hours_back, agents=agent_list)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.get(
    "/api/v1/agent-registry/records",
    tags=["agents"],
    dependencies=[Depends(require_admin)],
)
async def list_agent_registry_records_endpoint(
    profile: str | None = None,
) -> dict:
    records = await list_agent_records(profile=profile)
    return {"items": [record.model_dump() for record in records]}


@app.get(
    "/api/v1/agent-registry/hierarchy",
    tags=["agents"],
    dependencies=[Depends(require_admin)],
)
async def get_agent_hierarchy_endpoint() -> dict:
    """Return the full hierarchy tree from the registry."""
    return {"tree": await get_hierarchy_tree(), "summary": await get_hierarchy_summary()}


@app.get(
    "/api/v1/agent-registry/hierarchy/{agent_id}/children",
    tags=["agents"],
    dependencies=[Depends(require_admin)],
)
async def get_agent_children_endpoint(agent_id: str) -> dict:
    """Return direct children of an agent."""
    children = await get_agent_children(agent_id)
    return {"agent_id": agent_id, "children": children, "count": len(children)}


@app.get(
    "/api/v1/agent-registry/hierarchy/{agent_id}/ancestors",
    tags=["agents"],
    dependencies=[Depends(require_admin)],
)
async def get_agent_ancestors_endpoint(agent_id: str) -> dict:
    """Return the ancestor chain for an agent."""
    ancestors = await get_agent_ancestors(agent_id)
    return {"agent_id": agent_id, "ancestors": ancestors, "count": len(ancestors)}


@app.get(
    "/api/v1/agent-registry/hierarchy/{agent_id}/descendants",
    tags=["agents"],
    dependencies=[Depends(require_admin)],
)
async def get_agent_descendants_endpoint(agent_id: str) -> dict:
    """Return all descendants of an agent."""
    descendants = await get_agent_descendants(agent_id)
    return {"agent_id": agent_id, "descendants": descendants, "count": len(descendants)}


@app.get(
    "/api/v1/agent-registry/hierarchy/{agent_id}/requirements",
    tags=["agents"],
    dependencies=[Depends(require_admin)],
)
async def get_agent_requirements_endpoint(
    agent_id: str, include_own: bool = True
) -> dict:
    """Return inherited requirements for an agent."""
    requirements = await get_inherited_requirements(agent_id, include_own=include_own)
    return {"agent_id": agent_id, "requirements": requirements, "count": len(requirements)}


@app.get(
    "/api/v1/agent-registry/records/{agent_id}",
    tags=["agents"],
    dependencies=[Depends(require_admin)],
)
async def get_agent_registry_record_endpoint(agent_id: str) -> dict:
    record = await get_agent_record(agent_id)
    if record is None:
        raise HTTPException(status_code=404, detail=f"unknown agent '{agent_id}'")
    return record.model_dump()


@app.put(
    "/api/v1/agent-registry/records/{agent_id}",
    tags=["agents"],
    dependencies=[Depends(require_admin_strict)],
)
async def put_agent_registry_record_endpoint(
    agent_id: str, body: AgentRegistryRecord
) -> dict:
    payload = {**body.model_dump(), "agent_id": agent_id}
    try:
        record = await save_agent_record(AgentRegistryRecord.model_validate(payload))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return record.model_dump()


@app.delete(
    "/api/v1/agent-registry/records/{agent_id}",
    tags=["agents"],
    dependencies=[Depends(require_admin_strict)],
)
async def delete_agent_registry_record_endpoint(agent_id: str) -> dict:
    try:
        deleted = await delete_agent_record(agent_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail=f"unknown agent '{agent_id}'")
    return {"deleted": True, "agent_id": agent_id}


@app.post(
    "/api/v1/internal/agent-registry/seed",
    tags=["system"],
    dependencies=[Depends(require_internal)],
)
async def internal_agent_registry_seed_endpoint(
    dry_run: bool = False, overwrite: bool = False
) -> dict:
    try:
        return await seed_default_registry(dry_run=dry_run, overwrite=overwrite)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post(
    "/api/v1/internal/agent-registry/migrate",
    tags=["system"],
    dependencies=[Depends(require_internal)],
)
async def internal_agent_registry_migrate_endpoint(
    dry_run: bool = False, overwrite: bool = False
) -> dict:
    try:
        return await migrate_existing_agents(dry_run=dry_run, overwrite=overwrite)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get(
    "/api/v1/agent-self-improvement/summary",
    tags=["agents"],
    dependencies=[Depends(require_admin)],
)
async def agent_self_improvement_summary(agents: str | None = None) -> dict:
    names = (
        [part.strip() for part in agents.split(",") if part.strip()] if agents else None
    )
    try:
        return await build_agent_summary(names)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.get(
    "/api/v1/agent-self-improvement/trends",
    tags=["agents"],
    dependencies=[Depends(require_admin)],
)
async def agent_self_improvement_trends(
    agents: str | None = None,
    profile: str | None = None,
    range_name: str = Query("weeks", alias="range"),
) -> dict:
    names = (
        [part.strip() for part in agents.split(",") if part.strip()] if agents else None
    )
    try:
        return await build_improvement_trends(
            names, profile=profile, range_name=range_name
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.get(
    "/api/v1/agent-self-improvement/trends/{agent_id}",
    tags=["agents"],
    dependencies=[Depends(require_admin)],
)
async def agent_self_improvement_trend(
    agent_id: str,
    profile: str | None = None,
    range_name: str = Query("weeks", alias="range"),
) -> dict:
    try:
        result = await build_improvement_trends(
            [agent_id], profile=profile, range_name=range_name
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    item = result["items"][0] if result["items"] else None
    return {**result, "item": item}


@app.post(
    "/api/v1/agent-self-improvement/alerts/check",
    tags=["agents"],
    dependencies=[Depends(require_admin_strict)],
)
async def agent_self_improvement_alerts_check() -> dict:
    return await check_agent_self_improvement_and_notify()


@app.post(
    "/api/v1/internal/agent-self-improvement/alerts/check",
    tags=["system"],
    dependencies=[Depends(require_internal)],
)
async def internal_agent_self_improvement_alerts_check() -> dict:
    return await check_agent_self_improvement_and_notify()


@app.post("/internal/kokoro/speech")
@app.post("/kokoro/speech")
async def kokoro_speech_handler(body: KokoroSpeechRequest) -> Response:
    """Synthesize speech with Kokoro and return the audio."""
    text = body.input if body.input is not None else (body.text or "")
    content_type = KOKORO_MEDIA_TYPES.get(
        body.response_format.lower(), "application/octet-stream"
    )
    result = await synthesize_kokoro_speech(
        text, voice=body.voice, response_format=body.response_format, model=body.model
    )
    if isinstance(result, tuple):
        audio, maybe_type = result
        content_type = maybe_type or content_type
    else:
        audio = result
    if not audio:
        return JSONResponse(
            status_code=502, content={"detail": "Kokoro speech unavailable"}
        )
    return Response(content=audio, media_type=content_type)


kokoro_tts_endpoint = kokoro_speech_handler
kokoro_speech_response = kokoro_speech_handler

# ─── Scope profile schema validation errors (COM-949) ───
# Scope profile routes speak one field-level error shape so the admin UI can
# render messages inline per field. Every other route keeps FastAPI's default
# validation response.
_SCOPE_PROFILE_ROUTE_PREFIX = "/api/v1/oracle/scope/profiles"
_VALIDATION_CODE_MAP = {
    "missing": "required",
    "extra_forbidden": "unknown_field",
    "string_too_short": "invalid_value",
    "string_type": "invalid_type",
    "int_type": "invalid_type",
    "int_parsing": "invalid_type",
    "list_type": "invalid_type",
    "model_type": "invalid_type",
    "model_attributes_type": "invalid_type",
}


def _request_validation_errors(exc: RequestValidationError) -> list[dict]:
    errors: list[dict] = []
    for err in exc.errors():
        loc = [
            part for part in err.get("loc", ()) if part not in ("body", "query", "path")
        ]
        field = ".".join(str(part) for part in loc) or "payload"
        code = _VALIDATION_CODE_MAP.get(err.get("type", ""), "invalid_value")
        if code == "required":
            message = f"{field} is required"
        elif code == "unknown_field":
            message = f"unknown field '{field}'"
        else:
            message = err.get("msg", "invalid value")
        errors.append({"field": field, "code": code, "message": message})
    return errors


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    if request.url.path.startswith(_SCOPE_PROFILE_ROUTE_PREFIX):
        errors = _request_validation_errors(exc)
        detail = {
            "message": "; ".join(e["message"] for e in errors),
            "field": errors[0]["field"] if errors else None,
            "schema_version": SCOPE_PROFILE_SCHEMA_VERSION,
            "errors": errors,
        }
        return JSONResponse(status_code=422, content={"detail": detail})
    return JSONResponse(
        status_code=422, content={"detail": jsonable_encoder(exc.errors())}
    )


# ─── API Key Auth ────────────────────────────────
#
# Data endpoints (/portfolio, /messages, /leads) are now gated by Cognito
# JWT + admin-group membership (require_admin). The legacy X-API-Key check is
# gone: nginx injects that key for everyone who reaches the admin host, so it
# was never a real authorization boundary.


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# ─── Health ─────────────────────────────────────


@app.get("/health", response_model=HealthResponse, tags=["system"])
async def health():
    return HealthResponse()


# ─── Service Health (admin-gated) ────


@app.get(
    "/api/v1/services/status", tags=["system"], dependencies=[Depends(require_admin)]
)
async def services_status():
    """Check health of all internal microservices concurrently."""
    results = await check_all_services()
    return {"services": [s.__dict__ for s in results]}


@app.get(
    "/api/v1/health-probes", tags=["system"], dependencies=[Depends(require_admin)]
)
async def health_probes():
    """Return the latest synthetic dependency probe results (COM-895)."""
    return snapshot_probe_results()


@app.get("/api/v1/self-health", tags=["system"], dependencies=[Depends(require_admin)])
async def self_health():
    """Report hestia's own process health + dependency reachability."""
    return await get_self_health()


@app.post(
    "/api/v1/self-health/check",
    tags=["system"],
    dependencies=[Depends(require_admin_or_internal)],
)
async def self_health_check():
    """Run the admin dashboard self-monitoring check and notify on degradation."""
    return await check_self_health_and_notify()


@app.get(
    "/api/v1/services/{name}/history",
    tags=["system"],
    dependencies=[Depends(require_admin)],
)
async def service_history(name: str):
    """Return 24h up/down history + restarts + error count for one service."""
    return await get_service_history(name)


@app.get(
    "/api/v1/services/{name}/metrics",
    tags=["system"],
    dependencies=[Depends(require_admin)],
)
async def service_metrics(
    name: str,
    range: str = Query("1h"),
    step: str = Query("1m"),
):
    """Return Prometheus metric timeseries for one service."""
    return await get_service_metrics(name, range, step)


@app.get(
    "/api/v1/analytics",
    response_model=AnalyticsResponse,
    tags=["system"],
    dependencies=[Depends(require_admin)],
)
async def analytics():
    """Return business-operations analytics aggregated from Clio KV and Prometheus."""
    return AnalyticsResponse(**await build_analytics())


@app.get(
    "/api/v1/release-notes", tags=["system"], dependencies=[Depends(require_admin)]
)
async def release_notes():
    """Return recently merged pull requests across Complete Automate repos."""
    releases = await get_release_notes()
    await capture_pr_outcomes(releases)
    return {"releases": releases}


@app.post("/api/v1/logs/query", tags=["system"], dependencies=[Depends(require_admin)])
async def logs_query(request: LogQueryRequest):
    """Search cluster logs through Loki."""
    return await search_logs(
        request.service,
        request.text,
        request.since_minutes,
        request.limit,
    )


@app.post("/api/v1/search", tags=["system"], dependencies=[Depends(require_admin)])
async def unified_search(request: UnifiedSearchRequest):
    """Unified search across wiki, logs, leads, and messages."""
    return await search_all(request.query, request.limit, request.since_minutes)


@app.get(
    "/api/v1/logs/services", tags=["system"], dependencies=[Depends(require_admin)]
)
async def logs_services():
    """List application labels available in Loki."""
    return {"services": await list_app_labels()}


@app.get(
    "/api/v1/activity",
    response_model=ActivityQueryResponse,
    response_model_exclude_none=True,
    tags=["system"],
    dependencies=[Depends(require_admin)],
)
async def activity_query(
    user: str | None = None,
    event_type: str | None = Query(None, alias="type"),
    page: str | None = None,
    since_minutes: int = 1440,
    limit: int = 200,
):
    """Browse frontend user-activity events stored in Loki (admin-only)."""
    return await query_activity(user, event_type, page, since_minutes, limit)


@app.get("/api/v1/alerts", tags=["system"], dependencies=[Depends(require_admin)])
async def alerts():
    """Return currently firing alerts with persisted state."""
    return {"alerts": await get_alerts()}


@app.post(
    "/api/v1/alerts/{alert_id}/ack",
    tags=["system"],
    dependencies=[Depends(require_admin)],
)
async def acknowledge_alert(alert_id: str):
    """Acknowledge an alert."""
    return await acknowledge(alert_id)


@app.post(
    "/api/v1/alerts/{alert_id}/mute",
    tags=["system"],
    dependencies=[Depends(require_admin)],
)
async def mute_alert(alert_id: str, request: AlertActionRequest):
    """Mute an alert for the requested duration."""
    return await mute(alert_id, request.minutes)


@app.post(
    "/api/v1/alerts/{alert_id}/snooze",
    tags=["system"],
    dependencies=[Depends(require_admin)],
)
async def snooze_alert(alert_id: str, request: AlertActionRequest):
    """Snooze an alert for the requested duration."""
    return await snooze(alert_id, request.minutes)


@app.get(
    "/api/v1/alerts/routing",
    tags=["system"],
    dependencies=[Depends(require_admin)],
)
async def get_alert_routing():
    """Return alert routing config for all severity tiers."""
    return {"tiers": await get_all_routing()}


@app.put(
    "/api/v1/alerts/routing/{tier}",
    tags=["system"],
    dependencies=[Depends(require_admin)],
)
async def update_alert_routing(tier: str, request: AlertRoutingUpdateRequest):
    """Update routing config for one severity tier (critical|warning|info)."""
    data = request.model_dump(exclude_none=True)
    try:
        return await update_routing(tier, data)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post(
    "/api/v1/digest/generate",
    tags=["system"],
    dependencies=[Depends(require_admin_or_internal)],
)
async def generate_daily_digest():
    """Generate, store, and deliver the daily operations digest."""
    return await run_digest()


@app.get(
    "/api/v1/digest/latest",
    response_model=DigestLatestResponse,
    tags=["system"],
    dependencies=[Depends(require_admin)],
)
async def latest_daily_digest():
    """Return the latest stored daily digest."""
    item = await get_latest()
    if not item:
        raise HTTPException(status_code=404, detail="Digest not found")
    return DigestLatestResponse(
        digest=item.get("text", ""), created_at=item.get("created_at")
    )


@app.get(
    "/api/v1/digest/config", tags=["system"], dependencies=[Depends(require_admin)]
)
async def digest_config():
    """Return configured digest topics."""
    return {"topics": await get_config()}


@app.put(
    "/api/v1/digest/config", tags=["system"], dependencies=[Depends(require_admin)]
)
async def update_digest_config(request: DigestConfigRequest):
    """Update configured digest topics."""
    return {"topics": await set_config(request.topics)}


# ─── Cluster Nodes (admin-gated) ──────


@app.get(
    "/api/v1/cluster/nodes", tags=["system"], dependencies=[Depends(require_admin)]
)
async def cluster_nodes():
    """List cluster nodes with CPU, memory, storage, and status."""
    nodes = await get_cluster_nodes()
    return {"nodes": nodes}


@app.get(
    "/api/v1/backups/status",
    tags=["system"],
    dependencies=[Depends(require_admin_or_internal)],
)
async def backups_status():
    """List backup CronJob last-run status + restore readiness + failure alerts."""
    return await get_backup_status()


@app.post("/api/v1/actions/run", tags=["system"], dependencies=[Depends(require_admin)])
async def run_action(request: ActionRunRequest):
    """Execute a confirmed Kubernetes action and record the result."""
    result = await execute_action(request.type, request.target)
    await log_action(request.type, request.target, result)
    return result


@app.get("/api/v1/actions/log", tags=["system"], dependencies=[Depends(require_admin)])
async def action_log():
    """Return the Kubernetes action audit log."""
    return {"actions": await list_action_log()}


@app.get(
    "/api/v1/ux/guardrails", tags=["system"], dependencies=[Depends(require_admin)]
)
@app.get("/api/v1/ux/summary", tags=["system"], dependencies=[Depends(require_admin)])
@app.get("/api/v1/ux/metrics", tags=["system"], dependencies=[Depends(require_admin)])
async def ux_summary_endpoint() -> dict:
    try:
        return await build_ux_summary()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post(
    "/api/v1/ux/guardrails/alerts/check",
    tags=["system"],
    dependencies=[Depends(require_admin_strict)],
)
@app.post(
    "/api/v1/ux/alerts/check",
    tags=["system"],
    dependencies=[Depends(require_admin_strict)],
)
@app.post(
    "/api/v1/internal/ux-guardrails/alerts/check",
    tags=["system"],
    dependencies=[Depends(require_internal)],
)
async def ux_guardrails_alerts_endpoint() -> dict:
    try:
        return await check_ux_guardrails_and_notify()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.get(
    "/api/v1/ux/review-audits", tags=["system"], dependencies=[Depends(require_admin)]
)
@app.get("/api/v1/ux/audits", tags=["system"], dependencies=[Depends(require_admin)])
async def ux_review_audits_endpoint(
    profile: str | None = None, limit: int = Query(50, ge=1, le=200)
) -> dict:
    try:
        return {"audits": await list_ux_review_audits(profile=profile, limit=limit)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.get(
    "/api/v1/ux/coverage",
    response_model=ViewportCoverageResponse,
    tags=["system"],
    dependencies=[Depends(require_admin)],
)
async def ux_coverage_endpoint(profile: str = Query(..., min_length=1)):
    try:
        report = await get_viewport_coverage(profile.strip())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return ViewportCoverageResponse(**report)


@app.post(
    "/api/v1/screenshots",
    response_model=ScreenshotRecord,
    tags=["system"],
    dependencies=[Depends(require_admin)],
)
async def add_screenshot_endpoint(request: ScreenshotUploadRequest):
    """Add a screenshot (image upload or URL) with scene + website tags."""
    try:
        return ScreenshotRecord(
            **await add_screenshot(request.model_dump(exclude_none=True))
        )
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.get(
    "/api/v1/screenshots",
    response_model=ScreenshotListResponse,
    tags=["system"],
    dependencies=[Depends(require_admin)],
)
async def list_screenshots_endpoint(
    page: str | None = None, viewport: str | None = None, since: str | None = None
):
    """List the screenshot library, optionally filtered by page/viewport/since."""
    try:
        items = await list_screenshots(page=page, viewport=viewport, since=since)
        return ScreenshotListResponse(items=[ScreenshotRecord(**i) for i in items])
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.get(
    "/api/v1/screenshots/{screenshot_id}",
    response_model=ScreenshotRecord,
    tags=["system"],
    dependencies=[Depends(require_admin)],
)
async def get_screenshot_endpoint(screenshot_id: str):
    """Fetch a single screenshot by id (read-only, for the design agent)."""
    try:
        return ScreenshotRecord(**await get_screenshot(screenshot_id))
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.delete(
    "/api/v1/screenshots/{screenshot_id}",
    tags=["system"],
    dependencies=[Depends(require_admin)],
)
async def delete_screenshot_endpoint(screenshot_id: str):
    """Delete a screenshot record (and its image)."""
    try:
        deleted = await delete_screenshot(screenshot_id)
        return {"deleted": deleted}
    except UpstreamError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.get(
    "/api/v1/screenshots/{screenshot_id}/image",
    tags=["system"],
    dependencies=[Depends(require_admin)],
)
async def screenshot_image_endpoint(screenshot_id: str):
    """Return the raw screenshot image bytes for viewing in the admin UI."""
    try:
        content = await get_screenshot_image(screenshot_id)
    except UpstreamError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return Response(content=content, media_type="image/png")


@app.get(
    "/api/v1/screenshots/{screenshot_id}/suggestions",
    response_model=CaptureSuggestionsResponse,
    tags=["system"],
    dependencies=[Depends(require_admin)],
)
async def screenshot_suggestions_endpoint(screenshot_id: str):
    """Return persisted UI/UX suggestions generated for a captured screenshot."""
    try:
        item = await get_capture_suggestions(screenshot_id)
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    if item is None:
        raise HTTPException(status_code=404, detail="suggestions not found")
    return CaptureSuggestionsResponse(
        screenshot_id=item.get("screenshot_id") or screenshot_id,
        status=item.get("status") or "done",
        suggestions=[
            DesignSuggestion(**s)
            for s in (item.get("suggestions") or [])
            if isinstance(s, dict)
        ],
        error=item.get("error"),
        warnings=[str(w) for w in (item.get("warnings") or [])],
        standards_article=item.get("standards_article") or "design-standards",
        persisted=True,
    )


@app.post(
    "/api/v1/screenshots/{screenshot_id}/suggest",
    response_model=DesignSuggestResponse,
    tags=["system"],
    dependencies=[Depends(require_admin)],
)
async def suggest_screenshot_endpoint(screenshot_id: str):
    """Generate UI/UX suggestions for a screenshot (on-demand, grounded in design standards)."""
    try:
        result = await generate_capture_suggestions(screenshot_id)
        return DesignSuggestResponse(
            screenshot_id=result.get("screenshot_id", screenshot_id),
            standards_article=result.get("standards_article", "design-standards"),
            suggestions=result.get("suggestions", []),
            warnings=result.get("warnings", []),
        )
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.get(
    "/api/v1/site-suggestions",
    tags=["system"],
    dependencies=[Depends(require_admin)],
)
async def list_site_suggestions_endpoint(
    site: str | None = None, agent: str | None = None, status: str | None = None
):
    try:
        items = await list_site_suggestions(site=site, agent=agent, status=status)
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {"items": items, "total": len(items)}


@app.post(
    "/api/v1/site-suggestions/run",
    tags=["system"],
    dependencies=[Depends(require_admin)],
)
async def run_site_suggestions_endpoint(body: SiteSuggestionRunRequest):
    try:
        return await run_site_review(body.site)
    except UnsupportedSiteError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (SiteFetchError, UpstreamError) as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post(
    "/api/v1/site-suggestions/{suggestion_id}/create-story",
    tags=["system"],
    dependencies=[Depends(require_admin)],
)
async def create_site_suggestion_story_endpoint(suggestion_id: str):
    try:
        return await create_story_from_suggestion(suggestion_id)
    except SuggestionNotFoundError as exc:
        raise HTTPException(status_code=404, detail="suggestion not found") from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post(
    "/api/v1/site-suggestions/{suggestion_id}/dismiss",
    tags=["system"],
    dependencies=[Depends(require_admin)],
)
async def dismiss_site_suggestion_endpoint(suggestion_id: str):
    try:
        return await dismiss_suggestion(suggestion_id)
    except SuggestionNotFoundError as exc:
        raise HTTPException(status_code=404, detail="suggestion not found") from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.get(
    "/api/v1/qa/gaps",
    response_model=QaGapListResponse,
    tags=["quality-assurance"],
    dependencies=[Depends(require_admin)],
)
async def list_qa_gaps_endpoint(
    category: str | None = None,
    status: str | None = None,
    severity: str | None = None,
    subject_type: str | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
):
    """List QA gap register findings with optional filters (register-only)."""
    try:
        result = await list_qa_gaps(
            category=category,
            status=status,
            severity=severity,
            subject_type=subject_type,
            limit=limit,
            offset=offset,
        )
        return QaGapListResponse(**result)
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post(
    "/api/v1/qa/gaps/scan",
    response_model=QaGapScanResponse,
    tags=["quality-assurance"],
    dependencies=[Depends(require_admin)],
)
async def scan_qa_gaps_endpoint():
    """Run QA gap detectors and log findings to the register only (no story filing)."""
    try:
        result = await run_qa_gap_scan()
        return QaGapScanResponse(**result)
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.get(
    "/api/v1/qa/gaps/{gap_id}",
    response_model=QaGap,
    tags=["quality-assurance"],
    dependencies=[Depends(require_admin)],
)
async def get_qa_gap_endpoint(gap_id: str):
    try:
        gap = await get_qa_gap(gap_id)
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    if gap is None:
        raise HTTPException(status_code=404, detail="gap not found")
    return QaGap(**gap)


@app.post(
    "/api/v1/qa/gaps/{gap_id}/triage",
    response_model=QaGap,
    tags=["quality-assurance"],
    dependencies=[Depends(require_admin)],
)
async def triage_qa_gap_endpoint(gap_id: str, body: QaGapTriageRequest):
    """Human (product owner) triage of a gap register entry."""
    try:
        result = await triage_qa_gap(gap_id, body.action, body.note, body.actor)
        return QaGap(**result)
    except QaGapNotFoundError as exc:
        raise HTTPException(status_code=404, detail="gap not found") from exc
    except QaGapValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


# --- QA Gaps API (issues-backed, COM-19) ---


@app.post(
    "/api/v1/qa-gaps",
    response_model=QAGapResponse,
    status_code=201,
    tags=["quality-assurance"],
    dependencies=[Depends(require_admin)],
)
async def create_qa_gap_endpoint(body: QAGapCreateRequest):
    """Create a new QA gap (issues-backed).

    QA gaps are stored as issues with labels type:qa-gap and gap:<category>.
    """
    return await create_issues_qa_gap(body)


@app.get(
    "/api/v1/qa-gaps",
    response_model=QAGapListResponse,
    tags=["quality-assurance"],
    dependencies=[Depends(require_admin)],
)
async def list_qa_gaps_issues_endpoint(
    category: str | None = None,
    severity: str | None = None,
    status: str | None = None,
    limit: int = Query(default=50, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
):
    """List QA gaps with optional filters (issues-backed)."""
    return await list_issues_qa_gaps(
        category=category,
        severity=severity,
        status=status,
        limit=limit,
        offset=offset,
    )


@app.get(
    "/api/v1/qa-gaps/categories",
    response_model=list[str],
    tags=["quality-assurance"],
    dependencies=[Depends(require_admin)],
)
async def list_qa_gap_categories_endpoint():
    """List available QA gap categories."""
    return get_qa_gap_categories()


@app.get(
    "/api/v1/qa-gaps/{identifier}",
    response_model=QAGapResponse,
    tags=["quality-assurance"],
    dependencies=[Depends(require_admin)],
)
async def get_qa_gap_issues_endpoint(identifier: str):
    """Get a specific QA gap by identifier (issues-backed)."""
    return await get_issues_qa_gap(identifier)


@app.patch(
    "/api/v1/qa-gaps/{identifier}",
    response_model=QAGapResponse,
    tags=["quality-assurance"],
    dependencies=[Depends(require_admin)],
)
async def update_qa_gap_endpoint(identifier: str, body: QAGapUpdateRequest):
    """Update a QA gap (issues-backed)."""
    return await update_issues_qa_gap(identifier, body)


@app.delete(
    "/api/v1/qa-gaps/{identifier}",
    status_code=204,
    tags=["quality-assurance"],
    dependencies=[Depends(require_admin)],
)
async def delete_qa_gap_endpoint(identifier: str):
    """Delete a QA gap (issues-backed)."""
    await delete_issues_qa_gap(identifier)
    return None


@app.get(
    "/api/v1/schedules",
    tags=["system"],
    dependencies=[Depends(require_admin)],
)
async def list_schedules_endpoint():
    """List Horae cron jobs."""
    try:
        return {"items": await list_jobs()}
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.get(
    "/api/v1/schedules/cluster",
    tags=["system"],
    dependencies=[Depends(require_admin)],
)
async def list_cluster_schedules_endpoint():
    """List Horae registry jobs and additional Kubernetes CronJobs."""
    try:
        jobs = await list_jobs()
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))

    cronjobs = await list_cluster_cronjobs()
    namespaces = {}
    for cronjob in cronjobs:
        namespaces.setdefault(cronjob["name"], cronjob["namespace"])

    merged = [
        {**job, "namespace": namespaces.get(job["name"], "microservices")}
        for job in jobs
    ]
    horae_names = {job["name"] for job in jobs}
    merged.extend(
        sorted(
            (cronjob for cronjob in cronjobs if cronjob["name"] not in horae_names),
            key=lambda item: (item["namespace"], item["name"]),
        )
    )
    return {"items": merged}


@app.post(
    "/api/v1/schedules/preview",
    response_model=SchedulePreviewResponse,
    tags=["system"],
    dependencies=[Depends(require_admin)],
)
async def preview_schedule_endpoint(request: SchedulePreviewRequest):
    """Preview a Horae cron expression."""
    try:
        return SchedulePreviewResponse(
            **await preview_cron(request.cron_expr, request.timezone)
        )
    except (HoraeValidationError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.get(
    "/api/v1/schedules/{name}",
    tags=["system"],
    dependencies=[Depends(require_admin)],
)
async def get_schedule_endpoint(name: str):
    """Fetch a Horae cron job by name."""
    try:
        return await get_job(name)
    except UpstreamError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.put(
    "/api/v1/schedules/{name}",
    tags=["system"],
    dependencies=[Depends(require_admin)],
)
async def update_schedule_endpoint(name: str, request: ScheduleUpdateRequest):
    """Update a Horae cron job."""
    try:
        return {"job": await update_job(name, request.model_dump())}
    except (HoraeValidationError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except UpstreamError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.patch(
    "/api/v1/schedules/{name}",
    tags=["system"],
    dependencies=[Depends(require_admin)],
)
async def set_schedule_enabled_endpoint(name: str, request: ScheduleEnableRequest):
    """Enable or disable a Horae cron job."""
    try:
        return {"job": await set_enabled(name, request.enabled)}
    except UpstreamError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.post(
    "/api/v1/schedules/{name}/run",
    tags=["system"],
    dependencies=[Depends(require_admin)],
)
async def run_schedule_endpoint(name: str):
    """Dispatch a Horae cron job immediately."""
    try:
        return await dispatch_job(name)
    except UpstreamError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.post(
    "/api/v1/events",
    response_model=EventIngestResponse,
    tags=["system"],
    dependencies=[Depends(require_admin)],
)
async def ingest_events_endpoint(request: EventIngestRequest):
    """Ingest a batch of frontend user-activity events into Loki.

    Fail-soft: Loki errors are reported as rejected events (not a 5xx) so the
    frontend can clear its outbound queue regardless.
    """
    ok = await push_events(request.events)
    total = len(request.events)
    return EventIngestResponse(
        accepted=total if ok else 0,
        rejected=0 if ok else total,
    )


@app.post(
    "/api/v1/telemetry",
    response_model=TelemetryRecordResponse,
    tags=["system"],
    dependencies=[Depends(require_admin)],
)
async def telemetry_record(request: TelemetryEventRequest):
    """Record a PWA telemetry event (install / engagement)."""
    await record_event(request.event, request.meta)
    return TelemetryRecordResponse(recorded=True)


@app.get(
    "/api/v1/telemetry",
    response_model=TelemetryCountsResponse,
    tags=["system"],
    dependencies=[Depends(require_admin)],
)
async def telemetry_counts():
    """Return aggregated PWA telemetry counts."""
    return TelemetryCountsResponse(**await get_telemetry())


# ─── Story feature classification ────────


@app.post(
    "/api/v1/story-features/classify",
    response_model=StoryFeatureClassifyResponse,
    tags=["story-features"],
    dependencies=[Depends(require_admin)],
)
async def classify_story_features(body: StoryFeatureClassifyRequest | None = None):
    """Classify active stories into canonical features (optionally dry-run)."""
    try:
        dry_run = bool(body and body.dry_run)
        result = await classify_backlog(dry_run=dry_run)
        return StoryFeatureClassifyResponse(**result)
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.post(
    "/api/v1/internal/story-features/classify",
    response_model=StoryFeatureClassifyResponse,
    tags=["internal"],
    dependencies=[Depends(require_internal)],
)
async def internal_classify_story_features(
    body: StoryFeatureClassifyRequest | None = None,
):
    """Service-to-service story classification trigger (used by Horae dispatch)."""
    try:
        dry_run = bool(body and body.dry_run)
        result = await classify_backlog(dry_run=dry_run)
        return StoryFeatureClassifyResponse(**result)
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


class BacklogCleanupRequest(BaseModel):
    dry_run: bool = False
    min_score: float = 0.75
    max_delete: int = 5


@app.post(
    "/api/v1/internal/scope-drift",
    tags=["internal"],
    dependencies=[Depends(require_internal)],
)
async def internal_scope_drift():
    """Service-to-service scope drift check trigger (used by Horae dispatch)."""
    try:
        return await run_scope_drift_check()
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.post(
    "/api/v1/internal/dependency-map-drift",
    tags=["internal"],
    dependencies=[Depends(require_internal)],
)
async def internal_dependency_map_drift():
    """Service-to-service dependency map drift check trigger (used by Horae dispatch)."""
    try:
        return await run_dependency_map_drift_check()
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.post(
    "/api/v1/internal/scope-profile-health",
    tags=["internal"],
    dependencies=[Depends(require_internal)],
)
async def internal_scope_profile_health():
    """Service-to-service scope profile health check trigger (used by Horae dispatch)."""
    try:
        return await run_profile_health_check()
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.post(
    "/api/v1/internal/backlog-cleanup",
    tags=["internal"],
    dependencies=[Depends(require_internal)],
)
async def internal_backlog_cleanup(body: BacklogCleanupRequest | None = None):
    """Service-to-service backlog cleanup trigger (used by Horae dispatch)."""
    try:
        request = body or BacklogCleanupRequest()
        return await run_cleanup(
            dry_run=request.dry_run,
            min_score=request.min_score,
            max_delete=request.max_delete,
        )
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.post(
    "/api/v1/internal/oracle-parameter-review",
    tags=["internal"],
    dependencies=[Depends(require_internal)],
)
async def internal_oracle_parameter_review():
    """Service-to-service daily Oracle parameter review trigger."""
    try:
        return await run_parameter_review()
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.post(
    "/api/v1/internal/scope-allocation-proposal",
    tags=["internal"],
    dependencies=[Depends(require_internal)],
)
async def internal_scope_allocation_proposal():
    """Service-to-service proposal-only allocation job trigger (used by Horae dispatch)."""
    try:
        return await run_allocation_proposal_job()
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.post(
    "/api/v1/internal/code-analysis/sweep",
    tags=["internal"],
    dependencies=[Depends(require_internal)],
)
async def internal_code_analysis_sweep():
    """Service-to-service hourly Code Analyst sweep trigger (Horae dispatch)."""
    try:
        return await run_sweep()
    except Exception as exc:
        logger.error("internal code analysis sweep failed: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))


@app.post(
    "/api/v1/internal/qa/analyze",
    tags=["internal"],
    dependencies=[Depends(require_internal)],
)
@app.post(
    "/api/v1/internal/qa/feature-scan",
    tags=["internal"],
    dependencies=[Depends(require_internal)],
)
async def internal_qa_feature_scan(profile: str | None = None):
    """Service-to-service QA feature scanner trigger (Horae dispatch)."""
    try:
        return await run_qa_feature_scan(profile)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        logger.error("internal QA feature scan failed: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post(
    "/api/v1/internal/ux-story-generator",
    response_model=UxStoryGeneratorResponse,
    response_model_exclude_unset=True,
    tags=["internal"],
    dependencies=[Depends(require_internal)],
)
async def internal_ux_story_generator():
    """Service-to-service guardrailed UX story generation (COM-903 CronJob)."""
    try:
        return await run_ux_story_generation()
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.post(
    "/api/v1/internal/ux-designer",
    tags=["internal"],
    dependencies=[Depends(require_internal)],
)
async def internal_ux_designer():
    """Service-to-service UX designer review (COM-16 CronJob)."""
    try:
        return await run_designer_review()
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.post(
    "/api/v1/internal/designer-review",
    response_model=DesignerReviewRunResponse,
    tags=["internal"],
    dependencies=[Depends(require_internal)],
)
async def internal_designer_review(body: DesignerReviewRunRequest | None = None):
    try:
        request = body or DesignerReviewRunRequest()
        result = await run_designer_review(
            limit=request.limit,
            force=request.force,
            screenshot_ids=request.screenshot_ids,
        )
        return DesignerReviewRunResponse(**result)
    except Exception as exc:
        logger.error("internal designer review failed: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))


@app.post(
    "/api/v1/internal/capture-suggestions",
    response_model=CaptureSuggestionsResponse,
    tags=["internal"],
    dependencies=[Depends(require_internal)],
)
async def internal_capture_suggestions(body: CaptureSuggestionsRequest):
    """Service-to-service: generate and persist UI/UX suggestions for a capture."""
    screenshot_id = body.screenshot_id.strip()
    if not screenshot_id:
        raise HTTPException(status_code=400, detail="screenshot_id is required")
    try:
        result = await generate_capture_suggestions(screenshot_id)
        await post_ship_verification.capture_finalize_pending(screenshot_id)
        return CaptureSuggestionsResponse(**result)
    except Exception as exc:
        logger.error(
            "internal capture suggestions failed for %s: %s", screenshot_id, exc
        )
        raise HTTPException(status_code=502, detail=str(exc))


async def _internal_site_review(site: str):
    try:
        result = await run_site_review(site)
    except Exception as exc:
        logger.error("internal site review failed for %s: %s", site, exc)
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {"site": site, "created": result.get("created", 0)}


@app.post(
    "/api/v1/internal/site-review-home",
    tags=["internal"],
    dependencies=[Depends(require_internal)],
)
async def internal_site_review_home():
    return await _internal_site_review("home.completeautomate.com")


@app.post(
    "/api/v1/internal/site-review-vimalmenon",
    tags=["internal"],
    dependencies=[Depends(require_internal)],
)
async def internal_site_review_vimalmenon():
    return await _internal_site_review("vimalmenon.com")


@app.post(
    "/api/v1/internal/suggest-next-refresh",
    tags=["internal"],
    dependencies=[Depends(require_internal)],
)
async def internal_suggest_next_refresh():
    """Service-to-service suggest-next + in-progress snapshot refresh (CronJob)."""
    try:
        return await refresh_snapshots()
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.post(
    "/api/v1/internal/in-progress-refresh",
    tags=["internal"],
    dependencies=[Depends(require_internal)],
)
async def internal_in_progress_refresh() -> dict:
    """Service-to-service in-progress-only snapshot refresh (finisher tick, no LLM)."""
    return await refresh_in_progress_snapshot()


async def send_weight_check_reminder() -> dict:
    """Send the weekly weight check reminder through the notifications service."""
    url = f"{settings.notifications_svc_url.rstrip('/')}/notify"
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.post(
                url,
                json={"channel": "telegram", "template": WEIGHT_CHECK_REMINDER_TEXT},
                headers=correlation_headers(),
            )
    except Exception as exc:
        logger.error("weight check reminder failed: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    if not response.is_success:
        raise HTTPException(
            status_code=502, detail=f"notifications service returned {response.status_code}"
        )
    return {"status": "sent", "reminder": "weekly-weight-check"}


@app.post(
    "/api/v1/internal/weight-check",
    tags=["internal"],
    dependencies=[Depends(require_internal)],
)
async def internal_weight_check() -> dict:
    """Service-to-service weekly weight check reminder trigger (15m/weight CronJob)."""
    return await send_weight_check_reminder()


@app.post(
    "/api/v1/internal/story-attribution",
    response_model=StoryAttributionResponse,
    tags=["internal"],
    dependencies=[Depends(require_internal)],
)
async def internal_story_attribution(body: StoryAttributionRequest):
    """Record agent attribution and timestamp for a finisher-tick state transition."""
    try:
        result = await record_state_attribution(
            body.identifier, body.state, body.agent, body.timestamp
        )
        return StoryAttributionResponse(**result)
    except Exception as exc:
        logger.error("internal story attribution failed: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))


@app.get(
    "/po/grooming/status",
    response_model=GroomingStatusResponse,
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
)
@app.get(
    "/api/v1/po/grooming/status",
    response_model=GroomingStatusResponse,
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
)
async def po_grooming_status() -> GroomingStatusResponse:
    """Return persisted grooming promoted/flagged/split counts and last-run timestamps."""
    return await build_grooming_status()


@app.post(
    "/internal/grooming/pass",
    response_model=GroomingPassResponse,
    tags=["internal"],
    dependencies=[Depends(require_internal)],
)
async def internal_grooming_pass() -> GroomingPassResponse:
    """Service-to-service C3 grooming pass (Apollo smallness rule, 25-min CronJob)."""
    try:
        result = await run_grooming_pass()
        return GroomingPassResponse(**result)
    except Exception as exc:
        logger.error("internal grooming pass failed: %s", exc, exc_info=True)
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post(
    "/internal/grooming/split",
    response_model=SplitPassResponse,
    tags=["internal"],
    dependencies=[Depends(require_internal)],
)
async def internal_grooming_split() -> SplitPassResponse:
    """Preview proposed splits without creating sub-stories; apply is separate."""
    try:
        with split_preview_mode():
            result = await run_split_pass()
        return SplitPassResponse(**result)
    except Exception as exc:
        logger.error("internal grooming split failed: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc)) from exc


class SplitApplyItem(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    title: str
    description: str = ""
    size: str | None = None
    effort: str | None = None
    affected_files: list[str] | None = None
    acceptance_criteria: list[str] | str | None = None
    parent: str | None = None
    priority: int | None = None
    labels: list[str] | None = None


class SplitApplyRequest(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    parent_identifier: str = Field(
        default="",
        validation_alias=AliasChoices(
            "parent_identifier", "parent_id", "parent", "identifier"
        ),
    )
    items: list[SplitApplyItem] = Field(
        default_factory=list,
        validation_alias=AliasChoices(
            "items", "accepted_items", "selected_items", "accepted", "selected"
        ),
    )


class SplitApplyResponse(BaseModel):
    parent: str
    created: list[str] = Field(default_factory=list)
    existing: list[str] = Field(default_factory=list)
    rolled_back: list[str] = Field(default_factory=list)
    skipped: list[dict[str, Any]] = Field(default_factory=list)
    error: str | None = None


def _split_title_key(title: object) -> str:
    return " ".join(str(title or "").split()).casefold()


async def _apply_grooming_split(
    request: SplitApplyRequest,
) -> SplitApplyResponse | JSONResponse:
    """Create only the accepted proposed sub-stories under the parent, idempotently."""
    parent_id = str(request.parent_identifier or "").strip()
    if not parent_id:
        parent_id = next(
            (
                str(item.parent or "").strip()
                for item in request.items
                if str(item.parent or "").strip()
            ),
            "",
        )
    if not parent_id:
        return JSONResponse(
            status_code=422,
            content={
                "detail": "parent_identifier is required",
                "error": "parent_identifier is required",
            },
        )

    created: list[str] = []
    existing: list[str] = []
    skipped: list[dict[str, Any]] = []

    try:
        if not request.items:
            return SplitApplyResponse(parent=parent_id)

        backlog = await get_backlog()
        parent = next(
            (
                item
                for item in backlog
                if isinstance(item, dict) and item.get("identifier") == parent_id
            ),
            None,
        )
        existing_by_title: dict[str, str] = {}
        for item in backlog:
            if not isinstance(item, dict):
                continue
            item_parent = (
                item.get("parent")
                or item.get("parent_id")
                or item.get("parent_identifier")
            )
            identifier = str(item.get("identifier") or "").strip()
            if item_parent == parent_id and identifier:
                existing_by_title.setdefault(
                    _split_title_key(item.get("title")), identifier
                )

        parent_labels = list((parent or {}).get("labels") or [])
        child_profile_choice = None
        if profile_labels(parent_labels):
            child_labels = profile_labels(parent_labels)[:1]
        else:
            try:
                allocations = dict(await get_allocations())
            except Exception as exc:  # noqa: BLE001 — never block split creation
                logger.warning(
                    "grooming split apply could not read allocations: %s", exc
                )
                allocations = dict(DEFAULT_ALLOCATIONS)
            try:
                child_profile_choice = select_creation_profile(backlog, allocations)
                child_labels = [profile_label(child_profile_choice["profile"])]
            except Exception as exc:  # noqa: BLE001 — never block split creation
                logger.warning(
                    "grooming split apply quota profile selection failed: %s", exc
                )
                child_labels = [profile_label(await get_active_story_profile())]
        default_priority = (parent or {}).get("priority")
        seen_titles: set[str] = set()
        seen_existing: set[str] = set()

        for item in request.items:
            title = " ".join(str(item.title or "").split())
            if not title:
                skipped.append({"title": item.title, "reason": "untitled"})
                continue
            key = _split_title_key(title)
            if key in seen_titles:
                skipped.append({"title": title, "reason": "duplicate"})
                continue
            seen_titles.add(key)
            if key in existing_by_title:
                child_id = existing_by_title[key]
                if child_id not in seen_existing:
                    seen_existing.add(child_id)
                    existing.append(child_id)
                continue

            child_spec = item.model_dump()
            child_spec["title"] = title
            description = child_description(child_spec)
            priority = item.priority if item.priority is not None else default_priority
            issue = await create_issue(
                title, description, priority, parent_id, child_labels
            )
            child_id = str(issue["identifier"])
            created.append(child_id)
            await update_state(child_id, "Todo")
            existing_by_title[key] = child_id

        return SplitApplyResponse(
            parent=parent_id, created=created, existing=existing, skipped=skipped
        )
    except Exception as exc:  # noqa: BLE001 — roll back on unexpected upstream failures
        logger.error(
            "grooming split apply failed for %s: %s", parent_id, exc, exc_info=True
        )
        rolled_back: list[str] = []
        for child_id in reversed(created):
            try:
                await delete_issue(child_id)
                rolled_back.append(child_id)
            except Exception as cleanup_exc:  # noqa: BLE001 — best-effort rollback
                logger.error(
                    "grooming split apply rollback failed for %s: %s",
                    child_id,
                    cleanup_exc,
                )
        return JSONResponse(
            status_code=502,
            content={
                "detail": str(exc),
                "error": str(exc),
                "parent": parent_id,
                "created": [],
                "existing": existing,
                "rolled_back": rolled_back,
                "skipped": skipped,
            },
        )


@app.post(
    "/po/grooming/split/apply",
    response_model=SplitApplyResponse,
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
)
@app.post(
    "/api/v1/po/grooming/split/apply",
    response_model=SplitApplyResponse,
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
)
@app.post(
    "/internal/grooming/split/apply",
    response_model=SplitApplyResponse,
    tags=["internal"],
    dependencies=[Depends(require_internal)],
)
async def po_grooming_split_apply(
    payload: SplitApplyRequest,
) -> SplitApplyResponse | JSONResponse:
    """Apply only the accepted proposed split items under their parent story."""
    return await _apply_grooming_split(payload)


async def get_item(app: str, id_: str) -> dict | None:
    """Read a Clio KV item via the existing Clio client."""
    return await clio_client.get_item(app, id_)


async def _append_answer_comment(identifier: str, body_text: str) -> None:
    """Append the owner's answer comment fail-soft."""
    try:
        await add_comment(identifier, body_text)
    except Exception as exc:  # noqa: BLE001 — comment append is optional
        logger.error("failed to append answer comment for %s: %s", identifier, exc)


async def _move_to_todo_after_questions_cleared(
    identifier: str, remaining: list
) -> bool:
    """Move the story to Todo once no blocked questions remain."""
    if remaining:
        return False
    try:
        await update_state(identifier, "Todo")
    except Exception as exc:  # noqa: BLE001 — state bump is optional
        logger.error(
            "failed to set %s to Todo after answering blocked question: %s",
            identifier,
            exc,
        )
        return False
    logger.info("%s moved to Todo: no blocked questions remain", identifier)
    return True


async def answer_blocked_question(
    identifier: str, qid: str, body: AnswerPayload
) -> dict:
    """Record an answer, clear the question, and move to Todo when none remain."""
    try:
        item = await get_item("po", f"specs:{identifier}")
    except Exception as exc:  # noqa: BLE001 — handled fail-soft
        logger.error("failed to load specs for %s: %s", identifier, exc)
        return {
            "identifier": identifier,
            "question_id": qid,
            "remaining": None,
            "state_changed": False,
            "error": "specs_unavailable",
        }
    if item is None:
        raise HTTPException(status_code=404, detail="story not found")

    blocked = list(item.get("blocked_questions") or [])
    answered = next(
        (q for q in blocked if isinstance(q, dict) and q.get("id") == qid), None
    )
    remaining = [q for q in blocked if not (isinstance(q, dict) and q.get("id") == qid)]
    fields = {key: value for key, value in item.items() if key not in ("app", "id")}
    fields["blocked_questions"] = remaining
    fields["updated_at"] = _now()
    persisted = True
    try:
        await clio_client.put_item("po", f"specs:{identifier}", **fields)
        logger.info(
            "answered blocked question %s on %s; %d remaining",
            qid,
            identifier,
            len(remaining),
        )
    except Exception as exc:  # noqa: BLE001 — handled fail-soft
        logger.error(
            "failed to persist answer for %s question %s: %s",
            identifier,
            qid,
            exc,
        )
        persisted = False

    answer_text = body.option_id or (body.free_text or "").strip()
    question_text = (answered or {}).get("text") if isinstance(answered, dict) else None
    comment_body = f"Answer to blocked question {qid}"
    if question_text:
        comment_body += f" ({question_text})"
    comment_body += f": {answer_text}"
    await _append_answer_comment(identifier, comment_body)

    state_changed = False
    if persisted and not remaining:
        state_changed = await _move_to_todo_after_questions_cleared(
            identifier, remaining
        )
    return {
        "identifier": identifier,
        "question_id": qid,
        "remaining": len(remaining),
        "state_changed": state_changed,
    }


@app.post(
    "/internal/stories/{id}/questions/{qid}/answer",
    tags=["internal"],
    dependencies=[Depends(require_internal)],
)
async def internal_answer_blocked_question(id: str, qid: str, body: AnswerRequest):
    payload = AnswerPayload(option_id=body.option_id, free_text=body.text)
    return await answer_blocked_question(id, qid, payload)


def build_blocked_questions_payload(questions: list) -> list[dict]:
    """Build the blocked_questions KV payload from models or dicts."""
    payload: list[dict] = []
    for question in questions:
        if hasattr(question, "model_dump"):
            payload.append(question.model_dump())
        elif isinstance(question, dict):
            payload.append(dict(question))
        else:
            raise TypeError("blocked question must be a mapping or model")
    return payload


async def publish_blocked_questions(identifier: str, questions: list) -> dict:
    """Write blocked_questions to the story's specs KV via po.set_story_specs."""
    payload = build_blocked_questions_payload(questions)
    result = await po.set_story_specs(identifier, blocked_questions=payload)
    logger.info("stored %d blocked questions for %s", len(payload), identifier)
    return result


@app.post(
    "/internal/stories/{id}/questions",
    tags=["internal"],
    dependencies=[Depends(require_internal)],
)
async def internal_post_story_questions(id: str, body: BlockedQuestionsRequest):
    questions = body.questions
    result = await publish_blocked_questions(id, questions)
    try:
        await add_comment(id, format_clarification_comment(questions))
    except Exception as exc:  # noqa: BLE001 — comment post is optional
        logger.error("failed to post clarification comment for %s: %s", id, exc)
    try:
        await update_state(id, "Blocked")
    except Exception as exc:  # noqa: BLE001 — state update is optional
        logger.error("failed to set %s to Blocked after posting questions: %s", id, exc)
    return result


def build_retro_story_description(report: dict) -> str:
    """Render the retro metrics block and qualitative bullets for a story."""
    metrics = report.get("metrics") or {}
    lines = [
        "## Metrics",
        f"- Groomed: {report.get('groomed', metrics.get('groomed', 0))}",
        f"- Completed: {report.get('completed', metrics.get('completed', 0))}",
        f"- QA pass: {report.get('qa_pass', metrics.get('qa_pass', 0))}",
        f"- QA fail: {report.get('qa_fail', metrics.get('qa_fail', 0))}",
    ]
    note = report.get("line")
    if note:
        lines.append(f"- Note: {note}")
    for label, keys in (
        ("Median grooming duration", ("median_grooming_duration", "grooming_median")),
        ("Mean grooming duration", ("mean_grooming_duration", "grooming_mean")),
        ("Median cycle duration", ("median_cycle_duration", "cycle_median")),
        ("Mean cycle duration", ("mean_cycle_duration", "cycle_mean")),
        ("Rework count", ("rework", "rework_count")),
        ("QA reviewer present", ("qa_reviewer_present",)),
        ("QA evidence present", ("qa_evidence_present",)),
    ):
        value = next(
            (
                value
                for source in (report, metrics)
                for key in keys
                if (value := source.get(key)) is not None
            ),
            None,
        )
        if value is not None:
            lines.append(f"- {label}: {value}")
    for label, key in (
        ("Lane throughput", "lane_throughput"),
        ("Priority mix", "priority_mix"),
    ):
        values = report.get(key) or metrics.get(key)
        if isinstance(values, dict) and values:
            items = ", ".join(f"{key}={value}" for key, value in sorted(values.items()))
            lines.append(f"- {label}: {items}")
    lines.append("")
    for heading, key in (
        ("What went well", "went_well"),
        ("What went wrong", "went_wrong"),
    ):
        lines.append(f"## {heading}")
        items = report.get(key) or []
        if items:
            lines.extend(f"- {item}" for item in items)
        else:
            lines.append("- no data")
        lines.append("")
    return "\n".join(lines)


async def create_daily_retro_story(
    day: date | None = None, report: dict | None = None
) -> dict:
    """Create or update today's retro story with metrics and qualitative bullets."""
    target_day = day or date.today()
    if report is None:
        report = retro.build_retro_report(day=target_day.isoformat())
    description = build_retro_story_description(report)
    result = await retro.publish_daily_retro(target_day, description)
    return {**result, "description": description}


_RETRO_QUALITATIVE_SECTIONS = {
    "What went well": ("went_well", "what_went_well", "well", "keep_doing"),
    "What did not go well": (
        "went_wrong",
        "what_went_wrong",
        "wrong",
        "did_not_go_well",
    ),
    "Action items": ("action_items", "actions", "try_next"),
    "Shout-outs": ("shout_outs", "shouts", "thanks"),
}
_RETRO_NON_METRIC_KEYS = {
    "metrics",
    "metrics_block",
    "day",
    "line",
    "no_data",
    "qualitative",
    "bullets",
    "qualitative_bullets",
    "labels",
    "priority",
} | {key for aliases in _RETRO_QUALITATIVE_SECTIONS.values() for key in aliases}


def _retro_bullet_items(value: Any) -> list[str]:
    """Normalize a mapping, sequence, or string into non-empty bullet text."""
    if isinstance(value, dict):
        return [
            f"{key}: {item}"
            for key, item in sorted(value.items())
            if item not in (None, "", [], (), {})
        ]
    if isinstance(value, (list, tuple)):
        return [str(item) for item in value if item not in (None, "", [], (), {})]
    if isinstance(value, str) and value.strip():
        return [value]
    return []


def _format_retro_metrics_block(report: dict[str, Any]) -> str:
    """Format explicit metrics or use the report's top-level metrics."""
    items = _retro_bullet_items(report.get("metrics")) or _retro_bullet_items(
        report.get("metrics_block")
    )
    if not items:
        items = _retro_bullet_items(
            {
                key: value
                for key, value in report.items()
                if key not in _RETRO_NON_METRIC_KEYS
            }
        )
    note = report.get("line", "no data" if report.get("no_data") else "")
    if note or not items:
        items.append(note or "no data")
    return "\n".join(["## Metrics", *(f"- {item}" for item in items)])


def _format_retro_qualitative_bullets(report: dict[str, Any]) -> str:
    """Format the four retro sections from top-level and nested observations."""
    qualitative = report.get("qualitative")
    sources = (report, qualitative) if isinstance(qualitative, dict) else (report,)
    sections = []
    for heading, aliases in _RETRO_QUALITATIVE_SECTIONS.items():
        items = [
            item
            for source in sources
            for alias in aliases
            for item in _retro_bullet_items(source.get(alias))
        ]
        if not items and heading == "What went well":
            items = _retro_bullet_items(report.get("bullets"))
            if "bullets" not in report and not any(
                alias in source for source in sources for alias in aliases
            ):
                items = _retro_bullet_items(report.get("qualitative_bullets"))
        sections.append(
            "\n".join(
                [f"## {heading}", *(f"- {item}" for item in items or ["no data"])]
            )
        )
    return "\n\n".join(sections)


def build_qa_results(issues: list[Any] | None) -> list[dict[str, Any]]:
    """Build QA result entries with reviewer_present/evidence_present flags.

    Flags are derived from the actual persisted ``qa_reviewer`` and
    ``qa_evidence`` fields via the shared QAResult/reviewer_present/
    evidence_present helpers — never inferred from status or free text.
    """
    results: list[dict[str, Any]] = []
    for issue in issues or []:
        if not isinstance(issue, dict):
            continue
        verdict = issue.get("qa_verdict", issue.get("status"))
        if not isinstance(verdict, str) or not verdict.strip():
            continue
        reviewer = issue.get("qa_reviewer") or issue.get("reviewer")
        evidence_url = retro._qa_evidence_url(
            issue.get("qa_evidence", issue.get("evidence"))
        )
        entry = QAResult(
            identifier=issue.get("identifier"),
            status=verdict,
            qa_verdict=verdict,
            reviewer=reviewer,
            qa_reviewer=reviewer,
            evidence_url=evidence_url,
        ).model_dump()
        results.append(entry)
    return results


async def build_retro_report(day: date | str | None = None) -> dict[str, Any]:
    """Build the daily retro report skeleton with a metrics block and qualitative bullets."""
    report_day = (
        day.isoformat() if isinstance(day, date) else (day or date.today().isoformat())
    )
    try:
        issues = await mnemosyne_client.get_issues()
    except (
        Exception
    ) as exc:  # noqa: BLE001 — retro report must survive upstream failure
        logger.error("failed to read Mnemosyne issues for retro report: %s", exc)
        issues = []
    try:
        issue_history = await mnemosyne_client.get_issue_history()
    except (
        Exception
    ) as exc:  # noqa: BLE001 — retro report must survive upstream failure
        logger.error("failed to read Mnemosyne issue history for retro report: %s", exc)
        issue_history = []
    try:
        comments = await mnemosyne_client.get_issue_comments()
    except (
        Exception
    ) as exc:  # noqa: BLE001 — retro report must survive upstream failure
        logger.error("failed to read Mnemosyne comments for retro report: %s", exc)
        comments = []
    try:
        timestamps = await mnemosyne_client.get_issue_timestamps()
    except (
        Exception
    ) as exc:  # noqa: BLE001 — retro report must survive upstream failure
        logger.error("failed to read Mnemosyne timestamps for retro report: %s", exc)
        timestamps = []
    try:
        qa_verdict = await mnemosyne_client.get_qa_verdict(issues)
    except Exception as exc:  # noqa: BLE001 — retro report must survive failure
        logger.error("failed to read qa_verdict for retro report: %s", exc)
        qa_verdict = []
    try:
        qa_reviewer = await mnemosyne_client.get_qa_reviewer(issues)
    except Exception as exc:  # noqa: BLE001 — retro report must survive failure
        logger.error("failed to read qa_reviewer for retro report: %s", exc)
        qa_reviewer = []
    try:
        qa_evidence = await mnemosyne_client.get_qa_evidence(issues)
    except Exception as exc:  # noqa: BLE001 — retro report must survive failure
        logger.error("failed to read qa_evidence for retro report: %s", exc)
        qa_evidence = []
    try:
        labels = await mnemosyne_client.get_labels()
    except (
        Exception
    ) as exc:  # noqa: BLE001 — retro report must survive upstream failure
        logger.error("failed to read Mnemosyne labels for retro report: %s", exc)
        labels = []
    try:
        priority = await mnemosyne_client.get_priority()
    except (
        Exception
    ) as exc:  # noqa: BLE001 — retro report must survive upstream failure
        logger.error("failed to read Mnemosyne priority for retro report: %s", exc)
        priority = None
    base = (
        retro.build_retro_report(
            issues=issues,
            history=issue_history,
            comments=comments,
            timestamps=timestamps,
            day=report_day,
        )
        or {}
    )
    metrics = {
        key: value
        for key, value in base.items()
        if key not in _RETRO_NON_METRIC_KEYS
        and isinstance(value, (int, float, str, bool))
        and value is not None
    }
    if not metrics:
        metrics = {"groomed": 0, "completed": 0}
    if base.get("priority_mix"):
        metrics["priority_mix"] = base["priority_mix"]
    bullets = _retro_bullet_items(
        base.get("bullets") or base.get("qualitative_bullets")
    )
    lane_throughput = base.get("lane_throughput")
    if not isinstance(lane_throughput, dict):
        lane_throughput = retro.compute_lane_throughput(
            issues=issues,
            history=issue_history,
            day=report_day,
            timestamps=timestamps,
        )
    if lane_throughput:
        metrics["lane_throughput"] = lane_throughput
    base_qa_results = base.get("qa_results")
    has_base_qa_results = isinstance(base_qa_results, list)
    qa_results = base_qa_results if has_base_qa_results else build_qa_results(issues)
    qa_pass, qa_fail = tally_qa_results(qa_results)
    if has_base_qa_results:
        metrics.update(qa_pass=qa_pass, qa_fail=qa_fail)
    report = {
        "day": report_day,
        "metrics": metrics,
        "lane_throughput": lane_throughput,
        "bullets": bullets,
        "qa_verdict": qa_verdict,
        "qa_reviewer": qa_reviewer,
        "qa_evidence": qa_evidence,
        "labels": labels,
        "priority": priority,
        "qa_pass": qa_pass,
        "qa_fail": qa_fail,
        "qa_results": qa_results,
    }
    if "priority_mix" in metrics:
        report["priority_mix"] = metrics["priority_mix"]
    for key in ("went_well", "went_wrong", "line", "no_data"):
        if key in base:
            report[key] = base[key]
    return report


def build_retro_story_payload(
    report: dict[str, Any] | date | str | None = None,
    day: date | str | dict[str, Any] | None = None,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Compose a daily Clio retro story with metrics and qualitative bullets.

    Accepts either the report or the day as the first positional argument.
    Defaults to today's title and a shared ISO creation/update timestamp.
    Pass day and now to make the title and timestamp deterministic.
    """
    if isinstance(report, (date, str)) and (day is None or isinstance(day, dict)):
        report, day = day, report
    if isinstance(day, dict):
        raise TypeError("A report dict in the second argument requires a day first")
    title = (
        f"Retro — {day}"
        if isinstance(day, str)
        else retro.retro_title(day or date.today())
    )
    timestamp = now or datetime.now(timezone.utc)
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)
    iso_timestamp = timestamp.isoformat()
    report = report if isinstance(report, dict) else {}
    description = "\n\n".join(
        (_format_retro_metrics_block(report), _format_retro_qualitative_bullets(report))
    )
    return {
        "title": title,
        "labels": [retro.RETRO_LABEL],
        "created_at": iso_timestamp,
        "updated_at": iso_timestamp,
        "description": description,
    }


async def require_retro_daily_auth(
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    hestia_api_key: str | None = Header(default=None, alias="HESTIA_API_KEY"),
) -> None:
    """Require the HESTIA_API_KEY on retro internal routes; 401 when missing/invalid."""
    provided = x_api_key or hestia_api_key
    candidates = [
        key for key in (settings.api_key, os.environ.get("HESTIA_API_KEY")) if key
    ]
    if (
        not provided
        or not candidates
        or not any(
            hmac.compare_digest(provided.encode(), candidate.encode())
            for candidate in candidates
        )
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="invalid or missing HESTIA_API_KEY",
        )


async def persist_retro_story(app: str, id_: str, payload: dict[str, object]) -> str:
    """Persist a daily retro story payload via Clio KV put_item keyed by app+id.

    Returns the created/updated story identifier and logs creation with logger.info.
    """
    item = await clio_client.put_item(app, id_, **payload)
    identifier = str(item.get("id") or id_) if isinstance(item, dict) else id_
    logger.info("created daily retro story %s in app %s", identifier, app)
    return identifier


@app.post(
    "/internal/retro/daily",
    tags=["internal"],
    dependencies=[Depends(require_retro_daily_auth)],
)
async def internal_retro_daily(
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    hestia_api_key: str | None = Header(default=None, alias="HESTIA_API_KEY"),
) -> dict:
    """Service-to-service daily retro pass (idempotent daily retro story write)."""
    provided = x_api_key or hestia_api_key
    try:
        report = await retro.run_retro_daily(api_key=provided)
        target_day = (
            date.fromisoformat(report["day"]) if report.get("day") else date.today()
        )
        story = await create_daily_retro_story(day=target_day, report=report)
        return {**report, "story": story}
    except Exception as exc:
        logger.error("internal retro daily failed: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post(
    "/api/v1/internal/import-linear",
    tags=["internal"],
    dependencies=[Depends(require_internal)],
)
async def internal_import_linear():
    """Service-to-service Linear -> Mnemosyne import + verification (one-shot Job)."""
    try:
        return await run_import_and_verify()
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.get(
    "/api/v1/story-features",
    response_model=StoryFeaturesResponse,
    tags=["story-features"],
    dependencies=[Depends(require_admin)],
)
async def list_story_features_endpoint():
    """Return the story->feature mapping."""
    try:
        mapping = await list_story_features()
        return StoryFeaturesResponse(mapping=mapping)
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.get(
    "/api/v1/story-features/rollup",
    response_model=StoryFeatureRollupResponse,
    tags=["story-features"],
    dependencies=[Depends(require_admin)],
)
async def story_features_rollup():
    """Return per-feature done/total from the persisted classifier."""
    try:
        result = await rollup_story_features()
        return StoryFeatureRollupResponse(**result)
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.get(
    "/api/v1/story-features/{feature}/stories",
    response_model=StoryFeatureStoriesResponse,
    tags=["story-features"],
    dependencies=[Depends(require_admin)],
)
async def story_feature_stories(feature: str):
    """Return the stories contributing to a feature rollup."""
    try:
        stories = await feature_stories(feature)
        return StoryFeatureStoriesResponse(
            items=[StoryFeatureStory(**story) for story in stories]
        )
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.get(
    "/api/v1/features",
    response_model=FeatureCatalogListResponse,
    tags=["features"],
    dependencies=[Depends(require_admin)],
)
async def list_features():
    """Return the feature catalog (curated base + rollup/wiki enrichment)."""
    entries = await build_feature_catalog()
    return FeatureCatalogListResponse(
        items=[FeatureCatalogEntry(**entry) for entry in entries]
    )


@app.get(
    "/api/v1/features/{key}",
    response_model=FeatureCatalogEntry,
    tags=["features"],
    dependencies=[Depends(require_admin)],
)
async def get_feature(key: str):
    """Return one feature catalog entry by slug key."""
    entries = await build_feature_catalog()
    for entry in entries:
        if entry["key"] == key:
            return FeatureCatalogEntry(**entry)
    raise HTTPException(status_code=404, detail=f"feature {key} not found")


@app.post(
    "/api/v1/features",
    response_model=FeatureCatalogEntry,
    tags=["features"],
    dependencies=[Depends(require_admin)],
)
async def upsert_feature(body: FeatureCatalogUpsertRequest):
    """Create or update a feature catalog entry (self-improving PO).

    Lets the Product Owner define a new category (e.g. Governance) and have it
    surface in the feature catalog and story classification without a code
    change.
    """
    fields = body.model_dump(exclude_none=True)
    key = fields.pop("key")
    try:
        stored = await upsert_feature_catalog_entry({"id": key, **fields})
        return FeatureCatalogEntry(
            key=key,
            name=stored.get("name") or key,
            description=stored.get("description") or "",
            status=stored.get("status") or "live",
            owning_agent=stored.get("owning_agent") or "",
            canonical_feature_key=stored.get("canonical_feature_key"),
            aliases=stored.get("aliases") or [],
            docs_slug=stored.get("docs_slug"),
            routes=stored.get("routes") or [],
            api_endpoints=stored.get("api_endpoints") or [],
            source="manual",
        )
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


# ─── Oracle (business decision-maker) ────────


@app.get(
    "/api/v1/oracle/guidelines",
    response_model=GuidelineListResponse,
    tags=["oracle"],
    dependencies=[Depends(require_admin)],
)
async def oracle_list_guidelines():
    """List Oracle decision guidelines."""
    try:
        items = await list_guidelines()
        return GuidelineListResponse(items=[Guideline(**g) for g in items])
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.post(
    "/api/v1/oracle/guidelines",
    response_model=Guideline,
    tags=["oracle"],
    dependencies=[Depends(require_admin)],
)
async def oracle_upsert_guideline(body: GuidelineUpsertRequest):
    """Create or update a decision guideline."""
    try:
        return Guideline(**await upsert_guideline(body.model_dump()))
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.get(
    "/api/v1/oracle/guidelines/{guideline_id}",
    response_model=Guideline,
    tags=["oracle"],
    dependencies=[Depends(require_admin)],
)
async def oracle_get_guideline(guideline_id: str):
    """Fetch a single guideline by id."""
    try:
        item = await get_guideline(guideline_id)
        if item is None:
            raise HTTPException(status_code=404, detail="guideline not found")
        return Guideline(**item)
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.delete(
    "/api/v1/oracle/guidelines/{guideline_id}",
    tags=["oracle"],
    dependencies=[Depends(require_admin)],
)
async def oracle_delete_guideline(guideline_id: str):
    """Delete a guideline."""
    try:
        if not await delete_guideline(guideline_id):
            raise HTTPException(status_code=404, detail="guideline not found")
        return {"deleted": True, "id": guideline_id}
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.post(
    "/api/v1/oracle/query",
    response_model=OracleDecisionResponse,
    tags=["oracle"],
    dependencies=[Depends(require_admin)],
)
async def oracle_query(body: OracleQueryRequest):
    """Ask the Oracle a business question; returns a guideline-grounded decision."""
    try:
        return OracleDecisionResponse(
            decision=OracleDecision(
                **await query_oracle(body.question, profile=body.profile)
            )
        )
    except UnknownScopeProfileError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.get(
    "/api/v1/oracle/focus",
    response_model=OracleFocusResponse,
    tags=["oracle"],
    dependencies=[Depends(require_admin)],
)
async def oracle_focus_endpoint():
    """Summarize the Oracle's current business focus."""
    try:
        result = await oracle_focus()
        return OracleFocusResponse(**result)
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.post(
    "/api/v1/oracle/focus",
    response_model=OracleFocusChatResponse,
    tags=["oracle"],
    dependencies=[Depends(require_admin)],
)
async def oracle_set_focus(body: OracleFocusChatRequest):
    """Apply a Product Owner focus/defocus instruction."""
    try:
        result = await focus_chat(body.message)
        return OracleFocusChatResponse(**result)
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.get(
    "/api/v1/oracle/focus-areas",
    response_model=FocusAreasResponse,
    tags=["oracle"],
    dependencies=[Depends(require_admin)],
)
async def oracle_list_focus_areas(profile: str | None = Query(None)):
    try:
        return FocusAreasResponse(**await list_focus_areas(profile=profile))
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.post(
    "/api/v1/oracle/focus-areas",
    response_model=FocusAreasResponse,
    tags=["oracle"],
    dependencies=[Depends(require_admin)],
)
async def oracle_add_focus_area(body: FocusAreaAddRequest):
    try:
        return FocusAreasResponse(
            **await add_focus_area(
                body.name, body.feature, profile=body.profile, actor=body.actor
            )
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.post(
    "/api/v1/oracle/focus-areas/activate",
    response_model=FocusAreasResponse,
    tags=["oracle"],
    dependencies=[Depends(require_admin)],
)
async def oracle_activate_focus_area(body: FocusAreaActivateRequest):
    try:
        return FocusAreasResponse(
            **await activate_focus_area(
                body.name, body.feature, profile=body.profile, actor=body.actor
            )
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.post(
    "/api/v1/oracle/focus-areas/delete",
    response_model=FocusAreasResponse,
    tags=["oracle"],
    dependencies=[Depends(require_admin)],
)
@app.delete(
    "/api/v1/oracle/focus-areas",
    response_model=FocusAreasResponse,
    tags=["oracle"],
    dependencies=[Depends(require_admin)],
)
async def oracle_delete_focus_area(body: FocusAreaDeleteRequest):
    try:
        return FocusAreasResponse(
            **await delete_focus_area(body.name, profile=body.profile, actor=body.actor)
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.post(
    "/api/v1/oracle/focus-areas/clear",
    response_model=FocusAreasResponse,
    tags=["oracle"],
    dependencies=[Depends(require_admin)],
)
async def oracle_clear_active_focus(body: FocusAreaClearRequest | None = None):
    try:
        return FocusAreasResponse(
            **await clear_active_focus(
                profile=body.profile if body else None,
                actor=body.actor if body else "admin",
            )
        )
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.post(
    "/api/v1/oracle/focus-areas/derive",
    response_model=FocusAreasResponse,
    tags=["oracle"],
    dependencies=[Depends(require_admin)],
)
async def oracle_derive_focus_areas(body: FocusAreaDeriveRequest | None = None):
    profile = (body.profile if body else None) or "admin"
    actor = body.actor if body else "admin"
    try:
        return FocusAreasResponse(**await derive_profile_focus(profile, actor=actor))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.get(
    "/api/v1/oracle/gap-report",
    response_model=GapReportResponse,
    tags=["oracle"],
    dependencies=[Depends(require_admin)],
)
async def oracle_gap_report():
    """Generate a gap report comparing the current backlog against the Oracle baseline."""
    try:
        result = await gap_report()
        return GapReportResponse(
            gaps=[GapItem(**g) for g in result["gaps"]],
            baseline=[Guideline(**b) for b in result["baseline"]],
        )
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.post(
    "/api/v1/oracle/improve",
    response_model=list[Proposal],
    tags=["oracle"],
    dependencies=[Depends(require_admin)],
)
async def oracle_improve():
    """Ask the Oracle to propose improvements to its own guidelines (pending approval)."""
    try:
        result = await propose_improvements()
        return [Proposal(**p) for p in result]
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.get(
    "/api/v1/oracle/proposals",
    response_model=ProposalListResponse,
    tags=["oracle"],
    dependencies=[Depends(require_admin)],
)
async def oracle_list_proposals():
    """List pending/processed improvement proposals."""
    try:
        result = await list_proposals()
        return ProposalListResponse(items=[Proposal(**p) for p in result])
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.post(
    "/api/v1/oracle/proposals/{proposal_id}/approve",
    response_model=Proposal,
    tags=["oracle"],
    dependencies=[Depends(require_admin)],
)
async def oracle_approve_proposal(proposal_id: str):
    """Approve a proposal — applies the guideline and updates the wiki."""
    try:
        result = await apply_proposal(proposal_id, True)
        if result is None:
            raise HTTPException(status_code=404, detail="proposal not found")
        return Proposal(**result)
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.post(
    "/api/v1/oracle/proposals/{proposal_id}/reject",
    response_model=Proposal,
    tags=["oracle"],
    dependencies=[Depends(require_admin)],
)
async def oracle_reject_proposal(proposal_id: str):
    """Reject a proposal without applying it."""
    try:
        result = await apply_proposal(proposal_id, False)
        if result is None:
            raise HTTPException(status_code=404, detail="proposal not found")
        return Proposal(**result)
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.get(
    "/api/v1/oracle/decisions",
    response_model=list[OracleDecision],
    tags=["oracle"],
    dependencies=[Depends(require_admin)],
)
async def oracle_list_decisions():
    """List past Oracle decisions (newest first)."""
    try:
        items = await list_decisions()
        return [OracleDecision(**d) for d in items]
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.post(
    "/api/v1/oracle/decisions/{decision_id}/feedback",
    response_model=OracleDecision,
    tags=["oracle"],
    dependencies=[Depends(require_admin)],
)
async def oracle_flag_decision(decision_id: str, correct: bool, note: str = ""):
    """Flag an Oracle decision as correct/incorrect (feedback loop + audit trail)."""
    try:
        updated = await flag_decision(decision_id, correct, note)
        if updated is None:
            raise HTTPException(status_code=404, detail="decision not found")
        return OracleDecision(**updated)
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.get(
    "/api/v1/oracle/questions",
    response_model=OracleQuestionListResponse,
    tags=["oracle"],
    dependencies=[Depends(require_admin)],
)
async def oracle_list_questions():
    try:
        return OracleQuestionListResponse(
            items=[OracleQuestion(**q) for q in await list_questions()]
        )
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.post(
    "/api/v1/oracle/questions",
    response_model=OracleQuestion,
    tags=["oracle"],
    dependencies=[Depends(require_admin)],
)
async def oracle_ask_question(body: OracleQuestionRequest):
    try:
        return OracleQuestion(**await ask_question(body.question))
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.post(
    "/api/v1/oracle/questions/{question_id}/answer",
    response_model=OracleQuestion,
    tags=["oracle"],
    dependencies=[Depends(require_admin)],
)
async def oracle_answer_question(question_id: str, body: OracleAnswerRequest):
    try:
        result = await answer_question(question_id, body.answer)
        if result is None:
            raise HTTPException(status_code=404, detail="question not found")
        return OracleQuestion(**result)
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.post(
    "/api/v1/oracle/digest",
    response_model=OracleDigestResponse,
    tags=["oracle"],
    dependencies=[Depends(require_admin)],
)
async def oracle_digest():
    try:
        return OracleDigestResponse(**await digest_po_updates())
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


class HubKnowledgePublishRequest(BaseModel):
    """Request body for publishing a hub knowledge item."""

    id: str | None = None
    title: str
    content: str = ""
    tags: list[str] = []
    metadata: dict[str, Any] = {}


class HubKnowledgePublishResponse(BaseModel):
    """Response returned after publishing a hub knowledge item."""

    item: dict[str, Any]
    context_available: bool = False


@app.get(
    "/api/v1/hub/knowledge",
    tags=["hub"],
    dependencies=[Depends(require_admin)],
)
async def hub_browse_knowledge() -> dict[str, Any]:
    """Browse hub knowledge items with optional Oracle knowledge context."""
    try:
        context = await get_knowledge_context() or ""
    except Exception as exc:
        logger.error("hub browse: failed to load knowledge context: %s", exc)
        context = ""
    items: list[dict[str, Any]] = []
    if context:
        items.append(
            {
                "id": "oracle-knowledge",
                "title": "Oracle knowledge",
                "content": context,
                "tags": ["oracle"],
                "created_at": "",
                "updated_at": "",
            }
        )
    return {"items": items, "total": len(items), "context": context}


@app.post(
    "/api/v1/hub/knowledge/publish",
    response_model=HubKnowledgePublishResponse,
    tags=["hub"],
    summary="Publish a hub knowledge item",
    description="Publish a knowledge item to the hub (Cognito admin bearer required).",
    operation_id="publish_hub_knowledge",
    dependencies=[Depends(require_admin)],
    openapi_extra={"security": [{"CognitoOAuth2": []}]},
)
async def hub_publish_knowledge(
    body: HubKnowledgePublishRequest,
) -> HubKnowledgePublishResponse:
    """Publish a hub knowledge item with optional Oracle knowledge context."""
    try:
        context = await get_knowledge_context() or ""
    except Exception as exc:
        logger.error("hub publish: failed to load knowledge context: %s", exc)
        context = ""
    item = {
        "id": body.id or "hub-knowledge",
        "title": body.title,
        "content": body.content,
        "tags": list(body.tags),
        "metadata": dict(body.metadata),
    }
    logger.info("hub publish: published %s", item["id"])
    return HubKnowledgePublishResponse(item=item, context_available=bool(context))


@app.get(
    "/api/v1/oracle/knowledge",
    response_model=OracleKnowledgeResponse,
    tags=["oracle"],
    dependencies=[Depends(require_admin)],
)
async def oracle_get_knowledge():
    try:
        return OracleKnowledgeResponse(**await get_knowledge())
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.get(
    "/api/v1/oracle/scope",
    response_model=OracleScope,
    tags=["oracle"],
    dependencies=[Depends(require_admin)],
)
async def oracle_get_scope(profile: str | None = Query(None)):
    """Return the current (editable, versioned) Oracle scope."""
    try:
        return OracleScope(**await get_scope(profile))
    except UnknownScopeProfileError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.put(
    "/api/v1/oracle/scope",
    response_model=OracleScope,
    tags=["oracle"],
    dependencies=[Depends(require_admin)],
)
async def oracle_update_scope(
    body: OracleScopeUpdateRequest, profile: str | None = Query(None)
):
    """Update the Oracle scope (creates a new version; optional optimistic concurrency)."""
    try:
        return OracleScope(
            **await set_scope(
                body.scope_text,
                body.in_scope,
                body.out_of_scope,
                expected_version=body.expected_version,
                profile=profile,
            )
        )
    except UnknownScopeProfileError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ScopeVersionConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except ScopeConflictError as exc:
        raise HTTPException(
            status_code=409,
            detail=ScopeValidationError(
                conflicts=[ScopeConflict(**c) for c in exc.conflicts],
                message=exc.message,
            ).model_dump(),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.patch(
    "/api/v1/oracle/scope",
    response_model=OracleScope,
    tags=["oracle"],
    dependencies=[Depends(require_admin)],
)
async def oracle_patch_scope(
    body: OracleScopePatchRequest, profile: str | None = Query(None)
):
    """Partially update the Oracle scope (merges provided fields; creates a new version)."""
    try:
        return OracleScope(
            **await patch_scope(
                body.scope_text,
                body.in_scope,
                body.out_of_scope,
                expected_version=body.expected_version,
                profile=profile,
            )
        )
    except UnknownScopeProfileError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ScopeVersionConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except ScopeConflictError as exc:
        raise HTTPException(
            status_code=409,
            detail=ScopeValidationError(
                conflicts=[ScopeConflict(**c) for c in exc.conflicts],
                message=exc.message,
            ).model_dump(),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


# ─── Oracle scope versioning & audit (COM-784) ───


@app.get(
    "/api/v1/oracle/scope/versions",
    response_model=OracleScopeVersionListResponse,
    dependencies=[Depends(require_admin)],
    tags=["oracle"],
)
async def get_oracle_scope_versions(
    profile: str | None = Query(None),
) -> OracleScopeVersionListResponse:
    """Return the current Oracle scope and its version history."""
    try:
        vals = await list_versions(profile)
        return OracleScopeVersionListResponse(
            items=[OracleScopeVersion(**v) for v in vals]
        )
    except UnknownScopeProfileError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.get(
    "/api/v1/oracle/scope/audit",
    response_model=ScopeAuditEventListResponse,
    dependencies=[Depends(require_admin)],
    tags=["oracle"],
)
async def get_oracle_scope_audit(
    limit: int = Query(50, ge=1, le=200),
    profile: str | None = Query(None),
) -> ScopeAuditEventListResponse:
    """Return recent applied Oracle scope changes and duplicate flag decisions."""
    try:
        events = (
            await list_audit_events(limit)
            if profile is None
            else await list_audit_events(limit, profile=profile)
        )
        return ScopeAuditEventListResponse(
            items=[ScopeAuditEvent(**event) for event in events]
        )
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.get(
    "/api/v1/scope-events",
    response_model=ScopeChangeEventListResponse,
    dependencies=[Depends(require_admin)],
    tags=["oracle"],
)
async def get_scope_change_events(
    limit: int = Query(50, ge=1, le=200),
    profile: str | None = Query(None),
) -> ScopeChangeEventListResponse:
    """Return recent scope-change events and downstream propagation results."""
    try:
        events = await list_scope_change_events(limit, profile=profile)
        return ScopeChangeEventListResponse(
            items=[ScopeChangeEvent(**event) for event in events],
            total=len(events),
        )
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.get(
    "/api/v1/oracle/scope/versions/{version}",
    response_model=OracleScopeVersion,
    dependencies=[Depends(require_admin)],
    tags=["oracle"],
)
async def get_oracle_scope_version(
    version: int, profile: str | None = Query(None)
) -> OracleScopeVersion:
    """Return a specific Oracle scope version."""
    try:
        v = await get_version(version, profile)
        if v is None:
            raise HTTPException(
                status_code=404,
                detail=f"version {version} not found",
            )
        return OracleScopeVersion(**v)
    except UnknownScopeProfileError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.get(
    "/api/v1/oracle/scope/diff",
    response_model=OracleScopeDiff,
    dependencies=[Depends(require_admin)],
    tags=["oracle"],
)
async def diff_oracle_scope_versions(
    a: int = Query(...),
    b: int = Query(...),
    profile: str | None = Query(None),
) -> OracleScopeDiff:
    """Return the diff between two Oracle scope versions."""
    try:
        d = await diff_versions(a, b, profile)
        if d is None:
            raise HTTPException(
                status_code=404,
                detail="one or both versions not found",
            )
        return OracleScopeDiff.model_validate(
            {
                "from": d["from"],
                "to": d["to"],
                "scope_text_changed": d["scope_text"]["changed"],
                "scope_text_unified": d["scope_text"]["unified"],
                "in_scope_added": d["in_scope"]["added"],
                "in_scope_removed": d["in_scope"]["removed"],
                "out_of_scope_added": d["out_of_scope"]["added"],
                "out_of_scope_removed": d["out_of_scope"]["removed"],
            }
        )
    except UnknownScopeProfileError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.post(
    "/api/v1/oracle/scope/rollback",
    response_model=OracleScope,
    dependencies=[Depends(require_admin)],
    tags=["oracle"],
)
async def rollback_oracle_scope(
    body: OracleScopeRollbackRequest,
    profile: str | None = Query(None),
) -> OracleScope:
    """Rollback the Oracle scope to a previous version."""
    try:
        result = await rollback_scope(
            body.version, body.updated_by, body.reason, profile=profile
        )
        return OracleScope(**result)
    except UnknownScopeProfileError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ScopeVersionConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ScopeConflictError as exc:
        raise HTTPException(
            status_code=409,
            detail=ScopeValidationError(
                conflicts=[ScopeConflict(**c) for c in exc.conflicts],
                message=exc.message,
            ).model_dump(),
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.get(
    "/api/v1/oracle/scope/drift",
    response_model=ScopeDriftResponse,
    tags=["oracle"],
    dependencies=[Depends(require_admin)],
)
async def oracle_scope_drift() -> ScopeDriftResponse:
    """Return declared-scope-vs-classifier drift findings (propose-only, read-only)."""
    result = await run_scope_drift_check()
    return ScopeDriftResponse(
        scope_version=result["scope_version"],
        total_classified_stories=result["total_classified_stories"],
        dormant_features=[
            ScopeDriftDormantFeature(**item) for item in result["dormant_features"]
        ],
        out_of_scope_stories=[
            ScopeDriftStory(**item) for item in result["out_of_scope_stories"]
        ],
        error=result.get("error"),
    )


@app.get(
    "/api/v1/oracle/scope/profiles/drift",
    response_model=ScopeProfileDriftResponse,
    tags=["oracle"],
    dependencies=[Depends(require_admin)],
)
async def oracle_scope_profile_drift() -> ScopeProfileDriftResponse:
    """Return per-profile scope drift flags against the active backlog (read-only)."""
    result = await run_profile_drift_check()
    return ScopeProfileDriftResponse(
        profiles=[ScopeProfileDrift(**item) for item in result["profiles"]],
        total_classified_stories=result["total_classified_stories"],
        error=result.get("error"),
    )


@app.get(
    "/api/v1/oracle/scope/profiles/health",
    response_model=ScopeProfileHealthResponse,
    tags=["oracle"],
    dependencies=[Depends(require_admin)],
)
async def oracle_scope_profile_health() -> ScopeProfileHealthResponse:
    """Return health warnings for scope profile catalog references (read-only)."""
    result = await run_profile_health_check()
    return ScopeProfileHealthResponse(**result)


# ─── Oracle scope-change simulation sandbox (COM-872) ───


@app.post(
    "/api/v1/oracle/scope/simulate",
    response_model=SimulationResult,
    tags=["oracle"],
    dependencies=[Depends(require_admin)],
)
async def simulate_oracle_scope(body: SimulationRequest) -> SimulationResult:
    """Preview an Oracle scope change without mutating the live scope."""
    try:
        return SimulationResult(
            **await simulate_scope_change(
                body.scope_text,
                body.in_scope,
                body.out_of_scope,
                body.requested_by,
            )
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.get(
    "/api/v1/oracle/scope/simulate/{sim_id}",
    response_model=SimulationResult,
    tags=["oracle"],
    dependencies=[Depends(require_admin)],
)
async def get_oracle_scope_simulation(sim_id: str) -> SimulationResult:
    """Return a staged or applied scope-change simulation."""
    try:
        result = await get_simulation(sim_id)
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    if result is None:
        raise HTTPException(status_code=404, detail="simulation not found")

    return SimulationResult(**result)


@app.post(
    "/api/v1/oracle/scope/simulate/{sim_id}/apply",
    response_model=SimulationResult,
    tags=["oracle"],
    dependencies=[Depends(require_admin)],
)
async def apply_oracle_scope_simulation(
    sim_id: str,
    body: SimulationApplyRequest,
) -> SimulationResult:
    """Apply a staged Oracle scope-change simulation via the governed workflow."""
    try:
        return SimulationResult(**await apply_simulation(sim_id, body.updated_by))
    except ScopeVersionConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ScopeConflictError as exc:
        raise HTTPException(
            status_code=409,
            detail=ScopeValidationError(
                conflicts=[ScopeConflict(**conflict) for conflict in exc.conflicts],
                message=exc.message,
            ).model_dump(),
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post(
    "/api/v1/oracle/scope/simulate/{sim_id}/approve",
    response_model=SimulationResult,
    dependencies=[Depends(require_admin)],
    tags=["oracle"],
)
async def approve_oracle_scope_simulation(
    sim_id: str,
    body: ScopeApprovalRequest,
) -> SimulationResult:
    """Approve and apply a staged Oracle scope-change simulation."""
    try:
        return SimulationResult(**await approve_simulation(sim_id, body.approver))
    except ScopeDriftError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ScopeVersionConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ScopeConflictError as exc:
        raise HTTPException(
            status_code=409,
            detail=ScopeValidationError(
                conflicts=[ScopeConflict(**conflict) for conflict in exc.conflicts],
                message=exc.message,
            ).model_dump(),
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post(
    "/api/v1/oracle/scope/simulate/{sim_id}/reject",
    response_model=SimulationResult,
    dependencies=[Depends(require_admin)],
    tags=["oracle"],
)
async def reject_oracle_scope_simulation(
    sim_id: str,
    body: ScopeRejectRequest,
) -> SimulationResult:
    """Reject a staged Oracle scope-change simulation."""
    try:
        return SimulationResult(
            **await reject_simulation(sim_id, body.approver, body.reason)
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


# ─── Oracle scope change requests (COM-779) ───


@app.post(
    "/api/v1/oracle/scope/change-requests",
    response_model=ScopeChangeRequest,
    dependencies=[Depends(require_admin)],
    tags=["oracle"],
)
async def create_oracle_scope_change_request(
    body: ScopeChangeRequestCreate,
) -> ScopeChangeRequest:
    """Create an Oracle scope change request."""
    try:
        result = await create_change_request(
            body.proposed_scope_text,
            body.in_scope,
            body.out_of_scope,
            body.requested_by,
            body.note,
            body.reviewer,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return ScopeChangeRequest(**result)


@app.post(
    "/api/v1/oracle/scope/change-requests/{request_id}/transition",
    response_model=ScopeChangeTransitionResponse,
    dependencies=[Depends(require_admin)],
    tags=["oracle"],
)
@app.post(
    "/api/v1/scope-changes/{request_id}/transition",
    response_model=ScopeChangeTransitionResponse,
    dependencies=[Depends(require_admin)],
    tags=["oracle"],
)
async def transition_oracle_scope_change_request(
    request_id: str, body: ScopeChangeTransitionRequest
) -> ScopeChangeTransitionResponse:
    target = body.to_status or body.status
    if not target:
        raise HTTPException(status_code=400, detail="to_status is required")
    try:
        result = await transition_change_request(
            request_id, target, reviewer=body.reviewer, rationale=body.rationale
        )
    except TransitionConflictError as exc:
        raise HTTPException(status_code=409, detail=exc.to_detail()) from exc
    except ReviewerRequiredError as exc:
        raise HTTPException(status_code=400, detail=exc.to_detail()) from exc
    except UpstreamError as exc:
        if "not found" in str(exc).lower():
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except Exception as exc:
        logger.error("scope transition failed: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return ScopeChangeTransitionResponse(**result)


async def _resolve_duplicate_route(
    request_id: str,
    candidate_request_id: str,
    decision: str,
    body: ScopeChangeDuplicateResolutionRequest | None,
) -> ScopeChangeDuplicateResolutionResponse:
    try:
        result = await resolve_duplicate_flag(
            request_id,
            candidate_request_id,
            decision,
            actor=body.actor if body else "admin",
            reason=body.reason if body else "",
        )
    except DuplicateFlagNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except DuplicateFlagConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        status = 404 if "not found" in str(exc).lower() else 502
        raise HTTPException(status_code=status, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("scope change duplicate flag resolution failed")
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return ScopeChangeDuplicateResolutionResponse(**result)


@app.post(
    "/api/v1/oracle/scope/change-requests/{request_id}/duplicate-flags/{candidate_request_id}/dismiss",
    response_model=ScopeChangeDuplicateResolutionResponse,
    dependencies=[Depends(require_admin)],
    tags=["oracle"],
)
@app.post(
    "/api/v1/scope-changes/{request_id}/duplicate-flags/{candidate_request_id}/dismiss",
    response_model=ScopeChangeDuplicateResolutionResponse,
    dependencies=[Depends(require_admin)],
    tags=["oracle"],
)
async def dismiss_oracle_scope_change_duplicate_flag(
    request_id: str,
    candidate_request_id: str,
    body: ScopeChangeDuplicateResolutionRequest | None = None,
) -> ScopeChangeDuplicateResolutionResponse:
    return await _resolve_duplicate_route(
        request_id, candidate_request_id, "dismiss", body
    )


@app.post(
    "/api/v1/oracle/scope/change-requests/{request_id}/duplicate-flags/{candidate_request_id}/merge",
    response_model=ScopeChangeDuplicateResolutionResponse,
    dependencies=[Depends(require_admin)],
    tags=["oracle"],
)
@app.post(
    "/api/v1/scope-changes/{request_id}/duplicate-flags/{candidate_request_id}/merge",
    response_model=ScopeChangeDuplicateResolutionResponse,
    dependencies=[Depends(require_admin)],
    tags=["oracle"],
)
async def merge_oracle_scope_change_duplicate_flag(
    request_id: str,
    candidate_request_id: str,
    body: ScopeChangeDuplicateResolutionRequest | None = None,
) -> ScopeChangeDuplicateResolutionResponse:
    return await _resolve_duplicate_route(
        request_id, candidate_request_id, "merge", body
    )


@app.get(
    "/api/v1/oracle/scope/change-requests/{request_id}/decisions",
    response_model=ScopeDecisionListResponse,
    dependencies=[Depends(require_admin)],
    tags=["oracle"],
)
@app.get(
    "/api/v1/scope-changes/{request_id}/decisions",
    response_model=ScopeDecisionListResponse,
    dependencies=[Depends(require_admin)],
    tags=["oracle"],
)
async def list_oracle_scope_change_decisions(
    request_id: str,
) -> ScopeDecisionListResponse:
    try:
        request = await get_change_request(request_id)
        if request is None:
            raise HTTPException(status_code=404, detail="change request not found")
        items = await list_decision_records(request_id)
        return ScopeDecisionListResponse(
            request_id=request_id,
            items=[ScopeDecisionRecord(**item) for item in items],
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("scope decision listing failed: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.get(
    "/api/v1/oracle/scope/change-requests",
    response_model=ScopeChangeRequestListResponse,
    dependencies=[Depends(require_admin)],
    tags=["oracle"],
)
async def list_oracle_scope_change_requests(
    status: str | None = Query(None),
    overdue: bool | None = Query(None),
) -> ScopeChangeRequestListResponse:
    """List Oracle scope change requests."""
    try:
        items = await list_change_requests(status, overdue)
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return ScopeChangeRequestListResponse(
        items=[ScopeChangeRequest(**item) for item in items]
    )


@app.get(
    "/api/v1/oracle/scope/change-requests/{request_id}",
    response_model=ScopeChangeRequest,
    dependencies=[Depends(require_admin)],
    tags=["oracle"],
)
async def get_oracle_scope_change_request(
    request_id: str,
) -> ScopeChangeRequest:
    """Get an Oracle scope change request."""
    try:
        result = await get_change_request(request_id)
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    if result is None:
        raise HTTPException(
            status_code=404,
            detail="change request not found",
        )
    return ScopeChangeRequest(**result)


@app.get(
    "/api/v1/oracle/scope/change-requests/{request_id}/impact",
    response_model=ScopeImpactPreview,
    dependencies=[Depends(require_admin)],
    tags=["oracle"],
)
async def get_oracle_scope_change_impact(request_id: str) -> ScopeImpactPreview:
    """Preview the rollup/routing/consumer blast radius of a pending scope change request."""
    try:
        result = await preview_change_request_impact(request_id)
    except UpstreamError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return ScopeImpactPreview(**result)


@app.post(
    "/api/v1/oracle/scope/change-requests/{request_id}/approve",
    response_model=ScopeChangeRequest,
    dependencies=[Depends(require_admin)],
    tags=["oracle"],
)
async def approve_oracle_scope_change_request(
    request_id: str,
    body: ScopeChangeRequestReview,
) -> ScopeChangeRequest:
    """Approve an Oracle scope change request."""
    try:
        result = await approve_change_request(
            request_id,
            body.reviewer,
            body.note,
        )
    except ScopeVersionConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ScopeConflictError as exc:
        raise HTTPException(
            status_code=409,
            detail=ScopeValidationError(
                conflicts=[ScopeConflict(**c) for c in exc.conflicts],
                message=exc.message,
            ).model_dump(),
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return ScopeChangeRequest(**result)


@app.post(
    "/api/v1/oracle/scope/change-requests/{request_id}/reject",
    response_model=ScopeChangeRequest,
    dependencies=[Depends(require_admin)],
    tags=["oracle"],
)
async def reject_oracle_scope_change_request(
    request_id: str,
    body: ScopeChangeRequestReview,
) -> ScopeChangeRequest:
    """Reject an Oracle scope change request."""
    try:
        result = await reject_change_request(
            request_id,
            body.reviewer,
            body.note,
        )
    except UpstreamError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return ScopeChangeRequest(**result)


@app.post(
    "/api/v1/oracle/scope/change-requests/{request_id}/stories",
    response_model=ScopeChangeStoryConversionResponse,
    dependencies=[Depends(require_admin)],
    tags=["oracle"],
)
@app.post(
    "/api/v1/scope-changes/{request_id}/stories",
    response_model=ScopeChangeStoryConversionResponse,
    dependencies=[Depends(require_admin)],
    tags=["oracle"],
)
async def create_oracle_scope_change_stories(
    request_id: str, body: ScopeChangeStoriesCreateRequest
) -> ScopeChangeStoryConversionResponse:
    """Spawn backlog stories from an Approved scope change request with traceability back-references."""
    try:
        result = await create_stories_for_change_request(
            request_id, [story.model_dump() for story in body.stories]
        )
    except ScopeChangeNotApprovedError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        if "not found" in str(exc).lower():
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except Exception as exc:
        logger.error("scope change story creation failed: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return ScopeChangeStoryConversionResponse(**result)


# ─── Scope change intake (COM-966) ───


@app.post(
    "/api/v1/scope/change-requests/intake",
    response_model=ScopeChangeIntakeRequest,
    tags=["oracle"],
)
async def create_scope_change_intake_request(
    body: ScopeChangeIntakeCreate,
    request: Request,
) -> ScopeChangeIntakeRequest:
    """Create a structured scope change intake request.

    Non-admin submitters are always queued as pending_approval. Admin submitters
    also start as pending_approval for audit trail, but can approve/apply later.
    """
    # Derive submitter from authenticated context (server-side, not trusted from client)
    auth_context = getattr(request.state, "auth_context", None) or {}
    submitted_by = (
        auth_context.get("sub") or auth_context.get("email") or body.requester
    )
    is_admin = auth_context.get("is_admin", False)
    correlation_id = getattr(request.state, "correlation_id", None)

    try:
        result = await create_scope_change_intake(
            requester=body.requester,
            profile_id=body.profile_id,
            change_type=body.change_type,
            focus_areas=body.focus_areas,
            rationale=body.rationale,
            acceptance_criteria=body.acceptance_criteria,
            submitted_by=submitted_by,
            correlation_id=correlation_id,
            is_admin=is_admin,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        logger.error("scope change intake creation failed: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return ScopeChangeIntakeRequest(**result)


@app.get(
    "/api/v1/scope/change-requests/intake",
    response_model=ScopeChangeIntakeListResponse,
    tags=["oracle"],
)
async def list_scope_change_intake_requests_endpoint(
    profile_id: str | None = None,
    status: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> ScopeChangeIntakeListResponse:
    """List scope change intake requests with optional filters."""
    try:
        result = await list_scope_change_intake_requests(
            profile_id=profile_id,
            status=status,
            limit=limit,
            offset=offset,
        )
    except Exception as exc:
        logger.error("scope change intake list failed: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return ScopeChangeIntakeListResponse(**result)


@app.get(
    "/api/v1/scope/change-requests/intake/{request_id}",
    response_model=ScopeChangeIntakeRequest,
    tags=["oracle"],
)
async def get_scope_change_intake_request_endpoint(
    request_id: str,
) -> ScopeChangeIntakeRequest:
    """Get a single scope change intake request by ID."""
    try:
        result = await get_scope_change_intake_request(request_id)
    except Exception as exc:
        logger.error("scope change intake get failed: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    if result is None:
        raise HTTPException(status_code=404, detail="intake request not found")
    return ScopeChangeIntakeRequest(**result)


def _raise_intake_workflow_error(exc: Exception) -> None:
    if isinstance(exc, ReviewerRequiredError):
        raise HTTPException(status_code=400, detail=exc.to_detail()) from exc
    if isinstance(exc, TransitionConflictError):
        raise HTTPException(status_code=409, detail=exc.to_detail()) from exc
    if isinstance(exc, (ReviewerNotAssignedError, IntakeApprovalError)):
        detail = exc.to_detail() if hasattr(exc, "to_detail") else str(exc)
        raise HTTPException(status_code=400, detail=detail) from exc
    if isinstance(exc, ValueError):
        status_code = 404 if "not found" in str(exc).lower() else 400
        raise HTTPException(status_code=status_code, detail=str(exc)) from exc
    if isinstance(exc, UpstreamError):
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    logger.error("scope change intake workflow failed: %s", exc)
    raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post(
    "/api/v1/scope/change-requests/intake/{request_id}/reviewers",
    response_model=ScopeChangeIntakeRequest,
    dependencies=[Depends(require_admin)],
    tags=["oracle"],
)
@app.post(
    "/api/v1/scope/change-requests/intake/{request_id}/assign-reviewer",
    response_model=ScopeChangeIntakeRequest,
    dependencies=[Depends(require_admin)],
    tags=["oracle"],
)
async def assign_scope_change_intake_reviewers_endpoint(
    request_id: str, body: ScopeChangeIntakeAssignReviewersRequest
) -> ScopeChangeIntakeRequest:
    """Assign reviewers and start the review step."""
    reviewers = list(body.reviewers or [])
    if body.reviewer and body.reviewer.strip():
        reviewers.append(body.reviewer.strip())
    try:
        result = await assign_reviewers(
            request_id,
            reviewers,
            actor=body.actor or "admin",
            required_approvals=body.required_approvals,
            note=body.note,
        )
    except Exception as exc:
        _raise_intake_workflow_error(exc)
    return ScopeChangeIntakeRequest(**result)


@app.post(
    "/api/v1/scope/change-requests/intake/{request_id}/approve",
    response_model=ScopeChangeIntakeRequest,
    dependencies=[Depends(require_admin)],
    tags=["oracle"],
)
async def approve_scope_change_intake_request_endpoint(
    request_id: str, body: ScopeChangeIntakeReviewRequest
) -> ScopeChangeIntakeRequest:
    """Record a reviewer approval sign-off on an intake request."""
    try:
        result = await approve_scope_change_intake(
            request_id,
            reviewer=body.reviewer,
            rationale=body.rationale or body.note or "",
            actor=body.actor,
        )
    except Exception as exc:
        _raise_intake_workflow_error(exc)
    return ScopeChangeIntakeRequest(**result)


@app.post(
    "/api/v1/scope/change-requests/intake/{request_id}/reject",
    response_model=ScopeChangeIntakeRequest,
    dependencies=[Depends(require_admin)],
    tags=["oracle"],
)
async def reject_scope_change_intake_request_endpoint(
    request_id: str, body: ScopeChangeIntakeReviewRequest
) -> ScopeChangeIntakeRequest:
    """Record a reviewer rejection on an intake request."""
    try:
        result = await reject_scope_change_intake(
            request_id,
            reviewer=body.reviewer,
            rationale=body.rationale or body.note or "",
            actor=body.actor,
        )
    except Exception as exc:
        _raise_intake_workflow_error(exc)
    return ScopeChangeIntakeRequest(**result)


@app.post(
    "/api/v1/scope/change-requests/intake/{request_id}/transition",
    response_model=ScopeChangeIntakeRequest,
    dependencies=[Depends(require_admin)],
    tags=["oracle"],
)
async def transition_scope_change_intake_request_endpoint(
    request_id: str, body: ScopeChangeIntakeTransitionRequest
) -> ScopeChangeIntakeRequest:
    """Transition an intake request through the approval workflow."""
    try:
        result = await transition_scope_change_intake(
            request_id,
            body.to_status,
            reviewer=body.reviewer,
            rationale=body.rationale or "",
            actor=body.actor,
        )
    except Exception as exc:
        _raise_intake_workflow_error(exc)
    return ScopeChangeIntakeRequest(**result)


@app.post(
    "/api/v1/scope/change-requests/intake/{request_id}/apply",
    response_model=ScopeChangeIntakeRequest,
    dependencies=[Depends(require_admin)],
    tags=["oracle"],
)
async def apply_scope_change_intake_request_endpoint(
    request_id: str, body: ScopeChangeIntakeApplyRequest | None = None
) -> ScopeChangeIntakeRequest:
    """Apply an approved intake request; blocked until sign-off is recorded."""
    try:
        result = await apply_scope_change_intake(
            request_id, actor=(body.actor if body else "admin") or "admin"
        )
    except Exception as exc:
        _raise_intake_workflow_error(exc)
    return ScopeChangeIntakeRequest(**result)


# ─── Oracle scope profiles (COM-819) ───


@app.get(
    "/api/v1/oracle/scope/profiles",
    response_model=ScopeProfileListResponse,
    dependencies=[Depends(require_admin)],
    tags=["oracle"],
)
async def list_oracle_scope_profiles() -> ScopeProfileListResponse:
    """List named Oracle scope profiles."""
    try:
        return ScopeProfileListResponse(
            items=[ScopeProfile(**item) for item in await list_profiles()],
            active_profile=await get_active_profile(),
            allocations=ScopeAllocations(**await get_allocations()),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.get(
    "/api/v1/oracle/scope/profiles/quota",
    response_model=ScopeQuotaResponse,
    dependencies=[Depends(require_admin)],
    tags=["oracle"],
)
async def get_oracle_scope_profile_quota() -> ScopeQuotaResponse:
    """Return target vs actual allocation share per scope profile (read-only)."""
    try:
        allocations = await get_allocations()
        backlog = await get_backlog()
        return ScopeQuotaResponse(**compute_quota(backlog, allocations))
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.get(
    "/api/v1/oracle/parameters",
    response_model=OracleParameterListResponse,
    dependencies=[Depends(require_admin)],
    tags=["oracle"],
)
async def list_oracle_parameters() -> OracleParameterListResponse:
    """List Oracle runtime parameters (scope entries + stored tunables)."""
    try:
        return OracleParameterListResponse(
            items=[OracleParameter(**item) for item in await get_parameters()]
        )
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post(
    "/api/v1/oracle/parameters/review",
    response_model=OracleParameterReviewResponse,
    tags=["oracle"],
    dependencies=[Depends(require_admin)],
)
async def oracle_parameter_review() -> OracleParameterReviewResponse:
    """Ask the Oracle to review its runtime parameters (propose-only)."""
    try:
        result = await run_parameter_review()
        return OracleParameterReviewResponse(**result)
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.put(
    "/api/v1/oracle/parameters/{key}",
    response_model=OracleParameter,
    dependencies=[Depends(require_admin_strict)],
    tags=["oracle"],
)
async def update_oracle_parameter(
    key: str, body: OracleParameterUpdate
) -> OracleParameter:
    try:
        parameters = await get_parameters()
        current = next((p for p in parameters if p["key"] == key), None)
        if current is None:
            raise HTTPException(status_code=404, detail="parameter not found")
        if current.get("read_only"):
            raise HTTPException(
                status_code=400, detail="scope parameters are read-only"
            )

        value = body.value.strip()
        if key == "risk_appetite" and value not in RISK_APPETITE_VALUES:
            raise HTTPException(
                status_code=400,
                detail=f"risk_appetite must be one of {list(RISK_APPETITE_VALUES)}",
            )

        result = await set_parameter(
            key=key,
            label=current.get("label", ""),
            value=value,
            description=current.get("description", ""),
            kind=current.get("kind", "tunable"),
            updated_by="admin",
        )
        await record_parameter_change(
            actor="admin",
            key=key,
            old_value=current.get("value", ""),
            new_value=value,
            from_version=result["version"] - 1,
            to_version=result["version"],
        )
        return OracleParameter(**result)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post(
    "/api/v1/oracle/parameters/{key}/rollback",
    response_model=OracleParameter,
    dependencies=[Depends(require_admin_strict)],
    tags=["oracle"],
)
async def rollback_oracle_parameter(
    key: str, body: OracleParameterRollbackRequest
) -> OracleParameter:
    """Rollback a tunable Oracle parameter to a previous version."""
    try:
        parameters = await get_parameters()
        current = next((p for p in parameters if p["key"] == key), None)
        if current is None:
            raise HTTPException(status_code=404, detail="parameter not found")
        if current.get("read_only"):
            raise HTTPException(
                status_code=400, detail="scope parameters are read-only"
            )
        result = await rollback_parameter(key, body.version, body.updated_by)
        await record_parameter_change(
            actor=body.updated_by,
            key=key,
            old_value=current.get("value", ""),
            new_value=result["value"],
            from_version=result["version"] - 1,
            to_version=result["version"],
            action="rollback",
        )
        return OracleParameter(**result)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.get(
    "/api/v1/oracle/parameters/{key}/versions",
    response_model=OracleParameterVersionListResponse,
    dependencies=[Depends(require_admin)],
    tags=["oracle"],
)
async def list_oracle_parameter_versions(
    key: str,
) -> OracleParameterVersionListResponse:
    try:
        versions = await list_parameter_versions(key)
        return OracleParameterVersionListResponse(
            items=[OracleParameterVersion(**v) for v in versions]
        )
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.get(
    "/api/v1/oracle/scope/profiles/schema",
    response_model=ScopeProfileSchemaResponse,
    dependencies=[Depends(require_admin)],
    tags=["oracle"],
)
async def get_oracle_scope_profile_schema() -> ScopeProfileSchemaResponse:
    """Return the versioned scope profile validation schema."""
    return ScopeProfileSchemaResponse(**SCOPE_PROFILE_SCHEMA)


@app.get(
    "/api/v1/oracle/scope/profiles/allocations/proposals",
    response_model=AllocationProposalListResponse,
    dependencies=[Depends(require_admin)],
    tags=["oracle"],
)
async def list_allocation_proposals_handler() -> AllocationProposalListResponse:
    try:
        return AllocationProposalListResponse(
            items=[
                AllocationProposal(**proposal)
                for proposal in await list_allocation_proposals("pending")
            ]
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post(
    "/api/v1/oracle/scope/profiles/allocations/proposals/{proposal_id}/apply",
    response_model=AllocationProposal,
    dependencies=[Depends(require_admin)],
    tags=["oracle"],
)
async def apply_allocation_proposal_handler(
    proposal_id: str,
) -> AllocationProposal:
    try:
        return AllocationProposal(**await apply_allocation_proposal(proposal_id))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post(
    "/api/v1/oracle/scope/profiles/allocations/proposals/{proposal_id}/reject",
    response_model=AllocationProposal,
    dependencies=[Depends(require_admin)],
    tags=["oracle"],
)
async def reject_allocation_proposal_handler(
    proposal_id: str,
) -> AllocationProposal:
    try:
        return AllocationProposal(**await reject_allocation_proposal(proposal_id))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post(
    "/api/v1/oracle/scope/profiles",
    response_model=ScopeProfile,
    dependencies=[Depends(require_admin)],
    responses={422: {"model": ScopeProfileValidationDetail}},
    tags=["oracle"],
)
async def create_oracle_scope_profile(body: ScopeProfileCreate) -> ScopeProfile:
    """Create a named Oracle scope profile."""
    try:
        result = await create_profile(
            body.name,
            body.label,
            body.scope_text,
            body.in_scope,
            body.out_of_scope,
            business_intent=(
                body.business_intent.model_dump()
                if body.business_intent is not None
                else None
            ),
        )
    except ProfileValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.to_detail()) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return ScopeProfile(**result)


@app.post(
    "/api/v1/oracle/scope/profiles/{name}/clone",
    response_model=ScopeProfile,
    dependencies=[Depends(require_admin)],
    responses={422: {"model": ScopeProfileValidationDetail}},
    tags=["oracle"],
)
async def clone_oracle_scope_profile(
    name: str,
    body: ScopeProfileCloneRequest,
) -> ScopeProfile:
    """Clone a named Oracle scope profile under a new unique name."""
    try:
        result = await clone_profile(name, body.name, body.label, actor="admin")
    except ProfileValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.to_detail()) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail={"field": "name", "message": str(exc)},
        ) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return ScopeProfile(**result)


@app.put(
    "/api/v1/oracle/scope/profiles/{name}",
    response_model=ScopeProfile,
    dependencies=[Depends(require_admin)],
    responses={422: {"model": ScopeProfileValidationDetail}},
    tags=["oracle"],
)
async def update_oracle_scope_profile(
    name: str,
    body: ScopeProfileUpdate,
) -> ScopeProfile:
    """Update a named Oracle scope profile."""
    try:
        result = await update_profile(
            name,
            body.label,
            body.scope_text,
            body.in_scope,
            body.out_of_scope,
            body.expected_version,
            business_intent=(
                body.business_intent.model_dump()
                if body.business_intent is not None
                else None
            ),
        )
    except ProfileValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.to_detail()) from exc
    except ProfileVersionConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return ScopeProfile(**result)


@app.delete(
    "/api/v1/oracle/scope/profiles/{name}",
    dependencies=[Depends(require_admin)],
    tags=["oracle"],
)
async def delete_oracle_scope_profile(name: str) -> dict:
    """Delete a named Oracle scope profile."""
    try:
        return await delete_profile(name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.get(
    "/api/v1/oracle/scope/profiles/{name}/activation-preview",
    response_model=ScopeProfileActivationPreview,
    dependencies=[Depends(require_admin)],
    tags=["oracle"],
)
async def preview_oracle_scope_profile_activation(
    name: str,
) -> ScopeProfileActivationPreview:
    """Preview activation of a named Oracle scope profile."""
    try:
        return ScopeProfileActivationPreview(**await preview_profile_activation(name))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.get(
    "/api/v1/oracle/scope/profiles/{name}/timeline",
    response_model=ScopeProfileTimelineResponse,
    dependencies=[Depends(require_admin)],
    tags=["oracle"],
)
async def get_oracle_scope_profile_timeline(
    name: str,
    limit: int = Query(50, ge=1, le=200),
) -> ScopeProfileTimelineResponse:
    try:
        profile = await get_profile(name)
        if profile is None:
            raise HTTPException(status_code=404, detail=f"profile {name} not found")
        return ScopeProfileTimelineResponse(
            **await build_profile_timeline(name, limit=limit)
        )
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.get(
    "/api/v1/oracle/scope/profiles/{name}/progress",
    response_model=ProfileProgressResponse,
    dependencies=[Depends(require_admin)],
    tags=["oracle"],
)
async def get_oracle_scope_profile_progress(
    name: str,
    response: Response,
    feature: str | None = None,
    scope_change_limit: int = Query(10, ge=1, le=50),
) -> dict:
    """Return profile progress: shipped/in-flight/blocked, epics, features, scope changes."""
    result = await build_profile_progress(
        name,
        feature=feature,
        scope_change_limit=scope_change_limit,
    )
    max_age = 0 if result["partial"] else result["cache_ttl_seconds"]
    response.headers["Cache-Control"] = f"private, max-age={max_age}"
    response.headers["ETag"] = f'W/"{result["fingerprint"]}"'
    response.headers["Vary"] = "Authorization"
    return result


@app.post(
    "/api/v1/oracle/scope/profiles/{name}/progress/chat",
    dependencies=[Depends(require_admin)],
    tags=["oracle"],
)
async def chat_oracle_scope_profile_progress(
    name: str, body: ProfileProgressQuestion
) -> dict:
    """Answer a progress question using the feature rollup and board citations."""
    try:
        return await get_profile_progress_answer(name, body.question)
    except UnknownProfileError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get(
    "/api/v1/oracle/scope/profiles/{name}/progress/feed",
    dependencies=[Depends(require_admin)],
    tags=["oracle"],
)
async def list_oracle_scope_profile_progress_feeds(
    name: str, limit: int = Query(10, ge=1, le=50)
) -> dict:
    """Return the stored progress feed, newest first."""
    profile = name.strip().casefold()
    try:
        items = await list_profile_progress_feeds(profile, limit=limit)
    except UnknownProfileError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"profile": profile, "items": items, "latest": items[0] if items else None}


@app.post(
    "/api/v1/oracle/scope/profiles/{name}/progress/feed",
    dependencies=[Depends(require_admin)],
    tags=["oracle"],
)
async def record_oracle_scope_profile_progress_feed(name: str) -> dict:
    """Generate and persist a profile progress snapshot."""
    try:
        return await generate_and_record_profile_progress_feed(name)
    except UnknownProfileError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (UpstreamError, httpx.HTTPError) as exc:
        logger.warning("profile progress feed write failed for %s", name, exc_info=True)
        raise HTTPException(
            status_code=502, detail="Could not store progress feed"
        ) from exc


@app.post(
    "/api/v1/oracle/scope/profiles/{name}/activate",
    response_model=ScopeProfileActivateResponse,
    dependencies=[Depends(require_admin)],
    tags=["oracle"],
)
async def activate_oracle_scope_profile(
    name: str,
    body: ScopeProfileActivateRequest | None = None,
) -> ScopeProfileActivateResponse:
    """Activate a named Oracle scope profile."""
    try:
        result = await activate_profile(
            name,
            confirmed=bool(body.confirm) if body else False,
            diff_hash=body.diff_hash if body else None,
        )
    except ActivationConfirmationRequired as exc:
        raise HTTPException(
            status_code=409,
            detail=ScopeProfileActivationConfirmation(
                confirmation_required=True,
                stale=exc.stale,
                message=str(exc),
                preview=ScopeProfileActivationPreview(**exc.preview),
            ).model_dump(),
        ) from exc
    except ProfileVersionConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ScopeConflictError as exc:
        raise HTTPException(
            status_code=409,
            detail=ScopeValidationError(
                conflicts=[ScopeConflict(**c) for c in exc.conflicts],
                message=exc.message,
            ).model_dump(),
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return ScopeProfileActivateResponse(
        active_profile=result["active_profile"],
        scope_version=result["scope_version"],
        profile=ScopeProfile(**result["profile"]),
    )


# ─── Portfolio (admin only) ────────


@app.get(
    "/portfolio",
    response_model=PortfolioResponse,
    tags=["portfolio"],
    dependencies=[Depends(require_admin)],
)
async def portfolio():
    """Live stock portfolio with current prices from yfinance."""
    return await get_portfolio()


# ─── Messages ────────────────────────────────────


@app.get(
    "/messages",
    response_model=MessageListResponse,
    tags=["messages"],
    dependencies=[Depends(require_admin)],
)
async def list_messages(limit: int = 50):
    """List all contact form messages, newest first."""
    dynamo_svc_url = settings.dynamo_svc_url.rstrip("/")

    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(
            f"{dynamo_svc_url}/vimal/scan",
            json={
                "filter_expression": "#app = :app_val",
                "expression_attr_values": {":app_val": APP_PARTITION},
                "expression_attr_names": {"#app": "app"},
                "limit": limit,
            },
            headers=correlation_headers(),
        )

    if resp.status_code != 200:
        logger.error(
            "dynamo-svc scan returned %s: %s", resp.status_code, resp.text[:200]
        )
        raise HTTPException(
            status_code=502,
            detail=f"Failed to list messages: upstream returned {resp.status_code}",
        )

    data = resp.json()
    items = data.get("items", [])

    # Sort newest first by created_at
    items.sort(key=lambda m: m.get("created_at", ""), reverse=True)

    messages = [MessageDetail(**item) for item in items]
    return MessageListResponse(messages=messages, count=len(messages))


@app.get(
    "/messages/{message_id}",
    response_model=MessageDetail,
    tags=["messages"],
    dependencies=[Depends(require_admin)],
)
async def get_message(message_id: str):
    """Get a single message by ID."""
    dynamo_svc_url = settings.dynamo_svc_url.rstrip("/")
    encoded_app = url_quote(APP_PARTITION, safe="")

    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(
            f"{dynamo_svc_url}/vimal/item/{encoded_app}",
            params={"id": message_id},
            headers=correlation_headers(),
        )

    if resp.status_code == 404:
        raise HTTPException(status_code=404, detail="Message not found")
    if resp.status_code != 200:
        logger.error(
            "dynamo-svc get returned %s: %s", resp.status_code, resp.text[:200]
        )
        raise HTTPException(
            status_code=502,
            detail=f"Failed to get message: upstream returned {resp.status_code}",
        )

    data = resp.json()
    return MessageDetail(**data["item"])


@app.patch(
    "/messages/{message_id}/read",
    response_model=MessageUpdateResponse,
    tags=["messages"],
    dependencies=[Depends(require_admin)],
)
async def mark_read(message_id: str):
    """Mark a message as read."""
    dynamo_svc_url = settings.dynamo_svc_url.rstrip("/")
    now = _now()

    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.put(
            f"{dynamo_svc_url}/vimal/item",
            json={
                "key": {"app": APP_PARTITION, "id": message_id},
                "update_expression": "SET #read = :read, updated_at = :now",
                "expression_attr_values": {":read": True, ":now": now},
                "expression_attr_names": {"#read": "read"},
            },
            headers=correlation_headers(),
        )

    if resp.status_code == 404:
        raise HTTPException(status_code=404, detail="Message not found")
    if resp.status_code != 200:
        logger.error(
            "dynamo-svc update returned %s: %s", resp.status_code, resp.text[:200]
        )
        raise HTTPException(
            status_code=502,
            detail=f"Failed to update message: upstream returned {resp.status_code}",
        )

    return MessageUpdateResponse(id=message_id, read=True)


@app.delete(
    "/messages/{message_id}",
    response_model=MessageDeleteResponse,
    tags=["messages"],
    dependencies=[Depends(require_admin)],
)
async def delete_message(message_id: str):
    """Delete a contact form message by ID."""
    dynamo_svc_url = settings.dynamo_svc_url.rstrip("/")
    encoded_app = url_quote(APP_PARTITION, safe="")

    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.delete(
            f"{dynamo_svc_url}/vimal/item/{encoded_app}",
            params={"id": message_id},
            headers=correlation_headers(),
        )

    if resp.status_code == 404:
        raise HTTPException(status_code=404, detail="Message not found")
    if resp.status_code != 200:
        logger.error(
            "dynamo-svc delete returned %s: %s", resp.status_code, resp.text[:200]
        )
        raise HTTPException(
            status_code=502,
            detail=f"Failed to delete message: upstream returned {resp.status_code}",
        )

    logger.info("Message deleted: id=%s", message_id)
    return MessageDeleteResponse(id=message_id)


# ─── Leads (proxy to Pythia) ──────────────────────


@app.get("/leads", tags=["leads"], dependencies=[Depends(require_admin)])
async def list_leads(limit: int = 100):
    """List all leads — proxies to Pythia."""
    pythia_url = settings.pythia_svc_url.rstrip("/")
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.get(
            f"{pythia_url}/leads",
            params={"limit": limit},
            headers=correlation_headers(),
        )
    return JSONResponse(content=resp.json(), status_code=resp.status_code)


@app.get(
    "/leads/stage-count",
    tags=["leads"],
    dependencies=[Depends(require_admin)],
)
async def lead_stage_counts(limit: int = 1000):
    """Lead WIP counts by stage — proxies to Pythia."""
    pythia_url = settings.pythia_svc_url.rstrip("/")
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.get(
            f"{pythia_url}/leads/stage-count",
            params={"limit": limit},
            headers=correlation_headers(),
        )
    return JSONResponse(content=resp.json(), status_code=resp.status_code)


@app.get("/leads/{lead_id}", tags=["leads"], dependencies=[Depends(require_admin)])
async def get_lead(lead_id: str):
    """Get a single lead by ID — proxies to Pythia."""
    pythia_url = settings.pythia_svc_url.rstrip("/")
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.get(
            f"{pythia_url}/leads/{lead_id}", headers=correlation_headers()
        )
    return JSONResponse(content=resp.json(), status_code=resp.status_code)


@app.get(
    "/leads/{lead_id}/score", tags=["leads"], dependencies=[Depends(require_admin)]
)
async def get_lead_score(lead_id: str):
    """Get a lead's score and factor breakdown — proxies to Pythia."""
    pythia_url = settings.pythia_svc_url.rstrip("/")
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.get(
            f"{pythia_url}/leads/{lead_id}/score", headers=correlation_headers()
        )
    return JSONResponse(content=resp.json(), status_code=resp.status_code)


@app.patch("/leads/{lead_id}", tags=["leads"], dependencies=[Depends(require_admin)])
async def update_lead_state(lead_id: str, body: dict):
    """Update a lead's state — proxies to Pythia."""
    pythia_url = settings.pythia_svc_url.rstrip("/")
    new_stage = body.get("stage") or body.get("state")
    current = {}
    if new_stage:
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                current_resp = await client.get(
                    f"{pythia_url}/leads/{lead_id}", headers=correlation_headers()
                )
            if current_resp.status_code == 200:
                snapshot = current_resp.json()
                if isinstance(snapshot, dict):
                    current = snapshot
        except Exception as exc:
            logger.warning(
                "Failed to fetch current stage for lead %s: %s", lead_id, exc
            )

    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.patch(
            f"{pythia_url}/leads/{lead_id}", json=body, headers=correlation_headers()
        )

    content = resp.json()
    current_stage = current.get("stage") or current.get("state")
    if 200 <= resp.status_code < 300 and new_stage and new_stage != current_stage:
        updated = content if isinstance(content, dict) else {}
        lead_payload = {**current, **updated}
        lead_payload.setdefault("id", lead_id)
        lead_payload.update(stage=current_stage, state=current_stage)
        try:
            persisted = await po.persist_lead_stage_transition(lead_payload, new_stage)
        except Exception as exc:
            logger.warning(
                "failed to persist stage transition for lead %s: %s", lead_id, exc
            )
            content = {**updated, "history_recorded": False}
        else:
            content = {**updated, **persisted}
            logger.info(
                "lead %s stage changed %s -> %s", lead_id, current_stage, new_stage
            )
    return JSONResponse(content=content, status_code=resp.status_code)


# ============================================================================
# Improvement Tracking System
# ============================================================================

from improvement_models import (
    ConversionRequest,
    ConversionResponse,
    Improvement,
    ImprovementCreate,
    ImprovementListResponse,
    ImprovementUpdate,
    Priority,
    Scope,
    Status,
)
from improvements import (
    create_improvement,
    get_improvement,
    list_improvements,
    update_improvement,
    update_improvements_batch,
)


@app.get(
    "/api/v1/improvements",
    response_model=ImprovementListResponse,
    tags=["improvements"],
    dependencies=[Depends(require_admin)],
)
async def list_improvements_endpoint(
    status: str | None = Query(None, description="Filter by status (comma-separated)"),
    proposer: str | None = Query(None, description="Filter by proposer agent ID"),
    priority: str | None = Query(None, description="Filter by priority (comma-separated)"),
    category: str | None = Query(None, description="Filter by category"),
    scope: str | None = Query(None, description="Filter by scope"),
    sort: str = Query("created_at", description="Sort field (created_at, priority, status)"),
    order: str = Query("desc", description="Sort order (asc, desc)"),
    limit: int = Query(20, ge=1, le=100, description="Page size"),
    offset: int = Query(0, ge=0, description="Pagination offset"),
) -> ImprovementListResponse:
    """List improvements with optional filters and pagination."""
    # Parse comma-separated filters
    status_list = None
    if status:
        status_list = [Status(s.strip()) for s in status.split(",") if s.strip()]
    
    priority_list = None
    if priority:
        priority_list = [Priority(p.strip()) for p in priority.split(",") if p.strip()]
    
    scope_enum = None
    if scope:
        scope_enum = Scope(scope.strip())
    
    items, total = await list_improvements(
        status=status_list,
        proposer=proposer,
        priority=priority_list,
        category=category,
        scope=scope_enum,
        sort=sort,
        order=order,
        limit=limit,
        offset=offset,
    )
    
    return ImprovementListResponse(items=items, total=total, limit=limit, offset=offset)


@app.get(
    "/api/v1/improvements/{improvement_id}",
    response_model=Improvement,
    tags=["improvements"],
    dependencies=[Depends(require_admin)],
)
async def get_improvement_endpoint(improvement_id: str) -> Improvement:
    """Get a single improvement by ID."""
    improvement = await get_improvement(improvement_id)
    if improvement is None:
        raise HTTPException(status_code=404, detail="Improvement not found")
    return improvement


@app.post(
    "/api/v1/improvements",
    response_model=Improvement,
    status_code=status.HTTP_201_CREATED,
    tags=["improvements"],
    dependencies=[Depends(require_admin)],
)
async def create_improvement_endpoint(data: ImprovementCreate) -> Improvement:
    """Create a new improvement."""
    return await create_improvement(data)


@app.patch(
    "/api/v1/improvements/{improvement_id}",
    response_model=Improvement,
    tags=["improvements"],
    dependencies=[Depends(require_admin)],
)
async def update_improvement_endpoint(
    improvement_id: str, update: ImprovementUpdate
) -> Improvement:
    """Update an improvement (status change, story/epic linking)."""
    result = await update_improvement(improvement_id, update)
    if result is None:
        raise HTTPException(status_code=404, detail="Improvement not found")
    return result


@app.post(
    "/api/v1/improvements/convert",
    response_model=ConversionResponse,
    tags=["improvements"],
    dependencies=[Depends(require_admin)],
)
async def convert_improvements_endpoint(request: ConversionRequest) -> ConversionResponse:
    """Batch convert approved improvements to epic/stories.
    
    This endpoint creates an epic (new or existing) and stories for each improvement,
    then marks the improvements as converted with links to the created stories.
    
    Note: Actual epic/story creation must be handled by the client (admin UI) since
    that requires integration with Mnemosyne. This endpoint only updates improvement
    statuses and links.
    """
    # Validate all improvements exist and are approved
    improvements_to_convert = []
    for improvement_id in request.improvement_ids:
        improvement = await get_improvement(improvement_id)
        if improvement is None:
            raise HTTPException(
                status_code=404,
                detail=f"Improvement {improvement_id} not found",
            )
        if improvement.status != Status.APPROVED:
            raise HTTPException(
                status_code=400,
                detail=f"Improvement {improvement_id} is not approved (status: {improvement.status})",
            )
        improvements_to_convert.append(improvement)
    
    # Validate story mappings match improvement IDs
    mapped_ids = {story.improvement_id for story in request.stories}
    requested_ids = set(request.improvement_ids)
    if mapped_ids != requested_ids:
        raise HTTPException(
            status_code=400,
            detail="Story mappings must match improvement IDs exactly",
        )
    
    # For now, return a placeholder response
    # In a real implementation, this would:
    # 1. Create or fetch the epic in Mnemosyne
    # 2. Create stories in Mnemosyne for each improvement
    # 3. Update improvements with story_id and epic_id
    # 4. Mark improvements as converted
    
    # Since we don't have Mnemosyne integration yet, we'll just mark them as converted
    # The actual epic/story creation will be done by the admin UI
    
    epic_id = request.epic.id or "pending-epic-creation"
    story_ids = []
    
    for story_mapping in request.stories:
        # In real implementation, create story in Mnemosyne here
        # For now, generate placeholder story IDs
        story_id = f"pending-story-{story_mapping.improvement_id[:8]}"
        story_ids.append(story_id)
        
        # Update improvement with story link
        await update_improvement(
            story_mapping.improvement_id,
            ImprovementUpdate(
                status=Status.CONVERTED,
                story_id=story_id,
                epic_id=epic_id,
            ),
        )
    
    return ConversionResponse(
        epic_id=epic_id,
        story_ids=story_ids,
        converted_count=len(request.stories),
    )


COGNITO_OAUTH2_SCHEME = "CognitoOAuth2"


def _build_local_openapi() -> dict[str, Any]:
    """Generate Hestia's own OpenAPI schema with the Cognito OAuth2 scheme."""
    schema = get_openapi(
        title=app.title,
        version=app.version,
        description=app.description,
        routes=app.routes,
    )
    region = settings.cognito_region or "us-east-1"
    domain = (
        os.getenv("COGNITO_HOSTED_UI_DOMAIN")
        or f"cognito-{region}.auth.{region}.amazoncognito.com"
    )
    components = schema.setdefault("components", {})
    schemes = components.setdefault("securitySchemes", {})
    schemes[COGNITO_OAUTH2_SCHEME] = {
        "type": "oauth2",
        "description": "Cognito OAuth2 access token (Bearer)",
        "flows": {
            "authorizationCode": {
                "authorizationUrl": f"https://{domain}/oauth2/authorize",
                "tokenUrl": f"https://{domain}/oauth2/token",
                "scopes": {
                    "openid": "OpenID Connect",
                    "email": "Email address",
                    "profile": "User profile",
                },
            }
        },
    }
    return schema


def custom_openapi() -> dict[str, Any]:
    """Return the cached OpenAPI schema, generating Hestia's local schema once."""
    if app.openapi_schema:
        return app.openapi_schema
    schema = _build_local_openapi()
    app.openapi_schema = schema
    return schema


app.openapi = custom_openapi


# ============================================================================
# LLM Configuration Endpoints
# ============================================================================

from llm_config import (
    create_llm_config,
    delete_llm_config,
    get_agent_config,
    get_effective_config,
    get_global_default,
    get_llm_config,
    list_llm_configs,
    update_llm_config,
)
from llm_config_models import (
    LLMConfig,
    LLMConfigCreate,
    LLMConfigListResponse,
    LLMConfigTestRequest,
    LLMConfigTestResponse,
    LLMConfigUpdate,
    LLMProvider,
    PROVIDER_MODELS,
)


@app.get(
    "/api/v1/llm-configs",
    response_model=LLMConfigListResponse,
    tags=["llm-configs"],
    dependencies=[Depends(require_admin)],
)
async def list_llm_configs_endpoint(
    agent_id: str | None = Query(None, description="Filter by agent ID"),
    provider: str | None = Query(None, description="Filter by provider"),
    limit: int = Query(50, ge=1, le=100, description="Page size"),
    offset: int = Query(0, ge=0, description="Pagination offset"),
) -> LLMConfigListResponse:
    """List LLM configs with optional filters."""
    items, total = await list_llm_configs(
        agent_id=agent_id,
        provider=provider,
        limit=limit,
        offset=offset,
    )
    return LLMConfigListResponse(items=items, total=total)


@app.get(
    "/api/v1/llm-configs/{config_id}",
    response_model=LLMConfig,
    tags=["llm-configs"],
    dependencies=[Depends(require_admin)],
)
async def get_llm_config_endpoint(config_id: str) -> LLMConfig:
    """Get a single LLM config by ID."""
    config = await get_llm_config(config_id)
    if config is None:
        raise HTTPException(status_code=404, detail="LLM config not found")
    return config


@app.post(
    "/api/v1/llm-configs",
    response_model=LLMConfig,
    status_code=status.HTTP_201_CREATED,
    tags=["llm-configs"],
    dependencies=[Depends(require_admin)],
)
async def create_llm_config_endpoint(data: LLMConfigCreate) -> LLMConfig:
    """Create a new LLM config."""
    return await create_llm_config(data)


@app.patch(
    "/api/v1/llm-configs/{config_id}",
    response_model=LLMConfig,
    tags=["llm-configs"],
    dependencies=[Depends(require_admin)],
)
async def update_llm_config_endpoint(
    config_id: str, update: LLMConfigUpdate
) -> LLMConfig:
    """Update an LLM config."""
    result = await update_llm_config(config_id, update)
    if result is None:
        raise HTTPException(status_code=404, detail="LLM config not found")
    return result


@app.delete(
    "/api/v1/llm-configs/{config_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["llm-configs"],
    dependencies=[Depends(require_admin)],
)
async def delete_llm_config_endpoint(config_id: str) -> None:
    """Delete an LLM config."""
    deleted = await delete_llm_config(config_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="LLM config not found")


@app.get(
    "/api/v1/llm-configs/global/default",
    response_model=LLMConfig | None,
    tags=["llm-configs"],
    dependencies=[Depends(require_admin)],
)
async def get_global_default_endpoint() -> LLMConfig | None:
    """Get the global default LLM config."""
    return await get_global_default()


@app.get(
    "/api/v1/llm-configs/agent/{agent_id}",
    response_model=LLMConfig | None,
    tags=["llm-configs"],
    dependencies=[Depends(require_admin)],
)
async def get_agent_config_endpoint(agent_id: str) -> LLMConfig | None:
    """Get the LLM config for a specific agent."""
    return await get_agent_config(agent_id)


@app.get(
    "/api/v1/llm-configs/agent/{agent_id}/effective",
    response_model=LLMConfig | None,
    tags=["llm-configs"],
    dependencies=[Depends(require_admin)],
)
async def get_effective_config_endpoint(agent_id: str) -> LLMConfig | None:
    """Get the effective LLM config for an agent (agent-specific or global default)."""
    return await get_effective_config(agent_id)


@app.get(
    "/api/v1/llm-configs/providers",
    tags=["llm-configs"],
    dependencies=[Depends(require_admin)],
)
async def list_providers_endpoint() -> dict:
    """List available LLM providers and their models."""
    return {
        provider.value: models
        for provider, models in PROVIDER_MODELS.items()
    }


@app.get(
    "/api/v1/llm-configs/api-keys",
    tags=["llm-configs"],
    dependencies=[Depends(require_admin)],
)
async def list_api_keys_endpoint(
    provider: str | None = Query(None, description="Filter by provider (deepseek, alibaba)"),
) -> dict:
    """List available API keys from Infisical secrets.
    
    Returns key names and metadata (not actual values) filtered by provider type.
    """
    from infisical_client import list_all_secrets
    
    secrets = list_all_secrets()
    
    # Filter by provider if specified
    if provider:
        provider_lower = provider.lower()
        secrets = [
            s for s in secrets
            if provider_lower in s.get("secretKey", "").lower()
            or provider_lower in s.get("secretPath", "").lower()
        ]
    
    # Return only metadata (not values)
    return {
        "items": [
            {
                "key": s.get("secretKey"),
                "path": s.get("secretPath"),
                "provider": _infer_provider_from_key(s.get("secretKey", "")),
            }
            for s in secrets
            if s.get("secretKey")
        ],
        "total": len(secrets),
    }


@app.post(
    "/api/v1/llm-configs/test-connection",
    tags=["llm-configs"],
    dependencies=[Depends(require_admin)],
)
async def test_connection_endpoint(request: LLMConfigTestRequest) -> LLMConfigTestResponse:
    """Test LLM connection with given provider, model, and API key.
    
    Returns success/failure with latency info.
    """
    import time
    from infisical_client import get_secret_value
    
    # Get the actual API key from Infisical
    api_key = get_secret_value(request.api_key_ref)
    if not api_key:
        return LLMConfigTestResponse(
            success=False,
            error=f"API key not found: {request.api_key_ref}",
        )
    
    # Test the connection based on provider
    start_time = time.time()
    try:
        if request.provider == LLMProvider.DEEPSEEK:
            await _test_deepseek_connection(api_key, request.model)
        elif request.provider == LLMProvider.ALIBABA:
            await _test_alibaba_connection(api_key, request.model)
        else:
            return LLMConfigTestResponse(
                success=False,
                error=f"Unsupported provider: {request.provider}",
            )
        
        latency_ms = (time.time() - start_time) * 1000
        return LLMConfigTestResponse(
            success=True,
            latency_ms=latency_ms,
        )
    except Exception as e:
        latency_ms = (time.time() - start_time) * 1000
        return LLMConfigTestResponse(
            success=False,
            latency_ms=latency_ms,
            error=str(e),
        )


async def _test_deepseek_connection(api_key: str, model: str) -> None:
    """Test DeepSeek API connection."""
    import httpx
    
    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.post(
            "https://api.deepseek.com/v1/chat/completions",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json={
                "model": model,
                "messages": [{"role": "user", "content": "Hello"}],
                "max_tokens": 5,
            },
        )
        response.raise_for_status()


async def _test_alibaba_connection(api_key: str, model: str) -> None:
    """Test Alibaba (DashScope) API connection."""
    import httpx
    
    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.post(
            "https://dashscope.aliyuncs.com/api/v1/services/aigc/text-generation/generation",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json={
                "model": model,
                "input": {"messages": [{"role": "user", "content": "Hello"}]},
                "parameters": {"max_tokens": 5},
            },
        )
        response.raise_for_status()


def _infer_provider_from_key(key: str) -> str | None:
    """Infer provider from secret key name."""
    key_lower = key.lower()
    if "deepseek" in key_lower:
        return "deepseek"
    if "alibaba" in key_lower or "qwen" in key_lower or "dashscope" in key_lower:
        return "alibaba"
    return None


_AGGREGATED_OPENAPI_CACHE: dict[str, Any] | None = None


def reset_aggregated_openapi_cache() -> None:
    """Clear the cached aggregated OpenAPI schema from the app and module cache."""
    global _AGGREGATED_OPENAPI_CACHE
    _AGGREGATED_OPENAPI_CACHE = None
    app.openapi_schema = None


async def aggregated_openapi(request: Request) -> JSONResponse:
    """Serve the aggregated OpenAPI schema using the app and module caches."""
    global _AGGREGATED_OPENAPI_CACHE
    schema = app.openapi_schema
    if not schema or not schema.get(AGGREGATED_MARKER):
        schema = _AGGREGATED_OPENAPI_CACHE
        if not schema or not schema.get(AGGREGATED_MARKER):
            schema = await build_aggregated_openapi(_build_local_openapi())
            _AGGREGATED_OPENAPI_CACHE = schema
        app.openapi_schema = schema
    return JSONResponse(content=schema)


# Replace FastAPI's built-in /openapi.json route with the aggregated schema route.
app.router.routes[:] = [
    route
    for route in app.router.routes
    if getattr(route, "path", None) != "/openapi.json"
]
app.add_route("/openapi.json", aggregated_openapi, include_in_schema=False)
