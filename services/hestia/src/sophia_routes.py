"""RAG, product-owner, content, and anomaly routes."""

import logging
from datetime import datetime, timezone
from typing import Any, Sequence

import admin_routes
import blog_pipeline
import httpx
import intent_router
import rag_client
import script_pipeline
from anomaly_scan import run_scan
from agent_objectives import derive_objectives, resolve_profile
from agent_registry import default_record, list_agent_records
from athena_client import UpstreamError, get_article, list_articles, search_articles
from auth.cognito import CognitoClaims
from auth.dependencies import (
    require_admin,
    require_admin_or_internal,
    require_admin_strict,
)
from backlog_cleanup import is_deletable
from blog_writer import suggest_blog_topics
from clio_client import (
    get_item,
    put_item,
    put_wiki_article,
    query_items,
    update_wiki_article,
)
from code_analysis import (
    accept_suggestion,
    analyze_story,
    dismiss_suggestion,
    get_analysis,
    list_analyses,
    list_suggestions,
    suggest_improvement_stories,
)
from code_coverage import compute_coverage
from code_findings import (
    FindingNotFoundError,
    approve_finding,
    dismiss_finding,
    list_findings,
)
from code_sweep import list_sweep_runs
from config import settings
from content_store import create_item as store_create_item
from content_store import delete_item as store_delete_item
from content_store import get_item as store_get_item
from content_store import list_items as store_list_items
from content_store import update_item as store_update_item
from cross_epic_dependencies import (
    create_cross_epic_dependency,
    get_cross_epic_dependency,
    list_cross_epic_dependencies,
    update_cross_epic_dependency,
)
from duplicate_detector import run_duplicate_scan
from design_review_store import (
    create_review,
    delete_review,
    get_history,
    get_review,
    list_reviews,
    update_review,
)
from designer_agent import run_designer_review
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from governance_drift import build_drift_report, load_snapshot, take_snapshot
from marker_scan import (
    build_marker_counts,
    emit_marker_stories,
    scan_markers,
    scan_suppressions,
)
from mnemosyne_client import IssueNotFoundError, get_issues
from phases import is_valid_phase
from qa_feature_models import (
    QaAnalyzeRequest,
    QaFeatureDocListResponse,
    QaFeatureScanResponse,
)
from qa_feature_scanner import analyze_qa_features, list_feature_docs
from po import (
    QA_AGENT,
    NotReadyError,
    assign_story_to_epic,
    attach_story_order,
    backfill_agent_attribution,
    backlog_readiness,
    build_coverage_gaps,
    build_roadmap,
    build_traceability,
    bulk_assign_epic,
    bulk_update_priority,
    burn_down,
    complete_story,
    create_story,
    create_story_from_input,
    decide,
    decide_next,
    delete_story,
    detect_drift,
    digest,
    find_duplicate_stories,
    get_backlog,
    get_focus,
    get_story_specs,
    group_backlog,
    list_story_specs,
    main_story_merge_ready,
    epic_qa_checklist_result,
    main_story_workstream,
    migrate_legacy_states,
    pending_oracle_approvals,
    pick_main_story,
    pick_story,
    recent_activity,
    reorder_story,
    set_focus,
    set_priority,
    set_story_specs,
    story_structure_compliance,
    submit_qa_review,
    submit_epic_qa_review,
    suggest_focus,
    suggest_improvements,
    suggest_next,
    suggest_story,
    sync_roadmap,
    transition_story,
)
from po_status import (
    DEFAULT_SUGGESTION_LIMIT,
    STATUS_OPEN,
    SuggestionNotFoundError,
    SuggestionStateError,
    create_story_from_ux_suggestion,
    dismiss_ux_suggestion,
    list_capture_status,
    list_ux_suggestions,
)
from push import (
    delete_notification,
    delete_subscription,
    get_vapid_public_key,
    list_notifications,
    list_subscriptions,
    record_notification,
    save_subscription,
    send_notification,
    send_test_notification,
)
from qa_store import answer_question, create_question, list_questions
from scope_audit import list_audit_events
from scope_profile_schema import ProfileValidationError, validate_allocations
from scope_profiles import (
    ALLOCATION_NAMES,
    UnknownScopeProfileError,
    get_stored_allocations,
    set_allocations,
)
from script_writer import suggest_topics
from service_advisor import (
    accept_decomposition_candidate,
    accept_service_proposal,
    dismiss_service_proposal,
    list_decomposition_reports,
    list_service_proposals,
    propose_service_changes,
    suggest_decomposition,
)
from sophia_models import (
    AdminDeleteUserResponse,
    Agent,
    AgentListResponse,
    AgentRegistryEntry,
    AgentRegistryListResponse,
    AnomalyFeedResponse,
    AskLogsRequest,
    AskRequest,
    AskResponse,
    AssignStoryToEpicRequest,
    AssignStoryToEpicResponse,
    BacklogItem,
    BacklogResponse,
    BackRequest,
    BulkAssignEpicRequest,
    BulkAssignEpicResponse,
    BulkPriorityRequest,
    BulkPriorityResponse,
    BurndownResponse,
    CaptureSourceStatus,
    CaptureStatusResponse,
    CodeAnalysis,
    CodeAnalysisListResponse,
    CodeAnalysisResponse,
    CodeAnalyzeRequest,
    CodeFinding,
    CodeFindingApproveResponse,
    CodeFindingDismissRequest,
    CodeFindingListResponse,
    CodeSuggestion,
    CodeSuggestionAcceptResponse,
    CodeSuggestionListResponse,
    CodeSuggestRequest,
    CompleteStoryResponse,
    ContentItem,
    ContentItemListResponse,
    ContentPatchRequest,
    ConversationListResponse,
    ConversationResponse,
    ConversationSummary,
    ConversationTurn,
    CoverageGapsResponse,
    CreateStoryFromInputRequest,
    CreateStoryFromInputResponse,
    CreateStoryRequest,
    CreateStoryResponse,
    CreateUserRequest,
    CrossEpicDependency,
    CrossEpicDependencyCreate,
    CrossEpicDependencyListResponse,
    CrossEpicDependencyUpdate,
    CustomNotificationRequest,
    CustomNotificationResponse,
    DecisionRequest,
    DecisionResponse,
    DeleteStoryResponse,
    DesignerReviewRunRequest,
    DesignerReviewRunResponse,
    DesignReview,
    DesignReviewCreateRequest,
    DesignReviewHistoryResponse,
    DesignReviewListResponse,
    DesignReviewUpdateRequest,
    DesignReviewVersion,
    DesignSuggestResponse,
    DigestResponse,
    DriftResponse,
    DuplicateCheckRequest,
    DuplicateCheckResponse,
    DuplicatePair,
    DuplicateScanResponse,
    DuplicateStoryInfo,
    DuplicateSuggestion,
    EnhanceRequest,
    FocusRequest,
    FocusResponse,
    GovernanceDriftItem,
    GovernanceDriftResponse,
    GovernanceSnapshotResponse,
    IdeaRequest,
    InProgressItem,
    InProgressResponse,
    IntentCatalogResponse,
    IntentInfo,
    IntentRouteRequest,
    IntentRouteResponse,
    MainStoryMergeStatusResponse,
    MarkerCounts,
    MarkerEmitResponse,
    MarkerItem,
    MarkerScanResponse,
    NextDecisionRequest,
    NextSuggestion,
    NotificationListResponse,
    NotificationRecord,
    PickMainStoryResponse,
    PickStoryResponse,
    PriorityRequest,
    PriorityResponse,
    Proposal,
    ProposalListResponse,
    PushDeleteResponse,
    PushSubscriptionListResponse,
    PushSubscriptionRequest,
    PushSubscriptionResponse,
    PushTestRequest,
    PushTestResponse,
    QAAnswerRequest,
    QACreateRequest,
    QAListResponse,
    QAQuestion,
    QAReviewRequest,
    QAReviewResponse,
    ReadinessResponse,
    RecentActivityItem,
    RecentActivityResponse,
    ReorderStoryRequest,
    ReorderStoryResponse,
    ReviseRequest,
    RoadmapResponse,
    ScopeAllocations,
    ScopeProfileValidationDetail,
    ServiceProposal,
    ServiceProposalAcceptResponse,
    ServiceProposalListResponse,
    ServiceProposalRequest,
    StatusMigrationReport,
    StorySpecs,
    StorySpecsRequest,
    StoryStructureComplianceResponse,
    SuggestFocusResponse,
    SuggestImprovementsResponse,
    SuggestNextResponse,
    SuggestStoryRequest,
    SuggestStoryResponse,
    ThreadListResponse,
    ThreadResponse,
    TopicSuggestRequest,
    TopicSuggestResponse,
    TraceabilityResponse,
    TransitionRequest,
    TransitionResponse,
    UserListItem,
    UserListResponse,
    UxSuggestion,
    UxSuggestionAcceptRequest,
    UxSuggestionCreateResponse,
    UxSuggestionDismissRequest,
    UxSuggestionListResponse,
    VapidPublicKeyResponse,
    WikiArticleListResponse,
    WikiArticleResponse,
    WikiArticleSummary,
    WikiArticleUpdateRequest,
    WikiWriteRequest,
    WikiWriteResponse,
    WipAgingResponse,
    WorkflowStep,
    WorkflowStepCreateRequest,
    WorkflowStepListResponse,
    WorkflowStepUpdateRequest,
)
from step_store import create_step, delete_step, get_step, list_steps, update_step
from suggest_snapshot import is_stale, load_in_progress_snapshot, load_suggest_snapshot
from wip_aging import (
    DEFAULT_BLOCKED_HOURS,
    DEFAULT_IN_PROGRESS_HOURS,
    wip_aging_report,
)

from shared.profiles import ProfileLabelError

logger = logging.getLogger(__name__)

SUGGEST_SNAPSHOT_BACKLOG_LIMIT = 20

router = APIRouter()

KNOWN_ADMIN_ROLES = frozenset({"Admin", "operators"})


async def assign_user_role(username: str, role: str) -> dict[str, str]:
    """Module-level helper wrapping AdminAddUserToGroup via admin_routes."""
    return await admin_routes.add_user_to_group(username, role)


async def delete_admin_user(username: str) -> dict[str, Any]:
    """Module-level helper wrapping Cognito AdminDeleteUser via admin_routes."""
    try:
        result = await admin_routes.delete_user(username)
    except Exception as exc:
        logger.error("Cognito AdminDeleteUser failed for %s: %s", username, exc)
        if admin_routes._is_user_not_found(exc):
            raise HTTPException(
                status_code=404, detail=f"User '{username}' not found"
            ) from exc
        raise
    logger.info("Cognito AdminDeleteUser succeeded for %s", username)
    return result if isinstance(result, dict) else {}


async def list_cognito_users(next_token: str | None = None) -> list[dict]:
    """Module-level helper wrapping Cognito ListUsers via admin_routes."""
    if next_token:
        return await admin_routes.list_users(next_token=next_token)
    return await admin_routes.list_users()


@router.get("/admin/users", dependencies=[Depends(require_admin)])
async def list_admin_users(next_token: str | None = None) -> UserListResponse:
    """List Cognito users for the admin UI, failing soft on Cognito errors."""
    try:
        raw = await list_cognito_users(next_token=next_token)
        users = raw.get("Users", []) if isinstance(raw, dict) else list(raw)
        items = [admin_routes._user_item(user) for user in users]
        return UserListResponse(items=items, total=len(items))
    except Exception as exc:
        logger.error("Cognito admin list users failed: %s", exc)
        return UserListResponse(items=[], total=0)


@router.post(
    "/admin/users/{username}/roles/{role}", dependencies=[Depends(require_admin_strict)]
)
async def assign_admin_role(username: str, role: str) -> dict[str, str]:
    """Assign a known Cognito role/group to a user."""
    known = set(KNOWN_ADMIN_ROLES)
    admin_group = str(getattr(settings, "cognito_admin_group_name", "") or "").strip()
    if admin_group:
        known.add(admin_group)
    if role not in known:
        raise HTTPException(status_code=400, detail=f"Unknown role '{role}'")

    try:
        await assign_user_role(username, role)
    except Exception as exc:
        logger.error("Cognito admin add role failed: %s", exc)
        raise HTTPException(
            status_code=502, detail=f"Cognito admin operation failed: {exc}"
        ) from exc

    logger.info("Assigned role %s to user %s", role, username)
    return {"username": username, "role": role, "action": "add"}


@router.delete(
    "/admin/users/{username}",
    response_model=AdminDeleteUserResponse,
    response_model_exclude_none=True,
    dependencies=[Depends(require_admin_strict)],
)
async def delete_admin_user_route(
    username: str, claims: CognitoClaims | None = Depends(require_admin_strict)
) -> AdminDeleteUserResponse:
    """Delete a Cognito user (admin-gated) and return the Pydantic confirmation."""
    if isinstance(claims, CognitoClaims):
        self_identifiers = {
            str(value).strip().lower()
            for value in (claims.email, claims.username, claims.sub)
            if value
        }
        if username.strip().lower() in self_identifiers:
            raise HTTPException(
                status_code=400, detail="Cannot delete your own admin account"
            )
    try:
        await delete_admin_user(username)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=502, detail=f"Cognito admin operation failed: {exc}"
        ) from exc
    logger.info("Deleted admin user %s", username)
    return AdminDeleteUserResponse(username=username, deleted=True)


def _is_username_exists(exc: Exception) -> bool:
    """Return True when Cognito reports that the username already exists."""
    response = getattr(exc, "response", None)
    if isinstance(response, dict):
        code = str(response.get("Error", {}).get("Code", ""))
        if code in {"UsernameExistsException", "AliasExistsException"}:
            return True
    if type(exc).__name__ in {"UsernameExistsException", "AliasExistsException"}:
        return True
    message = str(exc).lower()
    return any(
        token in message
        for token in (
            "usernameexistsexception",
            "username already exists",
            "alias existsexception",
            "user already exists",
        )
    )


async def admin_create_user(
    email: str,
    temporary_password: str | None = None,
    message_action: str = "SUPPRESS",
    groups: list[str] | None = None,
) -> UserListItem:
    """Create a Cognito user via the admin_create_user Cognito wrapper and assign groups."""
    raw = await admin_routes.create_user(email, temporary_password, message_action)
    if raw == {}:
        raise RuntimeError("Cognito did not create the user")
    user = raw.get("User", raw) if isinstance(raw, dict) else raw
    username = user.get("Username") or user.get("username") or email
    group_list = list(groups or [])
    for group in group_list:
        await admin_routes.add_user_to_group(username, group)
    return admin_routes._user_item(user, groups=group_list)


@router.post(
    "/admin/users",
    response_model=UserListItem,
    status_code=201,
    dependencies=[Depends(require_admin_strict)],
)
async def create_admin_user_route(body: CreateUserRequest) -> UserListItem:
    """Create a Cognito user (admin-gated), assign requested groups and return the user."""
    try:
        user = await admin_create_user(
            body.email,
            body.temporary_password,
            body.message_action,
            body.groups,
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("Cognito admin create user failed: %s", exc)
        if _is_username_exists(exc):
            raise HTTPException(
                status_code=409,
                detail=f"User with email '{body.email}' already exists",
            ) from exc
        raise HTTPException(
            status_code=502, detail=f"Cognito admin operation failed: {exc}"
        ) from exc
    logger.info("Created admin user %s", user.username)
    return user


# ─── Agent registry ─────────────────────────────


AGENTS_APP = "agents"


def _agent_from_kv_item(item: object, fallback_id: str) -> Agent | None:
    """Build an Agent from a Clio KV record; return None when required fields are missing."""
    if not isinstance(item, dict):
        return None
    raw_id = item.get("id")
    agent_id = raw_id if isinstance(raw_id, str) and raw_id else fallback_id
    name = item.get("name")
    role = item.get("role")
    if not (
        isinstance(agent_id, str)
        and agent_id
        and isinstance(name, str)
        and isinstance(role, str)
    ):
        logger.warning("skipping malformed agent record %s", agent_id or fallback_id)
        return None
    reports_to = item.get("reports_to")
    created_at = item.get("created_at")
    updated_at = item.get("updated_at")
    return Agent(
        id=agent_id,
        name=name,
        role=role,
        reports_to=reports_to if isinstance(reports_to, str) else None,
        created_at=created_at if isinstance(created_at, str) else None,
        updated_at=updated_at if isinstance(updated_at, str) else None,
    )


async def build_agents(
    app: str = AGENTS_APP,
    agent_ids: Sequence[str] | None = None,
) -> list[Agent]:
    """Read agent records from Clio KV keyed by app + id.

    When ``agent_ids`` is provided each record is fetched with
    ``get_item(app, agent_id)``; otherwise every item in ``app`` is listed with
    ``query_items(app)``. Missing KV entries and malformed records are skipped so
    the helper returns an empty list instead of raising.
    """
    agents: list[Agent] = []
    if agent_ids is None:
        try:
            items = await query_items(app)
        except Exception:  # noqa: BLE001 - fail soft on Clio list errors
            logger.warning(
                "failed to list agent records for app %s", app, exc_info=True
            )
            return []
        for item in items:
            fallback_id = str(item.get("id") or "") if isinstance(item, dict) else ""
            agent = _agent_from_kv_item(item, fallback_id)
            if agent is not None:
                agents.append(agent)
        return agents
    for agent_id in agent_ids:
        try:
            item = await get_item(app, agent_id)
        except Exception:  # noqa: BLE001 - tolerate KV failures per key
            logger.warning(
                "failed to read agent record %s/%s", app, agent_id, exc_info=True
            )
            continue
        if item is None:
            continue
        agent = _agent_from_kv_item(item, agent_id)
        if agent is not None:
            agents.append(agent)
    return agents


def _registry_datetime(value: object, fallback: datetime) -> datetime:
    """Parse a KV ISO timestamp string, falling back when missing/invalid."""
    if isinstance(value, datetime):
        return value
    if isinstance(value, str) and value.strip():
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            pass
    return fallback


async def build_agent_registry(
    app: str = AGENTS_APP,
    agent_ids: Sequence[str] | None = None,
    profile: str | None = None,
) -> list[AgentRegistryEntry]:
    """Read agent registry entries from Clio KV keyed by app + id.

    Includes derived objectives for each agent, profile-aware when profile is provided.
    """
    agents = await build_agents(app=app, agent_ids=agent_ids)
    now = datetime.now(timezone.utc)

    # Resolve the requested profile (if any) so objectives can vary by profile.
    profile_name = ""
    profile_data: dict | None = None
    if profile:
        try:
            profile_name, profile_data = await resolve_profile(profile)
        except Exception as exc:
            logger.warning("failed to resolve profile %s for agent registry: %s", profile, exc)
            profile_name = profile

    # Derive objectives for each agent (profile-aware)
    objectives_map: dict[str, list[dict]] = {}
    for agent in agents:
        try:
            objectives = derive_objectives(
                agent.id, profile_data, profile_name=profile_name
            )
            objectives_map[agent.id] = objectives
        except Exception as exc:
            logger.warning("failed to derive objectives for agent %s: %s", agent.id, exc)
            objectives_map[agent.id] = []

    entries: list[AgentRegistryEntry] = []
    enabled_ids: set[str] | None = None
    if profile:
        try:
            enabled_ids = {
                record.agent_id
                for record in await list_agent_records(profile=profile)
            }
        except Exception as exc:  # noqa: BLE001 — registry listing fails soft
            logger.warning("failed to resolve enabled agents for profile %s: %s", profile, exc)
    for agent in agents:
        defaults = default_record(agent.id)
        if enabled_ids is not None and agent.id not in enabled_ids:
            continue
        entries.append(
            AgentRegistryEntry(
                id=agent.id,
                name=agent.name,
                role=agent.role,
                reports_to=agent.reports_to,
                created_at=_registry_datetime(agent.created_at, now),
                updated_at=_registry_datetime(agent.updated_at, now),
                objectives=objectives_map.get(agent.id, []),
                agent_id=agent.id,
                responsibilities=defaults.responsibilities if defaults else [],
                parent_id=(
                    agent.reports_to
                    if agent.reports_to is not None
                    else (defaults.parent_id if defaults else None)
                ),
                profile_enabled=defaults.profile_enabled if defaults else [],
                lessons_enabled=defaults.lessons_enabled if defaults else True,
            )
        )
    return entries


# ─── Q&A ────────────────────────────────────────


@router.get(
    "/qa",
    response_model=QAListResponse,
    tags=["qa"],
    dependencies=[Depends(require_admin)],
)
async def qa_list():
    """List Q&A questions across the PO, Oracle, and UX Designer."""
    try:
        items = await list_questions()
    except UpstreamError as exc:
        logger.error("upstream error listing qa questions: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
    return QAListResponse(items=[QAQuestion(**item) for item in items])


@router.post(
    "/qa",
    response_model=QAQuestion,
    tags=["qa"],
)
async def qa_create(
    body: QACreateRequest, claims: CognitoClaims | None = Depends(require_admin)
):
    """Post a new question to the PO, Oracle, or UX Designer."""
    try:
        author = claims.email if claims and claims.email else "admin"
        item = await create_question(body.role, body.question, author=author)
    except UpstreamError as exc:
        logger.error("upstream error creating qa question: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
    return QAQuestion(**item)


@router.post(
    "/qa/{question_id}/answer",
    response_model=QAQuestion,
    tags=["qa"],
)
async def qa_answer(
    question_id: str,
    body: QAAnswerRequest,
    claims: CognitoClaims | None = Depends(require_admin),
):
    """Answer a Q&A question (marks it answered)."""
    try:
        author = claims.email if claims and claims.email else "admin"
        item = await answer_question(question_id, body.answer, author=author)
    except UpstreamError as exc:
        logger.error("upstream error answering qa question: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
    return QAQuestion(**item)


# ─── Ask ────────────────────────────────────────


@router.post(
    "/ask",
    response_model=AskResponse,
    tags=["ask"],
    dependencies=[Depends(require_admin)],
)
async def ask(body: AskRequest):
    """Answer a question using RAG over the Athena wiki (multi-turn aware)."""
    try:
        result = await rag_client.ask(body.model_dump())
    except UpstreamError as exc:
        logger.error("upstream error while answering: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
    return AskResponse(**result)


@router.post(
    "/chat/route",
    response_model=IntentRouteResponse,
    tags=["chat"],
    dependencies=[Depends(require_admin)],
)
async def chat_route(body: IntentRouteRequest):
    history = [turn.model_dump() for turn in body.history]
    if body.conversation_id:
        try:
            prior = await rag_client.get_conversation(body.conversation_id)
            if prior and not history:
                history = [
                    {
                        "question": turn.get("question", ""),
                        "answer": turn.get("answer", ""),
                    }
                    for turn in prior
                ]
        except Exception as exc:  # noqa: BLE001 — history load must not block routing
            logger.warning("failed to load conversation history: %s", exc)

    try:
        result = await intent_router.route_message(
            body.message,
            history=history,
        )
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))

    conversation_id = body.conversation_id
    try:
        stored = await rag_client.append_turn(
            body.message,
            result["answer"],
            result["sources"],
            conversation_id=body.conversation_id,
        )
        conversation_id = stored.get("conversation_id")
    except Exception as exc:  # noqa: BLE001 — persistence must not block routing
        logger.warning("failed to persist chat route turn: %s", exc)

    return IntentRouteResponse(conversation_id=conversation_id, **result)


@router.get(
    "/chat/intents",
    response_model=IntentCatalogResponse,
    tags=["chat"],
    dependencies=[Depends(require_admin)],
)
async def chat_intents():
    return IntentCatalogResponse(
        intents=[IntentInfo(**item) for item in intent_router.list_intents()]
    )


@router.get(
    "/ask/threads",
    response_model=ThreadListResponse,
    tags=["ask"],
    dependencies=[Depends(require_admin)],
)
async def ask_threads(q: str | None = None):
    """List persisted Sophia chat threads."""
    try:
        threads = await rag_client.list_threads(q)
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    return ThreadListResponse(threads=threads)


@router.get(
    "/ask/threads/{thread_id}",
    response_model=ThreadResponse,
    tags=["ask"],
    dependencies=[Depends(require_admin)],
)
async def ask_thread(thread_id: str):
    """Return one persisted Sophia chat thread."""
    try:
        thread = await rag_client.get_thread(thread_id)
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    if thread is None:
        raise HTTPException(status_code=404, detail="thread not found")
    return ThreadResponse(thread=thread)


@router.get(
    "/ask/conversations",
    response_model=ConversationListResponse,
    tags=["ask"],
    dependencies=[Depends(require_admin)],
)
async def ask_conversations():
    """List Sophia conversations (grouped multi-turn threads), newest first."""
    try:
        conversations = await rag_client.list_conversations()
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    return ConversationListResponse(
        conversations=[ConversationSummary(**item) for item in conversations]
    )


@router.get(
    "/ask/conversations/{conversation_id}",
    response_model=ConversationResponse,
    tags=["ask"],
    dependencies=[Depends(require_admin)],
)
async def ask_conversation(conversation_id: str):
    """Return all turns of one Sophia conversation, oldest first."""
    try:
        turns = await rag_client.get_conversation(conversation_id)
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    if not turns:
        raise HTTPException(status_code=404, detail="conversation not found")
    return ConversationResponse(
        conversation_id=conversation_id,
        turns=[ConversationTurn(**turn) for turn in turns],
    )


# ─── Ask Logs ───────────────────────────────────


@router.post(
    "/ask-logs",
    response_model=AskResponse,
    tags=["ask"],
    dependencies=[Depends(require_admin)],
)
async def ask_logs(body: AskLogsRequest):
    """Answer a question grounded in cluster logs queried from Loki."""
    try:
        result = await rag_client.ask_logs(body.question)
    except UpstreamError as exc:
        logger.error("upstream error while answering logs: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
    return AskResponse(**result)


# ─── Product Owner (AI-PO) ──────────────────────


@router.get(
    "/po/backlog",
    response_model=BacklogResponse,
    response_model_exclude_unset=True,
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
)
async def po_backlog():
    """Return the COM backlog (stories + epics), without descriptions."""
    try:
        items = await get_backlog(compact=True)
    except UpstreamError as exc:
        logger.error("upstream error reading backlog: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
    items = await attach_story_order(items)
    parent_ids = {item.get("parent") for item in items if item.get("parent")}
    grouping = group_backlog(items)
    workstream = main_story_workstream(items)
    backlog_items = []
    for item in items:
        payload = {key: value for key, value in item.items() if key != "description"}
        payload["deletable"] = is_deletable(item, parent_ids)
        backlog_items.append(BacklogItem(**payload))
    return BacklogResponse(
        items=backlog_items,
        epics=grouping["epics"],
        orphans=grouping["orphans"],
        main_stories=workstream["main_stories"],
    )


@router.get(
    "/po/issues",
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
)
async def po_list_issues():
    """Return all issues from Mnemosyne."""
    try:
        items = await get_issues()
    except UpstreamError as exc:
        logger.error("upstream error reading issues: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
    return {"items": items}


@router.get(
    "/po/issues/{identifier}",
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
)
async def po_get_issue(identifier: str):
    """Return a single issue by identifier."""
    try:
        items = await get_issues()
        for item in items:
            if item.get("identifier") == identifier:
                return item
        raise HTTPException(status_code=404, detail="Issue not found")
    except UpstreamError as exc:
        logger.error("upstream error reading issue %s: %s", identifier, exc)
        raise HTTPException(status_code=502, detail=str(exc))


@router.get(
    "/po/roadmap",
    response_model=RoadmapResponse,
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
)
async def po_roadmap():
    """Return the structured roadmap (epics → stories by priority)."""
    try:
        result = await build_roadmap()
    except UpstreamError as exc:
        logger.error("upstream error building roadmap: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
    return RoadmapResponse(**result)


@router.get(
    "/po/traceability",
    response_model=TraceabilityResponse,
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
)
async def po_traceability():
    """Return read-only epic, story, and dependency traceability."""
    try:
        result = await build_traceability()
    except UpstreamError as exc:
        logger.error("upstream error building traceability: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
    return TraceabilityResponse(**result)


@router.post(
    "/po/cross-epic-dependencies",
    response_model=CrossEpicDependency,
    status_code=201,
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
    name="po_create_cross_epic_dependency",
)
async def po_create_cross_epic_dependency(body: CrossEpicDependencyCreate):
    """Create a cross-epic dependency record and return the stored record."""
    try:
        return await create_cross_epic_dependency(body)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 — map storage failures to 502
        logger.error("failed to create cross-epic dependency: %s", exc)
        raise HTTPException(
            status_code=502, detail="Could not create cross-epic dependency."
        ) from exc


@router.get(
    "/po/cross-epic-dependencies",
    response_model=CrossEpicDependencyListResponse,
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
    name="po_list_cross_epic_dependencies",
)
async def po_list_cross_epic_dependencies():
    """List stored cross-epic dependency records."""
    try:
        items = await list_cross_epic_dependencies()
    except Exception as exc:  # noqa: BLE001 — map storage failures to 502
        logger.error("failed to list cross-epic dependencies: %s", exc)
        raise HTTPException(
            status_code=502, detail="Could not list cross-epic dependencies."
        ) from exc
    return CrossEpicDependencyListResponse(items=items, total=len(items))


@router.get(
    "/po/cross-epic-dependencies/{dependency_id}",
    response_model=CrossEpicDependency,
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
    name="po_get_cross_epic_dependency",
)
async def po_get_cross_epic_dependency(dependency_id: str):
    """Return one stored cross-epic dependency record by id."""
    try:
        record = await get_cross_epic_dependency(dependency_id)
    except Exception as exc:  # noqa: BLE001 — map storage failures to 502
        logger.error("failed to read cross-epic dependency %s: %s", dependency_id, exc)
        raise HTTPException(
            status_code=502, detail="Could not read cross-epic dependency."
        ) from exc
    if record is None:
        raise HTTPException(status_code=404, detail="cross-epic dependency not found")
    return record


@router.put(
    "/po/cross-epic-dependencies/{dependency_id}",
    response_model=CrossEpicDependency,
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
    include_in_schema=False,
)
@router.patch(
    "/po/cross-epic-dependencies/{dependency_id}",
    response_model=CrossEpicDependency,
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
    name="po_update_cross_epic_dependency",
)
async def po_update_cross_epic_dependency(
    dependency_id: str, body: CrossEpicDependencyUpdate
):
    """Update an existing cross-epic dependency record and return the updated record."""
    try:
        record = await update_cross_epic_dependency(dependency_id, body)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 — map storage failures to 502
        logger.error(
            "failed to update cross-epic dependency %s: %s", dependency_id, exc
        )
        raise HTTPException(
            status_code=502, detail="Could not update cross-epic dependency."
        ) from exc
    if record is None:
        raise HTTPException(status_code=404, detail="cross-epic dependency not found")
    return record


@router.get(
    "/po/readiness",
    response_model=ReadinessResponse,
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
)
async def po_readiness():
    """Return backlog-health readiness (template completeness + epic linkage)."""
    try:
        result = await backlog_readiness()
    except UpstreamError as exc:
        logger.error("upstream error computing readiness: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
    return ReadinessResponse(**result)


@router.get(
    "/po/story-structure/compliance",
    response_model=StoryStructureComplianceResponse,
    tags=["product-owner"],
    name="po_story_structure_compliance",
    dependencies=[Depends(require_admin)],
)
@router.get(
    "/po/story-structure",
    response_model=StoryStructureComplianceResponse,
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
    include_in_schema=False,
)
async def po_story_structure_compliance():
    try:
        result = await story_structure_compliance()
    except UpstreamError as exc:
        logger.error("upstream error reading story-structure compliance: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
    return StoryStructureComplianceResponse(**result)


@router.get(
    "/po/coverage-gaps",
    response_model=CoverageGapsResponse,
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
)
async def po_coverage_gaps():
    """Return epic-coverage gaps (orphaned stories, empty epics, epics missing AC)."""
    try:
        result = await build_coverage_gaps()
    except UpstreamError as exc:
        logger.error("upstream error computing coverage gaps: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
    return CoverageGapsResponse(**result)


@router.post(
    "/po/stories/{identifier}/assign-epic",
    response_model=AssignStoryToEpicResponse,
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
)
async def po_assign_story_to_epic(identifier: str, body: AssignStoryToEpicRequest):
    """Assign an active orphan story to a recognized top-level epic."""
    try:
        result = await assign_story_to_epic(identifier, body.epic_identifier)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        logger.error("upstream error assigning %s to an epic: %s", identifier, exc)
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return AssignStoryToEpicResponse(**result)


@router.get(
    "/po/burndown",
    response_model=BurndownResponse,
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
)
async def po_burndown(start: str | None = None):
    """Return the sprint burn-down (remaining vs ideal per day) through today."""
    try:
        result = await burn_down() if start is None else await burn_down(start=start)
    except UpstreamError as exc:
        logger.error("upstream error computing burn-down: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    # The response model validates and serializes the payload, including ETA fields.
    return result


@router.get(
    "/po/wip-aging",
    response_model=WipAgingResponse,
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
)
async def po_wip_aging(
    in_progress_hours: float | None = None,
    blocked_hours: float | None = None,
    sort: str = "needs_attention",
):
    try:
        result = await wip_aging_report(
            in_progress_hours=(
                in_progress_hours
                if in_progress_hours is not None
                else DEFAULT_IN_PROGRESS_HOURS
            ),
            blocked_hours=(
                blocked_hours if blocked_hours is not None else DEFAULT_BLOCKED_HOURS
            ),
            sort=sort,
        )
    except UpstreamError as exc:
        logger.error("upstream error computing WIP aging report: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return WipAgingResponse(**result)


@router.post(
    "/po/roadmap/sync",
    response_model=RoadmapResponse,
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
)
async def po_roadmap_sync():
    """Rebuild the roadmap and persist it to the product-roadmap wiki article."""
    try:
        result = await sync_roadmap()
    except UpstreamError as exc:
        logger.error("upstream error syncing roadmap: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
    return RoadmapResponse(**result)


@router.get(
    "/po/focus",
    response_model=FocusResponse,
    tags=["product-owner"],
)
async def po_get_focus(claims: CognitoClaims | None = Depends(require_admin)):
    """Return the current user's PO focus area."""
    return FocusResponse(focus=await get_focus(claims.sub if claims else "default"))


@router.post(
    "/po/focus",
    response_model=FocusResponse,
    tags=["product-owner"],
)
async def po_set_focus(
    body: FocusRequest, claims: CognitoClaims | None = Depends(require_admin)
):
    """Set the current user's PO focus area."""
    result = await set_focus(claims.sub if claims else "default", body.focus)
    return FocusResponse(**result)


@router.get(
    "/po/governance/drift",
    response_model=GovernanceDriftResponse,
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
)
async def po_governance_drift() -> GovernanceDriftResponse:
    """Return drift between current backlog and the latest governance snapshot."""
    try:
        snapshot = await load_snapshot()
    except Exception as exc:  # noqa: BLE001
        logger.error("governance snapshot load failed: %s", exc)
        return GovernanceDriftResponse(has_snapshot=False)
    if snapshot is None:
        return GovernanceDriftResponse(has_snapshot=False)
    try:
        items = await get_backlog(compact=True)
        audit_events = await list_audit_events(limit=200)
    except Exception as exc:  # noqa: BLE001
        logger.error("governance drift upstream failed: %s", exc)
        return GovernanceDriftResponse(
            has_snapshot=True,
            snapshot_id=snapshot.id,
            snapshot_created_at=snapshot.created_at,
        )
    drift_items = build_drift_report(
        snapshot.stories, items, audit_events, snapshot_created_at=snapshot.created_at
    )
    return GovernanceDriftResponse(
        has_snapshot=True,
        snapshot_id=snapshot.id,
        snapshot_created_at=snapshot.created_at,
        items=[GovernanceDriftItem(**item.model_dump()) for item in drift_items],
    )


@router.post(
    "/po/governance/snapshot",
    response_model=GovernanceSnapshotResponse,
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
)
async def po_governance_snapshot() -> GovernanceSnapshotResponse:
    """Take a governance snapshot of the current backlog."""
    try:
        snapshot = await take_snapshot()
    except Exception as exc:  # noqa: BLE001
        logger.error("governance snapshot failed: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    logger.info(
        "governance snapshot taken: %s (%d stories)", snapshot.id, len(snapshot.stories)
    )
    return GovernanceSnapshotResponse(
        id=snapshot.id,
        created_at=snapshot.created_at,
        story_count=len(snapshot.stories),
    )


@router.get(
    "/push/vapid-public-key",
    response_model=VapidPublicKeyResponse,
    tags=["push-notifications"],
    dependencies=[Depends(require_admin)],
)
async def push_vapid_public_key():
    return VapidPublicKeyResponse(
        public_key=await get_vapid_public_key(),
        subject=settings.vapid_subject,
    )


@router.post(
    "/push/subscriptions",
    response_model=PushSubscriptionResponse,
    tags=["push-notifications"],
    dependencies=[Depends(require_admin)],
)
async def push_save_subscription(body: PushSubscriptionRequest):
    try:
        result = await save_subscription(
            body.endpoint,
            body.keys.p256dh,
            body.keys.auth,
            body.user_agent,
        )
    except UpstreamError as exc:
        logger.error("upstream error saving push subscription: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
    return PushSubscriptionResponse(**result)


@router.get(
    "/push/subscriptions",
    response_model=PushSubscriptionListResponse,
    tags=["push-notifications"],
    dependencies=[Depends(require_admin)],
)
async def push_list_subscriptions():
    return PushSubscriptionListResponse(
        items=[PushSubscriptionResponse(**item) for item in await list_subscriptions()]
    )


@router.delete(
    "/push/subscriptions/{sub_id}",
    response_model=PushDeleteResponse,
    tags=["push-notifications"],
    dependencies=[Depends(require_admin)],
)
async def push_delete_subscription(sub_id: str):
    try:
        deleted = await delete_subscription(sub_id)
    except UpstreamError as exc:
        logger.error("upstream error deleting push subscription: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
    return PushDeleteResponse(deleted=deleted)


@router.post(
    "/push/test",
    response_model=PushTestResponse,
    tags=["push-notifications"],
    dependencies=[Depends(require_admin)],
)
async def push_send_test(body: PushTestRequest | None = None):
    try:
        if body is None:
            result = await send_test_notification()
        else:
            result = await send_notification(body.title, body.body, body.url)
    except UpstreamError as exc:
        logger.error("upstream error sending push test notification: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
    return PushTestResponse(**result)


async def send_push_notification(
    title: str, body: str, url: str | None = None
) -> dict[str, Any]:
    """Send a custom push notification and return the push service result."""
    try:
        result = await send_notification(title, body, url)
    except UpstreamError as exc:
        logger.error("upstream error sending custom notification: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
    logger.info(
        "custom push notification sent: title=%s sent=%s failed=%s",
        title,
        result.get("sent", 0),
        result.get("failed", 0),
    )
    return result


# shortcut: process-local and unbounded; use a shared expiring store for durable dedupe.
_PUSH_MESSAGE_CACHE: dict[str, dict[str, Any]] = {}


@router.post(
    "/push/send",
    response_model=CustomNotificationResponse,
    tags=["push-notifications"],
    dependencies=[Depends(require_admin_or_internal)],
)
async def push_send_custom(
    body: CustomNotificationRequest,
    claims: CognitoClaims | None = Depends(require_admin_or_internal),
):
    sender = "angelos" if claims is None else claims.email or claims.username or "admin"
    if body.message_id and body.message_id in _PUSH_MESSAGE_CACHE:
        logger.info("duplicate push message_id skipped: %s", body.message_id)
        return CustomNotificationResponse(
            **{**_PUSH_MESSAGE_CACHE[body.message_id], "deduped": True, "skipped": True}
        )

    result = await send_push_notification(body.title, body.body, body.url)
    try:
        notification = await record_notification(body.title, body.body, sender)
    except UpstreamError as exc:
        logger.error("upstream error sending custom notification: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
    payload = {
        "sent": result.get("sent", 0),
        "failed": result.get("failed", 0),
        "results": result.get("results", []),
        "notification": NotificationRecord(**notification),
    }
    if body.message_id:
        _PUSH_MESSAGE_CACHE[body.message_id] = payload
    return CustomNotificationResponse(**payload)


@router.get(
    "/push/history",
    response_model=NotificationListResponse,
    tags=["push-notifications"],
    dependencies=[Depends(require_admin)],
)
async def push_list_history():
    return NotificationListResponse(
        items=[NotificationRecord(**item) for item in await list_notifications()]
    )


@router.delete(
    "/push/history/{notification_id}",
    response_model=PushDeleteResponse,
    tags=["push-notifications"],
    dependencies=[Depends(require_admin)],
)
async def push_delete_history(notification_id: str):
    try:
        deleted = await delete_notification(notification_id)
    except UpstreamError as exc:
        logger.error("upstream error deleting notification: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
    return PushDeleteResponse(deleted=deleted)


@router.post(
    "/po/focus/suggest",
    response_model=SuggestFocusResponse,
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
)
async def po_suggest_focus():
    """Propose the next focus area from the backlog, with reasoning."""
    try:
        result = await suggest_focus()
    except UpstreamError as exc:
        logger.error("upstream error suggesting focus: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
    return SuggestFocusResponse(**result)


@router.get(
    "/po/oracle-approvals",
    response_model=ProposalListResponse,
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
)
async def po_oracle_approvals():
    """List Oracle proposals awaiting approval (business decisions needing sign-off)."""
    try:
        items = await pending_oracle_approvals()
        return ProposalListResponse(items=[Proposal(**p) for p in items])
    except UpstreamError as exc:
        logger.error("upstream error listing oracle approvals: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))


@router.post(
    "/po/wiki",
    response_model=WikiWriteResponse,
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
)
async def po_wiki(body: WikiWriteRequest):
    """Upsert a wiki article (e.g. product/roadmap)."""
    try:
        await put_wiki_article(body.id, body.title, body.content, body.tags)
    except UpstreamError as exc:
        logger.error("upstream error writing wiki: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
    return WikiWriteResponse(id=body.id, title=body.title)


@router.get(
    "/wiki",
    response_model=WikiArticleListResponse,
    tags=["wiki"],
    dependencies=[Depends(require_admin)],
    name="wiki_list_articles",
)
async def wiki_list_articles():
    try:
        items = await list_articles()
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    articles = [
        WikiArticleSummary(
            id=item.get("id", ""),
            title=item.get("title", ""),
            tags=item.get("tags", []) or [],
            author=item.get("author", "unknown"),
            updated_at=item.get("updated_at", ""),
        )
        for item in items
    ]
    return WikiArticleListResponse(articles=articles, count=len(articles))


@router.get(
    "/wiki/search/{query}",
    response_model=WikiArticleListResponse,
    tags=["wiki"],
    dependencies=[Depends(require_admin)],
    name="wiki_search_articles",
)
async def wiki_search_articles(query: str):
    try:
        items = await search_articles(query, limit=100)
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    articles = [
        WikiArticleSummary(
            id=item.get("id", ""),
            title=item.get("title", ""),
            tags=item.get("tags", []) or [],
            author=item.get("author", "unknown"),
            updated_at=item.get("updated_at", ""),
        )
        for item in items
    ]
    return WikiArticleListResponse(articles=articles, count=len(articles))


@router.put(
    "/wiki/{article_id}",
    response_model=WikiArticleResponse,
    tags=["wiki"],
    dependencies=[Depends(require_admin)],
    name="wiki_update_article",
)
async def wiki_update_article(article_id: str, body: WikiArticleUpdateRequest):
    try:
        item = await update_wiki_article(
            article_id, body.title, body.content, body.tags
        )
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    return WikiArticleResponse(
        id=article_id,
        title=item.get("title", ""),
        content=item.get("content", ""),
        tags=item.get("tags", []) or [],
    )


@router.get(
    "/wiki/{article_id}",
    response_model=WikiArticleResponse,
    tags=["wiki"],
    dependencies=[Depends(require_admin)],
    name="wiki_get_article",
)
async def wiki_get_article(article_id: str):
    item = await get_article(article_id)
    return WikiArticleResponse(
        id=article_id,
        title=item.get("title", ""),
        content=item.get("content", ""),
        tags=item.get("tags", []) or [],
    )


def _is_valid_iso_timestamp(value: object) -> bool:
    if value is None:
        return True
    if not isinstance(value, str) or not value.strip():
        return False
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except Exception:
        return False
    return True


def _has_invalid_timestamp(mapping: object) -> bool:
    if not isinstance(mapping, dict):
        return True
    return any(
        isinstance(key, str)
        and (key == "timestamp" or key.endswith("_at"))
        and not _is_valid_iso_timestamp(value)
        for key, value in mapping.items()
    )


def _read_suggest_snapshot_backlog(snapshot: object) -> list[NextSuggestion]:
    if not isinstance(snapshot, dict):
        return []
    try:
        if _has_invalid_timestamp(snapshot):
            logger.warning("invalid suggest-next snapshot timestamp")
            return []
        raw = snapshot.get("backlog")
        if raw is None:
            return []
        if not isinstance(raw, list):
            logger.warning("suggest-next snapshot backlog is not a list")
            return []
        items = []
        for item in raw[:SUGGEST_SNAPSHOT_BACKLOG_LIMIT]:
            if _has_invalid_timestamp(item):
                logger.warning(
                    "invalid suggest-next snapshot backlog item or timestamp"
                )
                return []
            items.append(NextSuggestion(**item))
        return items
    except Exception as exc:
        logger.warning("failed to read suggest-next snapshot backlog: %s", exc)
        return []


def _read_in_progress_snapshot_items(snapshot: object) -> list[InProgressItem]:
    if not isinstance(snapshot, dict):
        return []
    try:
        if not _is_valid_iso_timestamp(snapshot.get("computed_at")):
            logger.warning("invalid in-progress snapshot timestamp")
            return []
        raw = snapshot.get("items")
        if raw is None:
            return []
        if not isinstance(raw, list):
            logger.warning("in-progress snapshot items is not a list")
            return []
        return [InProgressItem(**item) for item in raw]
    except Exception as exc:
        logger.warning("failed to read in-progress snapshot items: %s", exc)
        return []


def _empty_suggest_next_response() -> SuggestNextResponse:
    return SuggestNextResponse(
        recommendation="",
        backlog=[],
        focus_mapped=True,
        computed_at=None,
        stale=True,
        backlog_truncated=False,
        total_available=0,
    )


@router.post(
    "/po/suggest-next",
    response_model=SuggestNextResponse,
    tags=["product-owner"],
)
async def po_suggest_next(claims: CognitoClaims | None = Depends(require_admin)):
    """Return the persisted suggest-next snapshot (recomputed hourly by CronJob)."""
    try:
        snapshot = await load_suggest_snapshot()
    except Exception as exc:
        logger.warning("failed to load suggest-next snapshot: %s", exc)
        snapshot = None

    if snapshot is None:
        return _empty_suggest_next_response()
    if not isinstance(snapshot, dict):
        logger.warning("suggest-next snapshot is not a dict")
        return _empty_suggest_next_response()

    try:
        return SuggestNextResponse(
            recommendation=snapshot.get("recommendation") or "",
            backlog=_read_suggest_snapshot_backlog(snapshot),
            focus_mapped=snapshot.get("focus_mapped", True),
            computed_at=snapshot.get("computed_at"),
            stale=is_stale(snapshot.get("computed_at")),
            backlog_truncated=snapshot.get("backlog_truncated", False),
            total_available=snapshot.get("total_available", 0),
            pick_reason=snapshot.get("pick_reason") or "",
            allocation_weighted=bool(snapshot.get("allocation_weighted", False)),
            ready_only=bool(snapshot.get("ready_only", False)),
            sequencing_conflict=bool(snapshot.get("sequencing_conflict", False)),
        )
    except Exception as exc:
        logger.warning("failed to build suggest-next snapshot response: %s", exc)
        return _empty_suggest_next_response()


@router.get(
    "/po/in-progress",
    response_model=InProgressResponse,
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
)
async def po_in_progress():
    """Return the persisted In-Progress story snapshot (no Linear/LLM call)."""
    try:
        snapshot = await load_in_progress_snapshot()
        if snapshot is not None:
            items = _read_in_progress_snapshot_items(snapshot)
            computed_at = snapshot.get("computed_at")
            if _is_valid_iso_timestamp(computed_at):
                return InProgressResponse(
                    items=items,
                    computed_at=computed_at,
                    stale=is_stale(computed_at),
                )
    except Exception as exc:
        logger.warning("failed to read in-progress snapshot: %s", exc)
    return InProgressResponse(items=[], computed_at=None, stale=True)


@router.get(
    "/po/recent-activity",
    response_model=RecentActivityResponse,
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
)
async def po_recent_activity(limit: int = 10):
    """Return recently picked or finished stories with timestamps and agents."""
    try:
        data = await recent_activity(limit=limit)
        return RecentActivityResponse(
            items=[RecentActivityItem(**item) for item in data.get("items", [])],
            computed_at=data.get("computed_at"),
        )
    except UpstreamError as exc:
        logger.error("recent activity failed: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))


@router.post(
    "/po/suggest-improvements",
    response_model=SuggestImprovementsResponse,
    tags=["product-owner"],
)
async def po_suggest_improvements(
    claims: CognitoClaims | None = Depends(require_admin),
):
    """Propose improvements (propose-only — nothing is auto-created)."""
    try:
        result = await suggest_improvements(user_id=claims.sub if claims else "default")
    except UpstreamError as exc:
        logger.error("upstream error suggesting improvements: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
    return SuggestImprovementsResponse(**result)


@router.post(
    "/po/suggest-story",
    response_model=SuggestStoryResponse,
    tags=["product-owner"],
)
async def po_suggest_story(
    template_id: str | None = None,
    profile: str | None = None,
    body: SuggestStoryRequest | None = None,
    claims: CognitoClaims | None = Depends(require_admin),
):
    """Propose a new roadmap story (propose-only — nothing is auto-created)."""
    requested = body.profile if body and body.profile is not None else profile
    kwargs = {
        "user_id": claims.sub if claims else "default",
        "template_id": template_id,
    }
    if requested is not None:
        kwargs["profile"] = requested
    try:
        result = await suggest_story(**kwargs)
    except ProfileLabelError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UnknownScopeProfileError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except UpstreamError as exc:
        logger.error("upstream error suggesting story: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
    return SuggestStoryResponse(**result)


@router.post(
    "/po/duplicates",
    response_model=DuplicateCheckResponse,
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
)
async def po_check_duplicates(body: DuplicateCheckRequest):
    """Surface likely duplicate stories for a draft title/description (suggestions only)."""
    try:
        result = await find_duplicate_stories(body.title, body.description)
    except UpstreamError as exc:
        logger.error("upstream error checking duplicates: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
    suggestions = [DuplicateSuggestion(**s) for s in result["suggestions"]]
    return DuplicateCheckResponse(
        suggestions=suggestions,
        duplicates_found=len(suggestions) > 0,
    )


@router.get(
    "/po/duplicates/scan",
    response_model=DuplicateScanResponse,
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
)
async def po_scan_duplicates():
    """Scan active backlog stories for duplicate/near-duplicate titles and descriptions.

    Returns pairs of suspected duplicates with similarity scores, plus clusters
    of related stories. Used by the PO dashboard to surface a review queue
    before grooming sessions.
    """
    try:
        result = await run_duplicate_scan()
    except Exception as exc:
        logger.error("upstream error scanning duplicates: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))

    if result.get("error"):
        logger.error("duplicate scan returned error: %s", result["error"])
        raise HTTPException(status_code=502, detail=result["error"])

    pairs = [DuplicatePair(**p) for p in result["pairs"]]
    clusters = [
        [DuplicateStoryInfo(**story) for story in cluster]
        for cluster in result["clusters"]
    ]

    return DuplicateScanResponse(
        pairs=pairs,
        clusters=clusters,
        total_active=result["total_active"],
        total_duplicates=result["total_duplicates"],
        error=None,
    )


@router.post(
    "/po/wiki/drift",
    response_model=DriftResponse,
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
)
async def po_wiki_drift():
    """Detect wiki drift (propose-only — returns findings)."""
    try:
        result = await detect_drift()
    except UpstreamError as exc:
        logger.error("upstream error detecting drift: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
    return DriftResponse(**result)


@router.post(
    "/po/create-story",
    response_model=CreateStoryResponse,
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
)
async def po_create_story(body: CreateStoryRequest):
    """Create a Linear story from an approved suggestion."""
    try:
        result = await create_story(
            body.title,
            body.description,
            body.priority,
            body.parent,
            body.acceptance_criteria,
            body.state,
            body.profile,
            body.labels,
        )
    except NotReadyError as exc:
        logger.warning("story not ready: %s", exc)
        raise HTTPException(status_code=409, detail=str(exc))
    except ProfileLabelError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        logger.error("upstream error creating story: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
    return CreateStoryResponse(**result)


@router.post(
    "/po/create-from-input",
    response_model=CreateStoryFromInputResponse,
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
)
async def po_create_story_from_input(body: CreateStoryFromInputRequest):
    """Create a new Linear story from free-form stakeholder input."""
    try:
        result = await create_story_from_input(
            body.input, body.profile, body.template_id
        )
    except ProfileLabelError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        logger.error("upstream error creating story from input: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
    return CreateStoryFromInputResponse(**result)


@router.get(
    "/po/capture-status",
    response_model=CaptureStatusResponse,
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
    name="po_capture_status",
)
async def po_capture_status():
    try:
        items = await list_capture_status()
        return CaptureStatusResponse(
            items=[CaptureSourceStatus(**item) for item in items]
        )
    except UpstreamError as exc:
        logger.error("capture status listing failed: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.get(
    "/api/v1/ux/suggest-stories",
    response_model=UxSuggestionListResponse,
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
)
@router.get(
    "/po/ux-suggestions",
    response_model=UxSuggestionListResponse,
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
    name="po_ux_suggestions",
)
async def po_ux_suggestions(
    request: Request,
    limit: int = DEFAULT_SUGGESTION_LIMIT,
    status: str = STATUS_OPEN,
    profile: str | None = None,
):
    try:
        if "status" not in request.query_params and profile is None:
            items = await list_ux_suggestions(limit=limit)
        else:
            items = await list_ux_suggestions(
                limit=limit, status=status, profile=profile
            )
        return UxSuggestionListResponse(items=[UxSuggestion(**item) for item in items])
    except UpstreamError as exc:
        logger.error("UX suggestion listing failed: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc)) from exc


def _ux_suggestion_actor(explicit: str | None, claims: CognitoClaims | None) -> str:
    return (
        (explicit or "").strip()
        or (claims and (claims.email or claims.username or claims.sub))
        or "admin"
    )


def _ux_suggestion_error(exc: Exception, suggestion_id: str) -> HTTPException:
    if isinstance(exc, SuggestionNotFoundError):
        status = 404
    elif isinstance(exc, SuggestionStateError):
        status = 409
    elif isinstance(exc, ValueError):
        status = 400
    else:
        status = 502
        logger.error(
            "UX suggestion %s verdict failed: %s",
            suggestion_id,
            exc,
            exc_info=not isinstance(exc, UpstreamError),
        )
    return HTTPException(status_code=status, detail=str(exc))


@router.post(
    "/api/v1/ux/suggest-stories/{suggestion_id}/accept",
    response_model=UxSuggestionCreateResponse,
    tags=["product-owner"],
)
@router.post(
    "/po/ux-suggestions/{suggestion_id}/create-story",
    response_model=UxSuggestionCreateResponse,
    tags=["product-owner"],
    name="po_ux_suggestion_create_story",
)
async def po_ux_suggestion_create_story(
    suggestion_id: str,
    body: UxSuggestionAcceptRequest | None = None,
    claims: CognitoClaims | None = Depends(require_admin),
):
    actor = _ux_suggestion_actor(body.accepted_by if body else None, claims)
    try:
        return UxSuggestionCreateResponse(
            **await create_story_from_ux_suggestion(suggestion_id, accepted_by=actor)
        )
    except Exception as exc:
        raise _ux_suggestion_error(exc, suggestion_id) from exc


@router.post(
    "/api/v1/ux/suggest-stories/{suggestion_id}/dismiss",
    response_model=UxSuggestion,
    tags=["product-owner"],
)
@router.post(
    "/po/ux-suggestions/{suggestion_id}/dismiss",
    response_model=UxSuggestion,
    tags=["product-owner"],
    name="po_ux_suggestion_dismiss",
)
async def po_ux_suggestion_dismiss(
    suggestion_id: str,
    body: UxSuggestionDismissRequest | None = None,
    claims: CognitoClaims | None = Depends(require_admin),
):
    actor = _ux_suggestion_actor(body.dismissed_by if body else None, claims)
    try:
        return await dismiss_ux_suggestion(
            suggestion_id, reason=body.reason if body else "", dismissed_by=actor
        )
    except (
        SuggestionNotFoundError,
        SuggestionStateError,
        ValueError,
        UpstreamError,
    ) as exc:
        raise _ux_suggestion_error(exc, suggestion_id) from exc


@router.post(
    "/po/decision",
    response_model=DecisionResponse,
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
)
async def po_decision(body: DecisionRequest):
    """Apply a product-owner decision (approved/denied/postponed) and log it to the wiki."""
    try:
        result = await decide(
            body.title, body.description, body.priority, body.decision
        )
    except UpstreamError as exc:
        logger.error("upstream error recording decision: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
    return DecisionResponse(**result)


@router.post(
    "/po/next-story/decision",
    response_model=DecisionResponse,
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
)
async def po_next_decision(body: NextDecisionRequest):
    """Apply/discard a next-story suggestion; approved moves it to Todo."""
    try:
        result = await decide_next(body.identifier, body.title, body.decision)
    except UpstreamError as exc:
        logger.error("upstream error recording next-story decision: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
    return DecisionResponse(**result)


@router.get(
    "/po/story/{identifier}/specs",
    response_model=StorySpecs,
    response_model_exclude_unset=True,
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
)
async def po_get_story_specs(identifier: str):
    """Return a story's acceptance criteria + test notes."""
    try:
        return StorySpecs(**(await get_story_specs(identifier)))
    except IssueNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.get(
    "/po/specs",
    response_model=list[StorySpecs],
    response_model_exclude_unset=True,
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
)
async def po_list_story_specs():
    """Return every story's persisted specs (for dependency flags in the backlog)."""
    try:
        return [StorySpecs(**spec) for spec in await list_story_specs(strict=True)]
    except (UpstreamError, httpx.HTTPError) as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post(
    "/po/story/{identifier}/specs",
    response_model=StorySpecs,
    response_model_exclude_unset=True,
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
)
async def po_set_story_specs(identifier: str, body: StorySpecsRequest):
    """Persist a story's acceptance criteria + test notes."""
    try:
        specs = await set_story_specs(
            identifier,
            body.acceptance_criteria,
            body.test_notes,
            body.copilot_prompt,
            body.blocked_by,
            body.rollback_steps,
            body.failure_handling,
            body.test_evidence,
        )
    except IssueNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return StorySpecs(**specs)


@router.post(
    "/po/story/{identifier}/pick",
    response_model=PickStoryResponse,
    tags=["product-owner"],
)
async def po_pick_story(
    identifier: str,
    agent: str | None = None,
    claims: CognitoClaims | None = Depends(require_admin),
):
    """Mark a backlog story as picked up (Todo)."""
    try:
        result = await pick_story(
            identifier,
            assignee_email=claims.email if claims else None,
            agent=agent,
        )
    except NotReadyError as exc:
        logger.warning("story not ready: %s", exc)
        raise HTTPException(status_code=409, detail=str(exc))
    except UpstreamError as exc:
        logger.error("story pick failed: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
    return PickStoryResponse(**result)


@router.post(
    "/po/story/{identifier}/pick-main",
    response_model=PickMainStoryResponse,
    tags=["product-owner"],
)
async def po_pick_main_story(
    identifier: str,
    agent: str | None = None,
    claims: CognitoClaims | None = Depends(require_admin),
):
    """Pick a main story and its unfinished children under one branch."""
    try:
        result = await pick_main_story(
            identifier,
            assignee_email=claims.email if claims else None,
            agent=agent,
        )
    except NotReadyError as exc:
        logger.warning("story not ready: %s", exc)
        raise HTTPException(status_code=409, detail=str(exc))
    except UpstreamError as exc:
        logger.error("main story pick failed: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return PickMainStoryResponse(**result)


@router.get(
    "/po/story/{identifier}/merge-status",
    response_model=MainStoryMergeStatusResponse,
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
)
async def po_main_story_merge_status(identifier: str):
    """Report whether all children of a main story are finished."""
    result = await main_story_merge_ready(identifier)
    return MainStoryMergeStatusResponse(**result)


@router.get(
    "/po/story/{identifier}/epic-qa-checklist",
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
)
async def po_epic_qa_checklist(identifier: str):
    """Return the epic-level QA validation checklist.

    An epic is QA-ready when:
    - All child stories are Done with individually verified acceptance criteria
    - Epic-level acceptance criteria are collectively satisfied
    - No cross-story regressions or gaps
    - Epic rollup closure to Done is possible
    """
    try:
        return await epic_qa_checklist_result(identifier)
    except UpstreamError as exc:
        logger.error("epic QA checklist failed: %s", exc)
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post(
    "/po/story/{identifier}/complete",
    response_model=CompleteStoryResponse,
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
)
async def po_complete_story(identifier: str, agent: str | None = None):
    """Mark a backlog story as done and record its completion date."""
    try:
        result = await complete_story(identifier, agent=agent)
    except UpstreamError as exc:
        logger.error("story completion failed: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
    return CompleteStoryResponse(**result)


@router.post(
    "/po/story/{identifier}/qa-review",
    response_model=QAReviewResponse,
    tags=["product-owner"],
    name="po_story_qa_review",
)
async def po_story_qa_review(
    identifier: str,
    body: QAReviewRequest,
    claims: CognitoClaims | None = Depends(require_admin),
):
    if claims is not None:
        reviewer = claims.email or claims.username or claims.sub
    else:
        reviewer = (body.agent or QA_AGENT).strip() or QA_AGENT
    try:
        kwargs = (
            {"submission_token": body.submission_token}
            if body.submission_token is not None
            else {}
        )
        # COM-27: Pass gap creation parameters
        if body.create_gap:
            kwargs["create_gap"] = body.create_gap
            if body.gap_category:
                kwargs["gap_category"] = body.gap_category
            if body.gap_severity:
                kwargs["gap_severity"] = body.gap_severity
        
        result = await submit_qa_review(
            identifier,
            body.verdict,
            body.findings,
            body.evidence,
            agent=reviewer,
            **kwargs,
        )
    except UpstreamError as exc:
        logger.error("story QA review failed: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return QAReviewResponse(**result)


@router.post(
    "/po/epic/{identifier}/qa-review",
    response_model=QAReviewResponse,
    tags=["product-owner"],
    name="po_epic_qa_review",
)
async def po_epic_qa_review(
    identifier: str,
    body: QAReviewRequest,
    claims: CognitoClaims | None = Depends(require_admin),
):
    """Perform epic-level QA review with acceptance criteria verification."""
    if claims is not None:
        reviewer = claims.email or claims.username or claims.sub
    else:
        reviewer = (body.agent or QA_AGENT).strip() or QA_AGENT
    try:
        result = await submit_epic_qa_review(
            identifier,
            body.verdict,
            body.findings,
            body.evidence,
            agent=reviewer,
        )
    except UpstreamError as exc:
        logger.error("epic QA review failed: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return QAReviewResponse(**result)


@router.post(
    "/po/agent-attribution/backfill",
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
)
async def po_backfill_agent_attribution():
    """Idempotent one-off backfill of agent attribution (homelab/macbook) for existing stories."""
    try:
        result = await backfill_agent_attribution()
    except UpstreamError as exc:
        logger.error("agent attribution backfill failed: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
    return result


@router.post(
    "/po/story/{identifier}/transition",
    response_model=TransitionResponse,
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
)
async def po_transition_story(identifier: str, body: TransitionRequest):
    """Move a story to a non-terminal workflow state (Pending/Ready/Blocked/...)."""
    try:
        result = await transition_story(identifier, body.state)
    except NotReadyError as exc:
        logger.warning("story not ready: %s", exc)
        raise HTTPException(status_code=409, detail=str(exc))
    except UpstreamError as exc:
        logger.error("story transition failed: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
    return TransitionResponse(**result)


@router.post(
    "/po/statuses/migrate",
    response_model=StatusMigrationReport,
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
)
async def po_migrate_statuses():
    """Map legacy story statuses to the closest new status (no data loss)."""
    try:
        result = await migrate_legacy_states()
    except UpstreamError as exc:
        logger.error("status migration failed: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
    return StatusMigrationReport(**result)


@router.post(
    "/po/story/{identifier}/priority",
    response_model=PriorityResponse,
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
)
async def po_set_priority(identifier: str, body: PriorityRequest):
    """Set a backlog story's priority."""
    if body.priority < 0 or body.priority > 4:
        raise HTTPException(status_code=400, detail="priority must be 0-4")
    try:
        result = await set_priority(identifier, body.priority)
    except UpstreamError as exc:
        logger.error("story priority update failed: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
    return PriorityResponse(**result)


@router.post(
    "/po/stories/bulk-priority",
    response_model=BulkPriorityResponse,
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
)
async def po_bulk_set_priority(body: BulkPriorityRequest) -> BulkPriorityResponse:
    """Set priority on many backlog stories in one call (governance audited)."""
    if body.priority < 0 or body.priority > 4:
        raise HTTPException(status_code=400, detail="priority must be 0-4")
    try:
        result = await bulk_update_priority(body.identifiers, body.priority)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        logger.error("bulk priority update failed: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return BulkPriorityResponse(**result)


@router.post(
    "/po/stories/bulk-assign-epic",
    response_model=BulkAssignEpicResponse,
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
)
async def po_bulk_assign_epic(body: BulkAssignEpicRequest) -> BulkAssignEpicResponse:
    """Assign many backlog stories to the same epic in one call (governance audited)."""
    try:
        result = await bulk_assign_epic(body.identifiers, body.epic_identifier)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        logger.error("bulk epic assign failed: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return BulkAssignEpicResponse(**result)


@router.post(
    "/po/stories/reorder",
    response_model=ReorderStoryResponse,
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
)
async def po_reorder_story(body: ReorderStoryRequest):
    """Move a story to a new position in the persisted order."""
    try:
        result = await reorder_story(body.identifier, body.before_identifier)
    except UpstreamError as exc:
        logger.error("story reorder failed: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
    return ReorderStoryResponse(**result)


@router.delete(
    "/po/story/{identifier}",
    response_model=DeleteStoryResponse,
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
)
async def po_delete_story(identifier: str):
    """Hard-delete a backlog story from Linear."""
    try:
        result = await delete_story(identifier)
    except UpstreamError as exc:
        logger.error("story deletion failed: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
    return DeleteStoryResponse(**result)


@router.post(
    "/po/digest",
    response_model=DigestResponse,
    tags=["product-owner"],
    dependencies=[Depends(require_admin_or_internal)],
)
async def po_digest():
    """Aggregate next + improvements + drift into one digest."""
    try:
        result = await digest()
    except UpstreamError as exc:
        logger.error("upstream error building digest: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
    return DigestResponse(**result)


@router.post(
    "/workflow-steps",
    response_model=WorkflowStep,
    tags=["workflow-steps"],
    dependencies=[Depends(require_admin)],
    name="workflow_step_create",
)
async def workflow_step_create(body: WorkflowStepCreateRequest):
    try:
        item = await create_step(
            name=body.name,
            purpose=body.purpose,
            outputs=body.outputs,
            research_only=body.research_only,
            order=body.order,
            params=[p.model_dump() for p in body.params],
            rollback=[r.model_dump() for r in body.rollback],
        )
        return WorkflowStep(**item)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@router.get(
    "/workflow-steps",
    response_model=WorkflowStepListResponse,
    tags=["workflow-steps"],
    dependencies=[Depends(require_admin)],
    name="workflow_step_list",
)
async def workflow_step_list():
    try:
        items = await list_steps()
        return WorkflowStepListResponse(items=[WorkflowStep(**i) for i in items])
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@router.get(
    "/workflow-steps/{step_id}",
    response_model=WorkflowStep,
    tags=["workflow-steps"],
    dependencies=[Depends(require_admin)],
    name="workflow_step_get",
)
async def workflow_step_get(step_id: str):
    try:
        item = await get_step(step_id)
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    if item is None:
        raise HTTPException(status_code=404, detail="step not found")
    return WorkflowStep(**item)


@router.patch(
    "/workflow-steps/{step_id}",
    response_model=WorkflowStep,
    tags=["workflow-steps"],
    dependencies=[Depends(require_admin)],
    name="workflow_step_update",
)
async def workflow_step_update(step_id: str, body: WorkflowStepUpdateRequest):
    try:
        item = await get_step(step_id)
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    if item is None:
        raise HTTPException(status_code=404, detail="step not found")
    updates = body.model_dump(exclude_unset=True)
    try:
        updated = await update_step(step_id, **updates)
        return WorkflowStep(**updated)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@router.delete(
    "/workflow-steps/{step_id}",
    status_code=204,
    tags=["workflow-steps"],
    dependencies=[Depends(require_admin)],
    name="workflow_step_delete",
)
async def workflow_step_delete(step_id: str):
    try:
        if not await delete_step(step_id):
            raise HTTPException(status_code=404, detail="step not found")
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@router.post(
    "/design-reviews",
    response_model=DesignReview,
    tags=["design-reviews"],
    dependencies=[Depends(require_admin)],
    name="design_review_create",
)
async def design_review_create(body: DesignReviewCreateRequest):
    try:
        item = await create_review(
            title=body.title,
            target=body.target,
            decision=body.decision,
            rationale=body.rationale,
            author=body.author,
            profile=body.profile,
        )
        return DesignReview(**item)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@router.get(
    "/design-reviews",
    response_model=DesignReviewListResponse,
    tags=["design-reviews"],
    dependencies=[Depends(require_admin)],
    name="design_review_list",
)
async def design_review_list(profile: str | None = None):
    try:
        items = await list_reviews(profile=profile)
        return DesignReviewListResponse(items=[DesignReview(**item) for item in items])
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@router.post(
    "/designer/review",
    response_model=DesignerReviewRunResponse,
    tags=["design-reviews"],
    dependencies=[Depends(require_admin)],
    name="designer_review_run",
)
async def designer_review_run(body: DesignerReviewRunRequest | None = None):
    request = body or DesignerReviewRunRequest()
    try:
        kwargs = {
            "limit": request.limit,
            "force": request.force,
            "screenshot_ids": request.screenshot_ids,
        }
        if request.profile is not None:
            kwargs["profile"] = request.profile
        result = await run_designer_review(**kwargs)
        return DesignerReviewRunResponse(**result)
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    except Exception as exc:
        logger.error("designer review run failed: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))


@router.get(
    "/design-reviews/{review_id}",
    response_model=DesignReview,
    tags=["design-reviews"],
    dependencies=[Depends(require_admin)],
    name="design_review_get",
)
async def design_review_get(review_id: str):
    try:
        item = await get_review(review_id)
        if item is None:
            raise HTTPException(status_code=404, detail="review not found")
        return DesignReview(**item)
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@router.get(
    "/design-reviews/{review_id}/history",
    response_model=DesignReviewHistoryResponse,
    tags=["design-reviews"],
    dependencies=[Depends(require_admin)],
    name="design_review_history",
)
async def design_review_history(review_id: str):
    try:
        history = await get_history(review_id)
        if history is None:
            raise HTTPException(status_code=404, detail="review not found")
        return DesignReviewHistoryResponse(
            id=review_id,
            versions=[DesignReviewVersion(**version) for version in history],
        )
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@router.patch(
    "/design-reviews/{review_id}",
    response_model=DesignReview,
    tags=["design-reviews"],
    dependencies=[Depends(require_admin)],
    name="design_review_update",
)
async def design_review_update(
    review_id: str,
    body: DesignReviewUpdateRequest,
):
    try:
        item = await get_review(review_id)
        if item is None:
            raise HTTPException(status_code=404, detail="review not found")
        updated = await update_review(
            review_id,
            **body.model_dump(exclude_unset=True),
        )
        return DesignReview(**updated)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@router.delete(
    "/design-reviews/{review_id}",
    status_code=204,
    tags=["design-reviews"],
    dependencies=[Depends(require_admin)],
    name="design_review_delete",
)
async def design_review_delete(review_id: str):
    try:
        deleted = await delete_review(review_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="review not found")
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


# ─── Phased content routes (blog + script) ─────


def _register_content_routes(router, flow, pipeline, suggest_topics_fn):
    """Register the phased content routes for one flow ('blog' | 'script')."""

    @router.post(
        f"/{flow}/items",
        response_model=ContentItem,
        tags=[flow],
        dependencies=[Depends(require_admin)],
        name=f"{flow}_create_item",
    )
    async def _create(body: IdeaRequest):
        item = await store_create_item(
            flow, body.topic, body.angle, audience=body.audience, tone=body.tone
        )
        return ContentItem(**item)

    @router.get(
        f"/{flow}/items",
        response_model=ContentItemListResponse,
        tags=[flow],
        dependencies=[Depends(require_admin)],
        name=f"{flow}_list_items",
    )
    async def _list(phase: str | None = None):
        items = await store_list_items(kind=flow, phase=phase)
        return ContentItemListResponse(items=[ContentItem(**i) for i in items])

    @router.get(
        f"/{flow}/items/{{item_id}}",
        response_model=ContentItem,
        tags=[flow],
        dependencies=[Depends(require_admin)],
        name=f"{flow}_get_item",
    )
    async def _get(item_id: str):
        item = await store_get_item(item_id)
        if item is None:
            raise HTTPException(status_code=404, detail="item not found")
        return ContentItem(**item)

    @router.post(
        f"/{flow}/items/{{item_id}}/advance",
        response_model=ContentItem,
        tags=[flow],
        dependencies=[Depends(require_admin)],
        name=f"{flow}_advance",
    )
    async def _advance(item_id: str):
        item = await store_get_item(item_id)
        if item is None:
            raise HTTPException(status_code=404, detail="item not found")
        try:
            updated = await pipeline.advance(item)
        except UpstreamError as exc:
            logger.error("%s advance failed: %s", flow, exc)
            raise HTTPException(status_code=502, detail=str(exc))
        return ContentItem(**updated)

    @router.post(
        f"/{flow}/items/{{item_id}}/back",
        response_model=ContentItem,
        tags=[flow],
        dependencies=[Depends(require_admin)],
        name=f"{flow}_back",
    )
    async def _back(item_id: str, body: BackRequest):
        item = await store_get_item(item_id)
        if item is None:
            raise HTTPException(status_code=404, detail="item not found")
        if not is_valid_phase(body.phase):
            raise HTTPException(status_code=400, detail=f"invalid phase: {body.phase}")
        updated = await store_update_item(item_id, phase=body.phase)
        return ContentItem(**updated)

    @router.patch(
        f"/{flow}/items/{{item_id}}",
        response_model=ContentItem,
        tags=[flow],
        dependencies=[Depends(require_admin)],
        name=f"{flow}_patch_item",
    )
    async def _patch(item_id: str, body: ContentPatchRequest):
        item = await store_get_item(item_id)
        if item is None:
            raise HTTPException(status_code=404, detail="item not found")
        updates = body.model_dump(exclude_unset=True)
        updated = await store_update_item(item_id, **updates)
        return ContentItem(**updated)

    @router.post(
        f"/{flow}/items/{{item_id}}/revise",
        response_model=ContentItem,
        tags=[flow],
        dependencies=[Depends(require_admin)],
        name=f"{flow}_revise",
    )
    async def _revise(item_id: str, body: ReviseRequest):
        item = await store_get_item(item_id)
        if item is None:
            raise HTTPException(status_code=404, detail="item not found")
        try:
            updated = await pipeline.revise(item, body.scope, body.keep_sections)
        except UpstreamError as exc:
            logger.error("%s revise failed: %s", flow, exc)
            raise HTTPException(status_code=502, detail=str(exc))
        return ContentItem(**updated)

    @router.post(
        f"/{flow}/items/{{item_id}}/enhance",
        response_model=ContentItem,
        tags=[flow],
        dependencies=[Depends(require_admin)],
        name=f"{flow}_enhance",
    )
    async def _enhance(item_id: str, body: EnhanceRequest):
        item = await store_get_item(item_id)
        if item is None:
            raise HTTPException(status_code=404, detail="item not found")
        try:
            updated = await pipeline.enhance(item, body.instruction)
        except UpstreamError as exc:
            logger.error("%s enhance failed: %s", flow, exc)
            raise HTTPException(status_code=502, detail=str(exc))
        return ContentItem(**updated)

    @router.delete(
        f"/{flow}/items/{{item_id}}",
        status_code=204,
        tags=[flow],
        dependencies=[Depends(require_admin)],
        name=f"{flow}_delete_item",
    )
    async def _delete(item_id: str):
        if not await store_delete_item(item_id):
            raise HTTPException(status_code=404, detail="item not found")

    @router.post(
        f"/{flow}/topics",
        response_model=TopicSuggestResponse,
        tags=[flow],
        dependencies=[Depends(require_admin)],
        name=f"{flow}_topics",
    )
    async def _topics(body: TopicSuggestRequest):
        try:
            return TopicSuggestResponse(topics=await suggest_topics_fn(body.niche))
        except UpstreamError as exc:
            logger.error("%s topic suggestion failed: %s", flow, exc)
            raise HTTPException(status_code=502, detail=str(exc))


_register_content_routes(router, "blog", blog_pipeline, suggest_blog_topics)
_register_content_routes(router, "script", script_pipeline, suggest_topics)


# ─── Anomaly detection ──────────────────────────


@router.get(
    "/anomalies",
    response_model=AnomalyFeedResponse,
    tags=["system"],
    dependencies=[Depends(require_admin)],
)
async def anomalies():
    """Flag cluster anomalies with a probable cause, deep-linked to logs/metrics."""
    return AnomalyFeedResponse(anomalies=await run_scan())


# ─── Code-analysis agent (Apollo) ─────────────────


@router.post(
    "/api/v1/code/analyze",
    response_model=CodeAnalysisResponse,
    tags=["code-analysis"],
    dependencies=[Depends(require_admin)],
)
async def code_analyze(body: CodeAnalyzeRequest):
    """Analyze a story against the real repos (Apollo)."""
    try:
        result = await analyze_story(body.identifier, repo_context=body.repo_context)
        return CodeAnalysisResponse(**result)
    except UpstreamError as exc:
        logger.error("code analysis failed: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))


# ─── QA feature scanner (COM-53) ──────────────────


@router.post(
    "/api/v1/qa/analyze",
    response_model=QaFeatureScanResponse,
    tags=["qa"],
    dependencies=[Depends(require_admin)],
)
async def qa_feature_analyze(body: QaAnalyzeRequest | None = None):
    """Scan features/routes/endpoints in the profile scope and document business logic."""
    payload = body or QaAnalyzeRequest()
    try:
        result = await analyze_qa_features(payload.profile, feature=payload.feature)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return QaFeatureScanResponse(**result)


@router.get(
    "/api/v1/qa/features",
    response_model=QaFeatureDocListResponse,
    tags=["qa"],
    dependencies=[Depends(require_admin)],
)
async def qa_feature_docs(profile: str | None = None):
    """List stored QA business-logic documentation per feature."""
    try:
        docs = await list_feature_docs(profile)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return QaFeatureDocListResponse(items=docs, count=len(docs))


@router.get(
    "/api/v1/code/analyses",
    response_model=CodeAnalysisListResponse,
    tags=["code-analysis"],
    dependencies=[Depends(require_admin)],
)
async def code_analyses():
    """List stored Apollo code analyses (newest first is handled by the store)."""
    items = await list_analyses()
    return CodeAnalysisListResponse(items=[CodeAnalysis(**item) for item in items])


@router.get(
    "/api/v1/code/coverage",
    tags=["code-analysis"],
    dependencies=[Depends(require_admin)],
)
async def code_get_coverage():
    """Return the deterministic file-level code coverage summary."""
    return await compute_coverage()


@router.get(
    "/api/v1/code/sweep-runs",
    tags=["code-analysis"],
    dependencies=[Depends(require_admin)],
)
async def code_sweep_runs(limit: int = 10):
    try:
        runs = await list_sweep_runs(limit=limit)
    except UpstreamError as exc:
        logger.error("code sweep runs listing failed: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
    return {"items": runs}


@router.get(
    "/api/v1/code/analyze/{identifier}",
    response_model=CodeAnalysisResponse,
    tags=["code-analysis"],
    dependencies=[Depends(require_admin)],
)
async def code_get_analysis(identifier: str):
    """Read a stored Apollo analysis for a story identifier."""
    result = await get_analysis(identifier)
    if result is None:
        raise HTTPException(status_code=404, detail="analysis not found")
    return CodeAnalysisResponse(**result)


@router.get(
    "/api/v1/code/findings",
    response_model=CodeFindingListResponse,
    tags=["code-analysis"],
    dependencies=[Depends(require_admin)],
)
async def code_list_findings(
    status: str | None = None,
    repo: str | None = None,
    severity: str | None = None,
    category: str | None = None,
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
):
    """List persisted code-analysis findings with status/repo/severity/category filters."""
    try:
        result = await list_findings(
            status=status,
            repo=repo,
            severity=severity,
            category=category,
            limit=limit,
            offset=offset,
        )
        return CodeFindingListResponse(
            items=[CodeFinding(**item) for item in result.get("items", [])]
        )
    except UpstreamError as exc:
        logger.error("code findings listing failed: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))


@router.post(
    "/api/v1/code/findings/{finding_id}/approve",
    response_model=CodeFindingApproveResponse,
    tags=["code-analysis"],
    dependencies=[Depends(require_admin)],
)
async def code_approve_finding(finding_id: str):
    """Approve a finding; creates exactly one story and is idempotent."""
    try:
        result = await approve_finding(finding_id)
        identifier = str(result.get("created_identifier") or "")
        return CodeFindingApproveResponse(**result, identifier=identifier)
    except FindingNotFoundError:
        raise HTTPException(status_code=404, detail="finding not found")
    except UpstreamError as exc:
        logger.error("code finding approval failed: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))


@router.post(
    "/api/v1/code/findings/{finding_id}/dismiss",
    response_model=CodeFinding,
    tags=["code-analysis"],
    dependencies=[Depends(require_admin)],
)
async def code_dismiss_finding(finding_id: str, body: CodeFindingDismissRequest):
    """Dismiss a finding with a reason; upsert suppresses the fingerprint."""
    try:
        result = await dismiss_finding(finding_id, body.reason)
        return CodeFinding(**result)
    except FindingNotFoundError:
        raise HTTPException(status_code=404, detail="finding not found")
    except UpstreamError as exc:
        logger.error("code finding dismiss failed: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))


@router.post(
    "/api/v1/code/suggest-stories",
    response_model=CodeSuggestionListResponse,
    tags=["code-analysis"],
    dependencies=[Depends(require_admin)],
)
async def code_suggest_stories(body: CodeSuggestRequest):
    """Propose new improvement stories grounded in real code (Apollo). Propose-only."""
    try:
        result = await suggest_improvement_stories(body.areas or None, body.limit)
        return CodeSuggestionListResponse(
            items=[CodeSuggestion(**item) for item in result]
        )
    except UpstreamError as exc:
        logger.error("code suggestions failed: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))


@router.get(
    "/api/v1/code/suggest-stories",
    response_model=CodeSuggestionListResponse,
    tags=["code-analysis"],
    dependencies=[Depends(require_admin)],
)
async def code_list_suggestions():
    """List pending Apollo story suggestions (not yet accepted/dismissed)."""
    try:
        result = await list_suggestions(status="pending")
        return CodeSuggestionListResponse(
            items=[CodeSuggestion(**item) for item in result]
        )
    except UpstreamError as exc:
        logger.error("code suggestions listing failed: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))


@router.post(
    "/api/v1/code/suggest-stories/{suggestion_id}/accept",
    response_model=CodeSuggestionAcceptResponse,
    tags=["code-analysis"],
    dependencies=[Depends(require_admin)],
)
async def code_accept_suggestion(suggestion_id: str):
    """Accept an Apollo suggestion, creating a Linear story from it."""
    try:
        result = await accept_suggestion(suggestion_id)
        return CodeSuggestionAcceptResponse(**result)
    except UpstreamError as exc:
        logger.error("code suggestion acceptance failed: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))


@router.post(
    "/api/v1/code/suggest-stories/{suggestion_id}/dismiss",
    tags=["code-analysis"],
    dependencies=[Depends(require_admin)],
)
async def code_dismiss_suggestion(suggestion_id: str):
    """Dismiss an Apollo suggestion without creating a story."""
    try:
        return await dismiss_suggestion(suggestion_id)
    except UpstreamError as exc:
        logger.error("code suggestion dismissal failed: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))


@router.post(
    "/api/v1/code/service-proposals",
    response_model=ServiceProposalListResponse,
    tags=["code-analysis"],
    dependencies=[Depends(require_admin)],
)
async def code_service_proposals(body: ServiceProposalRequest):
    try:
        result = await propose_service_changes(body.service, body.focus)
        return ServiceProposalListResponse(
            items=[ServiceProposal(**proposal) for proposal in result]
        )
    except UpstreamError as exc:
        logger.error("service proposal generation failed: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))


@router.get(
    "/api/v1/code/service-proposals",
    response_model=ServiceProposalListResponse,
    tags=["code-analysis"],
    dependencies=[Depends(require_admin)],
)
async def code_list_service_proposals():
    try:
        result = await list_service_proposals(status="pending")
        return ServiceProposalListResponse(
            items=[ServiceProposal(**proposal) for proposal in result]
        )
    except UpstreamError as exc:
        logger.error("service proposal listing failed: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))


@router.post(
    "/api/v1/code/service-proposals/{proposal_id}/accept",
    response_model=ServiceProposalAcceptResponse,
    tags=["code-analysis"],
    dependencies=[Depends(require_admin)],
)
async def code_accept_service_proposal(proposal_id: str):
    try:
        result = await accept_service_proposal(proposal_id)
        return ServiceProposalAcceptResponse(**result)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except UpstreamError as exc:
        logger.error("service proposal acceptance failed: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))


@router.post(
    "/api/v1/code/service-proposals/{proposal_id}/dismiss",
    tags=["code-analysis"],
    dependencies=[Depends(require_admin)],
)
async def code_dismiss_service_proposal(proposal_id: str):
    try:
        return await dismiss_service_proposal(proposal_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except UpstreamError as exc:
        logger.error("service proposal dismissal failed: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))


@router.post(
    "/api/v1/code/decomposition",
    tags=["code-analysis"],
    dependencies=[Depends(require_admin)],
)
async def code_decomposition():
    try:
        return await suggest_decomposition()
    except UpstreamError as exc:
        logger.error("decomposition suggestion failed: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))


@router.get(
    "/api/v1/code/decomposition",
    tags=["code-analysis"],
    dependencies=[Depends(require_admin)],
)
async def code_list_decomposition():
    result = await list_decomposition_reports()
    return {"items": result}


@router.post(
    "/api/v1/code/decomposition/{report_id}/candidates/{index}/accept",
    tags=["code-analysis"],
    dependencies=[Depends(require_admin)],
)
async def code_accept_decomposition_candidate(report_id: str, index: int):
    """Create a Linear story from one decomposition candidate."""
    try:
        return await accept_decomposition_candidate(report_id, index)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except UpstreamError as exc:
        logger.error("decomposition candidate accept failed: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))


@router.get(
    "/api/v1/code/markers",
    response_model=MarkerScanResponse,
    tags=["code-analysis"],
    dependencies=[Depends(require_admin)],
)
async def code_scan_markers():
    """Scan the repos for tech-debt comment markers (read-only preview)."""
    try:
        markers = scan_markers()
        suppressions = scan_suppressions()
    except Exception as exc:  # noqa: BLE001 — show scan errors in the UI
        logger.error("marker scan failed: %s", exc)
        raise HTTPException(status_code=502, detail="Code marker scan failed") from exc
    counts = build_marker_counts(markers, suppressions)
    logger.info(
        "marker scan: %d real, %d suppressed", counts["real"], counts["suppressed"]
    )
    return MarkerScanResponse(
        items=[MarkerItem(**marker) for marker in markers],
        count=len(markers),
        suppressions=[MarkerItem(**suppression) for suppression in suppressions],
        counts=MarkerCounts(**counts),
    )


@router.post(
    "/api/v1/code/markers/emit",
    response_model=MarkerEmitResponse,
    tags=["code-analysis"],
    dependencies=[Depends(require_admin)],
)
async def code_emit_marker_stories(limit: int = 10):
    """Turn deduplicated tech-debt comment markers into tracked backlog stories (COM-785)."""
    try:
        backlog = await get_backlog()
    except Exception as exc:  # noqa: BLE001 — dedupe is best-effort; still emit
        logger.warning("markers: failed to load backlog for dedupe: %s", exc)
        backlog = []
    try:
        result = await emit_marker_stories(backlog, limit=limit)
    except UpstreamError as exc:
        logger.error("marker story emit failed: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
    return MarkerEmitResponse(**result)


# ─── Oracle scope profile allocations (COM-1661) ───


@router.put(
    "/api/v1/oracle/scope/profiles/allocations",
    response_model=ScopeAllocations,
    dependencies=[Depends(require_admin)],
    responses={422: {"model": ScopeProfileValidationDetail}},
    tags=["oracle"],
)
async def update_oracle_scope_allocations(body: dict) -> ScopeAllocations:
    """Replace the per-profile work allocations (validated, sum must be 100)."""
    try:
        current = await get_stored_allocations()
        validated = validate_allocations(body, current=current, names=ALLOCATION_NAMES)
        result = await set_allocations(validated, actor="admin")
    except ProfileValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.to_detail()) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    logger.info("Updated scope allocations: %s", result)
    return ScopeAllocations(**result)


# ─── Suggest-next snapshot (COM-1742) ───

SUGGEST_SNAPSHOT_APP = "po"
SUGGEST_SNAPSHOT_ID = "suggest-next-snapshot"
SUGGEST_SNAPSHOT_LIMIT = 20


def _snake_case_key(key: str) -> str:
    """Convert a camelCase or PascalCase field key to snake_case."""
    out = []
    for index, char in enumerate(key):
        if char.isupper() and index > 0 and not key[index - 1].isupper():
            out.append("_")
        out.append(char.lower())
    return "".join(out)


def _snake_case_story(item: dict[str, Any]) -> dict[str, Any]:
    """Return a story mapping with snake_case keys (values untouched, ordering preserved)."""
    return {_snake_case_key(str(key)): value for key, value in item.items()}


def build_focus_backlog(result: dict[str, Any]) -> dict[str, Any]:
    """Build the focus-first backlog payload from a suggest_next result.

    Caps the backlog at SUGGEST_SNAPSHOT_LIMIT (20) stories without re-sorting
    (suggest_next already returns focus-first ordering), normalises story field
    keys to snake_case, and preserves the result metadata fields.
    """
    source = result if isinstance(result, dict) else {}
    raw_backlog = source.get("backlog")
    backlog_items = raw_backlog if isinstance(raw_backlog, list) else []
    stories: list[dict[str, Any]] = []
    for item in backlog_items[:SUGGEST_SNAPSHOT_LIMIT]:
        if isinstance(item, dict):
            stories.append(_snake_case_story(item))
    payload: dict[str, Any] = {
        _snake_case_key(str(key)): value
        for key, value in source.items()
        if key != "backlog"
    }
    payload["backlog"] = stories
    return payload


async def refresh_suggest_snapshot(limit: int = SUGGEST_SNAPSHOT_LIMIT) -> dict:
    """Call suggest_next(limit=20) and persist the focus-first backlog snapshot.

    Writes the returned backlog to the Clio KV snapshot item keyed by
    (SUGGEST_SNAPSHOT_APP, SUGGEST_SNAPSHOT_ID), preserving suggest_next's
    focus-first ordering and ISO created_at/updated_at timestamps.
    """
    try:
        existing = await get_item(SUGGEST_SNAPSHOT_APP, SUGGEST_SNAPSHOT_ID)
    except Exception as exc:  # noqa: BLE001 — refresh must survive read failures
        logger.warning("failed to load existing suggest snapshot: %s", exc)
        existing = None

    now = datetime.now(timezone.utc).isoformat()
    created_at = existing.get("created_at") if isinstance(existing, dict) else None
    if not isinstance(created_at, str) or not created_at:
        created_at = now
    try:
        result = await suggest_next(limit=limit)
        if not isinstance(result, dict):
            raise ValueError("suggest_next result must be a dict")
        backlog_value = result.get("backlog")
        if backlog_value is not None and not isinstance(backlog_value, list):
            raise ValueError("suggest_next backlog must be a list")
    except Exception as exc:  # noqa: BLE001 — refresh must survive upstream failures
        logger.error("failed to refresh suggest-next snapshot: %s", exc)
        result = {}
    focus_payload = build_focus_backlog(result)
    backlog = focus_payload.get("backlog", [])
    snapshot = {
        **focus_payload,
        "created_at": created_at,
        "updated_at": now,
        "computed_at": now,
    }
    summary = await put_item(SUGGEST_SNAPSHOT_APP, SUGGEST_SNAPSHOT_ID, **snapshot)
    logger.info("refreshed suggest-next snapshot with %d items", len(backlog))
    return summary


@router.get("/agents", response_model=AgentListResponse)
async def list_agents(profile: str | None = None) -> AgentListResponse:
    """List agents in the team org chart, optionally enabled for a profile."""
    items = await build_agents()
    if profile:
        try:
            enabled = {
                record.agent_id
                for record in await list_agent_records(profile=profile)
            }
            items = [item for item in items if item.id in enabled]
        except Exception as exc:  # noqa: BLE001 — registry listing fails soft
            logger.warning("failed to filter agents for profile %s: %s", profile, exc)
    logger.info("agents listed: count=%d", len(items))
    return AgentListResponse(items=items)


@router.get("/agents/registry", response_model=AgentRegistryListResponse)
@router.get("/agent-registry", response_model=AgentRegistryListResponse)
async def list_agent_registry(profile: str | None = None) -> AgentRegistryListResponse:
    """List agent registry entries from Clio KV with profile-aware objectives."""
    items = await build_agent_registry(profile=profile)
    logger.info("agent registry listed: count=%d, profile=%s", len(items), profile)
    return AgentRegistryListResponse(items=items)


get_agent_registry = list_agent_registry
list_agents_registry = list_agent_registry
