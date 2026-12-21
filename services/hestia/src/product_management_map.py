"""Machine-readable Product Management feature map."""

from clio_client import put_wiki_article

PRODUCT_OWNER_FRONTEND_ROUTES: list[str] = [
    "/product-owner/overview",
    "/product-owner/epics",
    "/stories/backlog",
    "/stories/create",
]

PRODUCT_OWNER_API_ENDPOINTS: list[str] = [
    "GET /po/backlog",
    "GET /po/roadmap",
    "GET /po/traceability",
    "GET /po/readiness",
    "GET /po/coverage-gaps",
    "POST /po/stories/{identifier}/assign-epic",
    "GET /po/burndown",
    "GET /po/focus",
    "POST /po/focus",
    "POST /po/focus/suggest",
    "POST /po/roadmap/sync",
    "POST /po/suggest-next",
    "POST /po/suggest-story",
    "POST /po/suggest-improvements",
    "POST /po/create-story",
    "POST /po/create-from-input",
    "POST /po/next-story/decision",
    "POST /po/decision",
    "GET /po/duplicates",
    "GET /po/oracle-approvals",
    "POST /po/statuses/migrate",
    "POST /po/stories/reorder",
    "GET /po/specs",
    "POST /po/sync",
    "GET /po/wiki",
    "GET /po/wiki/drift",
    "GET /po/digest",
]


def render_product_management_map() -> str:
    """Render the Product Management feature map as Markdown."""
    capabilities = [
        "- Backlog / epics / stories / acceptance criteria source of truth -> "
        "selected issue store via `services/hestia/src/issue_client.py` "
        "(`mnemosyne_client.py` when ISSUE_STORE=mnemosyne - current homelab "
        "production; legacy read-only/fallback `linear_client.py` for the COM "
        "team).",
        "- Story suggestion / ranking / pick / focus orchestration -> "
        "`services/hestia/src/po.py` "
        "(`suggest_next`, `suggest_story`, `suggest_improvements`, `pick_story`, "
        "`decide_next`, `set_focus`/`get_focus`, `build_roadmap`, "
        "`build_traceability`, `backlog_readiness`, `burn_down`, "
        "`build_coverage_gaps`).",
        "- Epic coverage report -> `po.build_coverage_gaps` lists active orphan "
        "stories plus empty and stale epics; `po.assign_story_to_epic` supports "
        "one-click orphan assignment from report rows.",
        "- Product Owner decision log -> wiki article id `product-decisions`, "
        "appended by `po.record_decision`.",
        "- Roadmap snapshot -> wiki article id `product-roadmap`, written by "
        "`po.sync_roadmap`.",
        "- Story template / Definition of Ready -> wiki articles "
        "`pm-story-template` and `story-definition-of-ready`.",
        "- Wiki / knowledge persistence -> "
        "`services/hestia/src/clio_client.py` "
        "(`put_wiki_article`, `put_item`, `query_items`) backed by Clio "
        "(DynamoDB).",
        "- Feature classification (slugs `po`/`product-owner`) -> "
        "`services/hestia/src/feature_classifier.py`.",
        "- Feature/route registry -> "
        "`services/hestia/src/feature_catalog.py` "
        "(`FEATURE_ROUTES`, `FEATURE_API_ENDPOINTS`).",
        "- Route registration -> `services/hestia/src/sophia_routes.py` "
        '(APIRouter, `tags=["product-owner"]`, admin-gated via '
        "`require_admin`).",
        "- Backlog hygiene -> `services/hestia/src/backlog_cleanup.py`.",
        "- Business Operations independence -> backlog tooling "
        "(`linear_client.py`, `po.py`) only reads/writes the selected issue "
        "store via `issue_client.py` and does not import, gate, or block "
        "Business Operations lead, pipeline, or portfolio delivery; backlog "
        "tooling does not reference the archived Kanban or analytics stories.",
        "- RAG context line -> `services/hestia/src/rag.py`.",
        "- Oracle progress summaries -> `services/hestia/src/oracle.py` / "
        "`oracle_scope.py`.",
        "- QA roles -> `services/hestia/src/qa_store.py`.",
        "- Readiness / acceptance-criteria checks -> covered by "
        "`tests/test_readiness_checklist.py`.",
    ]
    return "\n".join(
        [
            "# Product Management Feature Map",
            "",
            "## Product Management Feature Map",
            "",
            "This map reduces discovery time by documenting Product Management "
            "capabilities and their owning services and code paths. It is "
            "read-only documentation. Product Owner endpoints rank/suggest/pick "
            "stories through the selected issue store (`ISSUE_STORE`: Mnemosyne "
            "in current homelab production, legacy Linear fallback); workflow "
            "transitions are applied by the autonomous story-finisher agent, not "
            "by this doc. Backlog tooling is independent of Business Operations "
            "delivery and does not gate lead, pipeline, or portfolio features.",
            "",
            "## Capabilities → Owning service",
            "",
            *capabilities,
            "",
            "## Frontend routes",
            "",
            "\n".join(f"- `{r}`" for r in PRODUCT_OWNER_FRONTEND_ROUTES),
            "",
            "## API endpoints",
            "",
            "\n".join(f"- `{endpoint}`" for endpoint in PRODUCT_OWNER_API_ENDPOINTS),
        ]
    )


async def sync_product_management_map() -> dict:
    """Publish the current Product Management feature map to the wiki."""
    markdown = render_product_management_map()
    return await put_wiki_article(
        "product-management-feature-map",
        "Product Management Feature Map",
        markdown,
        ["product", "product-owner", "architecture"],
    )
