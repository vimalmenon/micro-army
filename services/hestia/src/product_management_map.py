"""Machine-readable Product Management feature map."""

from clio_client import put_wiki_article

PRODUCT_OWNER_FRONTEND_ROUTES: list[str] = [
    "/product-owner/overview",
    "/product-owner/create",
    "/product-owner/backlog",
    "/product-owner/readiness",
    "/product-owner/focus",
    "/product-owner/roadmap",
    "/product-owner/traceability",
    "/product-owner/coverage",
]

PRODUCT_OWNER_API_ENDPOINTS: list[str] = [
    "GET /po/backlog",
    "GET /po/roadmap",
    "GET /po/traceability",
    "GET /po/readiness",
    "GET /po/coverage-gaps",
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
        "Linear (COM team), read via "
        "`services/hestia/src/linear_client.py` "
        "(`get_backlog`, `get_issue`, `create_issue`, `update_state`, "
        "`update_priority`, `update_assignee`).",
        "- Story suggestion / ranking / pick / focus orchestration -> "
        "`services/hestia/src/po.py` "
        "(`suggest_next`, `suggest_story`, `suggest_improvements`, `pick_story`, "
        "`decide_next`, `set_focus`/`get_focus`, `build_roadmap`, "
        "`build_traceability`, `backlog_readiness`, `burn_down`, "
        "`build_coverage_gaps`).",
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
        "(APIRouter, `tags=[\"product-owner\"]`, admin-gated via "
        "`require_admin`).",
        "- Backlog hygiene -> `services/hestia/src/backlog_cleanup.py`.",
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
            "read-only documentation; no Product Owner story actually writes "
            "status back to Linear - the PO ranks/suggests/picks stories, but "
            "Linear board transitions are applied by the autonomous "
            "story-finisher agent, not by this doc or the PO endpoints "
            "themselves.",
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
