"""Feature catalog assembled from curated Clio records and live rollups."""

import asyncio
import logging
import time
from datetime import datetime, timezone

from athena_client import list_articles
from clio_client import put_item, query_items
from feature_classifier import FEATURE_KEYS, rollup_story_features

logger = logging.getLogger(__name__)

FEATURE_CATALOG_APP = "feature-catalog"

FEATURE_ROUTES: dict[str, list[str]] = {
    "product-owner": [
        "/product-owner/overview",
        "/product-owner/epics",
        "/stories/backlog",
        "/stories/create",
    ],
    "oracle": ["/oracle"],
    "blog-writer": ["/blog-writer"],
    "youtube-script": ["/youtube-script"],
    "code-analyst": ["/code-analyst"],
    "wiki": ["/wiki"],
    "knowledge-manager": ["/qa"],
    "ux-designer": ["/screenshots"],
    "marketing": ["/leads"],
    "observability": [
        "/architecture",
        "/anomalies",
        "/release-notes",
        "/logs",
        "/activity",
        "/metrics",
        "/alerts",
    ],
    "seo": ["/seo"],
    "content-strategy": ["/content-strategy"],
    "governance": ["/governance"],
    "security": ["/security"],
}

FEATURE_API_ENDPOINTS: dict[str, list[str]] = {
    "product-owner": ["GET /po/backlog", "GET /po/roadmap", "GET /po/traceability"],
    "oracle": ["GET /api/v1/oracle/guidelines", "POST /api/v1/oracle/query"],
    "blog-writer": ["GET /blog/items", "POST /blog/items"],
    "youtube-script": ["GET /script/items", "POST /script/items"],
    "code-analyst": ["GET /api/v1/code/analyses", "POST /api/v1/code/analyze"],
    "wiki": ["GET /wiki", "GET /wiki/{id}"],
    "knowledge-manager": ["GET /qa", "POST /qa"],
    "ux-designer": ["GET /api/v1/screenshots", "POST /api/v1/screenshots"],
    "marketing": ["GET /leads"],
    "observability": [
        "GET /api/v1/services/status",
        "GET /api/v1/alerts",
        "POST /api/v1/logs/query",
    ],
    "seo": [
        "GET /api/v1/site-suggestions?site=&agent=seo&status=",
        "POST /api/v1/site-suggestions/run",
        "POST /api/v1/site-suggestions/{id}/create-story",
        "POST /api/v1/site-suggestions/{id}/dismiss",
    ],
    "content-strategy": [
        "GET /api/v1/site-suggestions?site=&agent=content-strategist&status=",
        "POST /api/v1/site-suggestions/run",
        "POST /api/v1/site-suggestions/{id}/create-story",
        "POST /api/v1/site-suggestions/{id}/dismiss",
    ],
    "governance": ["GET /api/v1/features", "POST /api/v1/features"],
    "security": ["GET /api/v1/features", "POST /api/v1/features"],
}

FEATURE_DESCRIPTIONS: dict[str, str] = {
    "product-owner": "AI product owner that ranks the backlog, suggests next stories, and manages focus.",
    "oracle": "Business decision-maker grounded in guidelines.",
    "blog-writer": "Phased pipeline that turns topics into blog drafts.",
    "youtube-script": "Phased pipeline that turns topics into YouTube scripts.",
    "code-analyst": "Apollo — analyzes code, proposes stories, and plans decompositions.",
    "wiki": "Athena knowledge base with architecture and standards articles.",
    "knowledge-manager": "Knowledge manager — answers questions from wiki or routes to specialists.",
    "ux-designer": "Screenshot library with design suggestions.",
    "marketing": "Lead capture and scoring.",
    "observability": "Cluster health, alerts, metrics, logs, and release notes.",
    "seo": "SEO agent — reviews the sites and proposes search-visibility improvements.",
    "content-strategy": "Content Strategist — reviews the sites and proposes content improvements.",
    "governance": "Governance and compliance — policies, audits, and regulatory requirements.",
    "security": "Security — vulnerability management, access control, and security hardening.",
}

FEATURE_OWNING_AGENTS: dict[str, str] = {
    "product-owner": "Product Owner",
    "oracle": "Business Oracle",
    "blog-writer": "Blog Writer",
    "youtube-script": "YouTube Script Writer",
    "code-analyst": "Code Analyst (Apollo)",
    "wiki": "Wiki (Athena)",
    "knowledge-manager": "Knowledge Manager",
    "ux-designer": "UX Designer",
    "marketing": "Marketing",
    "observability": "Observability",
    "seo": "SEO Agent",
    "content-strategy": "Content Strategist Agent",
    "governance": "Governance Officer",
    "security": "Security Officer",
}

FEATURE_DOC_SLUGS: dict[str, str] = {
    "product-owner": "product-owner",
    "oracle": "oracle",
    "blog-writer": "blog-writer",
    "youtube-script": "youtube-script",
    "code-analyst": "code-analyst",
    "wiki": "wiki",
    "knowledge-manager": "knowledge-manager",
    "ux-designer": "ux-designer",
    "marketing": "marketing",
    "observability": "observability",
    "seo": "seo",
    "content-strategy": "content-strategy",
    "governance": "governance",
    "security": "security",
}


KOKORO_FEATURE_ENTRY: dict[str, object] = {
    "id": "kokoro",
    "name": "Kokoro",
    "description": (
        "Self-hosted Kokoro text-to-speech service with an OpenAI-compatible "
        "/v1/audio/speech endpoint."
    ),
    "status": "live",
    "owning_agent": "Kokoro",
    "canonical_feature_key": None,
    "aliases": [],
    "docs_slug": None,
    "routes": [],
    "api_endpoints": ["POST /v1/audio/speech"],
    "source": "manual",
}

STATIC_FEATURE_ENTRIES: dict[str, dict[str, object]] = {
    "kokoro": KOKORO_FEATURE_ENTRY,
}


async def upsert_feature_catalog_entry(entry: dict) -> dict:
    """Create or update a feature catalog record (self-improving PO).

    Persists the given fields to the FEATURE_CATALOG_APP store and drops the
    catalog cache so the change is visible on the next build. Returns the
    stored record.
    """
    key = entry.get("id") or entry.get("key")
    if not key:
        raise ValueError("feature catalog entry needs a key")
    stored = await put_item(FEATURE_CATALOG_APP, key, **entry)
    invalidate_feature_catalog_cache()
    return stored


async def seed_feature_catalog() -> int:
    """Create missing curated feature catalog records."""
    existing = await query_items(FEATURE_CATALOG_APP)
    existing_ids = {item.get("id") for item in existing}
    created = 0

    for slug, entry in FEATURE_KEYS.items():
        if slug in existing_ids:
            continue

        name = str(entry["name"])
        await put_item(
            FEATURE_CATALOG_APP,
            slug,
            name=name,
            description=FEATURE_DESCRIPTIONS.get(slug, ""),
            status="live",
            owning_agent=FEATURE_OWNING_AGENTS.get(slug, ""),
            canonical_feature_key=name,
            aliases=list(entry["aliases"]),
            docs_slug=FEATURE_DOC_SLUGS.get(slug),
            routes=FEATURE_ROUTES.get(slug, []),
            api_endpoints=FEATURE_API_ENDPOINTS.get(slug, []),
            last_updated=datetime.now(timezone.utc).isoformat(),
            source="auto",
        )
        created += 1

    return created


CATALOG_CACHE_TTL_SECONDS = 60.0
WIKI_INDEX_CACHE_TTL_SECONDS = 1800.0

_catalog_cache: tuple[float, list[dict]] | None = None
_catalog_refresh_task: "asyncio.Task[list[dict]] | None" = None
_wiki_index_cache: tuple[float, list[dict]] | None = None


def invalidate_feature_catalog_cache() -> None:
    """Drop the cached catalog, its refresh task and the wiki index."""
    global _catalog_cache, _catalog_refresh_task, _wiki_index_cache
    _catalog_cache = None
    _catalog_refresh_task = None
    _wiki_index_cache = None


async def _wiki_articles() -> list[dict]:
    """Return the Athena wiki article list, cached briefly.

    The catalog only reads article ids and titles, and the list is expensive
    (Athena returns every article body), so it is cached for longer than the
    catalog itself.
    """
    global _wiki_index_cache
    now = time.monotonic()
    if _wiki_index_cache is not None and now < _wiki_index_cache[0]:
        return _wiki_index_cache[1]

    articles = await list_articles()
    _wiki_index_cache = (
        time.monotonic() + WIKI_INDEX_CACHE_TTL_SECONDS,
        articles,
    )
    return articles


async def _refresh_catalog() -> list[dict]:
    """Rebuild the catalog cache, keeping the previous value on failure."""
    global _catalog_cache
    try:
        entries = await _assemble_feature_catalog()
    except Exception:
        logger.warning("failed to rebuild the feature catalog", exc_info=True)
        if _catalog_cache is None:
            raise
        _catalog_cache = (
            time.monotonic() + CATALOG_CACHE_TTL_SECONDS,
            _catalog_cache[1],
        )
        return _catalog_cache[1]

    _catalog_cache = (time.monotonic() + CATALOG_CACHE_TTL_SECONDS, entries)
    return entries


async def build_feature_catalog() -> list[dict]:
    """Return curated feature records enriched with live rollup and wiki data.

    The assembled catalog is cached for ``CATALOG_CACHE_TTL_SECONDS`` because
    building it pages the whole Mnemosyne backlog, reads the Clio story-feature
    mapping and lists every wiki article. Once cached, a stale catalog is
    returned straight away and rebuilt in the background (stale-while-revalidate)
    so a slow upstream never blocks a page load.
    """
    global _catalog_refresh_task
    now = time.monotonic()
    if _catalog_cache is not None:
        expires_at, entries = _catalog_cache
        if now < expires_at:
            return entries
        if _catalog_refresh_task is None or _catalog_refresh_task.done():
            _catalog_refresh_task = asyncio.create_task(_refresh_catalog())
        return entries

    if _catalog_refresh_task is None or _catalog_refresh_task.done():
        _catalog_refresh_task = asyncio.create_task(_refresh_catalog())
    return await asyncio.shield(_catalog_refresh_task)


async def _assemble_feature_catalog() -> list[dict]:
    await seed_feature_catalog()

    curated = await query_items(FEATURE_CATALOG_APP)
    curated_by_id = {item.get("id"): item for item in curated}

    rollup_result, wiki_result = await asyncio.gather(
        rollup_story_features(), _wiki_articles(), return_exceptions=True
    )

    by_name: dict[str, dict] = {}
    if isinstance(rollup_result, BaseException):
        logger.warning(
            "failed to enrich feature catalog with story rollup",
            exc_info=rollup_result,
        )
    else:
        by_name = {item["feature"]: item for item in rollup_result.get("features", [])}

    wiki_by_id: dict = {}
    wiki_by_title: dict[str, dict] = {}
    if isinstance(wiki_result, BaseException):
        logger.warning(
            "failed to enrich feature catalog with wiki articles",
            exc_info=wiki_result,
        )
    else:
        wiki_by_id = {article.get("id"): article for article in wiki_result}
        wiki_by_title = {
            str(article.get("title", "")).casefold(): article for article in wiki_result
        }

    entries = []
    for slug, feature in FEATURE_KEYS.items():
        canonical_name = str(feature["name"])
        item = curated_by_id.get(slug, {})
        docs_slug = str(item.get("docs_slug") or FEATURE_DOC_SLUGS.get(slug, ""))
        article = wiki_by_id.get(docs_slug) or wiki_by_title.get(
            canonical_name.casefold()
        )
        rollup = by_name.get(canonical_name, {})

        entries.append(
            {
                "key": slug,
                "name": str(item.get("name") or canonical_name),
                "description": str(
                    item.get("description") or FEATURE_DESCRIPTIONS.get(slug, "")
                ),
                "status": str(item.get("status") or "live"),
                "owning_agent": str(
                    item.get("owning_agent") or FEATURE_OWNING_AGENTS.get(slug, "")
                ),
                "canonical_feature_key": str(
                    item.get("canonical_feature_key") or canonical_name
                ),
                "aliases": item.get("aliases") or [],
                "docs_slug": article.get("id") if article else docs_slug or None,
                "docs_title": (str(article.get("title") or "") if article else None),
                "routes": item.get("routes") or FEATURE_ROUTES.get(slug, []),
                "api_endpoints": (
                    item.get("api_endpoints") or FEATURE_API_ENDPOINTS.get(slug, [])
                ),
                "done": int(rollup.get("done", 0)),
                "total": int(rollup.get("total", 0)),
                "last_updated": str(item.get("last_updated") or "") or None,
                "source": str(item.get("source") or "auto"),
            }
        )

    emitted_keys = set(FEATURE_KEYS)
    extras = []
    extra_keys: set[str] = set()
    for item in curated:
        key = item.get("id")
        if not key or key in emitted_keys:
            continue
        extra_keys.add(key)

        docs_slug = item.get("docs_slug") or None
        article = wiki_by_id.get(docs_slug) if docs_slug else None
        extras.append(
            {
                "key": key,
                "name": item.get("name") or key,
                "description": item.get("description") or "",
                "status": item.get("status") or "live",
                "owning_agent": item.get("owning_agent") or "",
                "canonical_feature_key": item.get("canonical_feature_key") or None,
                "aliases": item.get("aliases") or [],
                "docs_slug": docs_slug,
                "docs_title": (str(article.get("title") or "") if article else None),
                "routes": item.get("routes") or [],
                "api_endpoints": item.get("api_endpoints") or [],
                "done": 0,
                "total": 0,
                "last_updated": item.get("last_updated") or None,
                "source": item.get("source") or "manual",
            }
        )

    for key, static_entry in STATIC_FEATURE_ENTRIES.items():
        if key in emitted_keys or key in extra_keys:
            continue
        extras.append(
            {
                "key": key,
                "name": str(static_entry["name"]),
                "description": str(static_entry["description"]),
                "status": str(static_entry["status"]),
                "owning_agent": str(static_entry["owning_agent"]),
                "canonical_feature_key": static_entry["canonical_feature_key"],
                "aliases": list(static_entry["aliases"]),
                "docs_slug": static_entry["docs_slug"],
                "docs_title": None,
                "routes": list(static_entry["routes"]),
                "api_endpoints": list(static_entry["api_endpoints"]),
                "done": 0,
                "total": 0,
                "last_updated": None,
                "source": str(static_entry["source"]),
            }
        )

    entries.extend(sorted(extras, key=lambda entry: entry["key"]))
    return entries
