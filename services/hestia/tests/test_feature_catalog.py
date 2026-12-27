"""Tests for the feature catalog."""

import asyncio
import time
from unittest.mock import AsyncMock, patch

import pytest

import feature_catalog as fc
from feature_catalog import (
    KOKORO_FEATURE_ENTRY,
    build_feature_catalog,
    invalidate_feature_catalog_cache,
    seed_feature_catalog,
)
from feature_classifier import CANONICAL_FEATURES, FEATURE_KEYS, SLUG_BY_FEATURE


@pytest.fixture(autouse=True)
def _clear_catalog_caches():
    """Every test starts and ends with an empty catalog/wiki cache."""
    invalidate_feature_catalog_cache()
    yield
    invalidate_feature_catalog_cache()


def test_canonical_features_unchanged():
    assert CANONICAL_FEATURES == [
        "Product Owner",
        "Oracle",
        "Blog Writer",
        "YouTube Script",
        "Code Analyst",
        "Wiki",
        "Quality Assurance",
        "UX Designer",
        "Marketing",
        "Observability",
        "SEO",
        "Content Strategy",
        "Governance",
        "Security",
    ]
    assert SLUG_BY_FEATURE["Product Owner"] == "product-owner"
    assert SLUG_BY_FEATURE["SEO"] == "seo"
    assert SLUG_BY_FEATURE["Content Strategy"] == "content-strategy"
    assert SLUG_BY_FEATURE["Governance"] == "governance"
    assert SLUG_BY_FEATURE["Security"] == "security"
    assert len(FEATURE_KEYS) == len(CANONICAL_FEATURES) == 14


def test_feature_catalog_exposes_seo_and_content_strategy_metadata():
    with (
        patch("feature_catalog.query_items", new=AsyncMock(return_value=[])),
        patch("feature_catalog.put_item", new=AsyncMock()),
        patch(
            "feature_catalog.rollup_story_features",
            new=AsyncMock(return_value={"features": []}),
        ),
        patch("feature_catalog.list_articles", new=AsyncMock(return_value=[])),
    ):
        catalog = asyncio.run(build_feature_catalog())
    entries = {entry["key"]: entry for entry in catalog}

    for slug, name, owning_agent, agent_query, description in [
        (
            "seo",
            "SEO",
            "SEO Agent",
            "seo",
            "SEO agent — reviews the sites and proposes search-visibility improvements.",
        ),
        (
            "content-strategy",
            "Content Strategy",
            "Content Strategist Agent",
            "content-strategist",
            "Content Strategist — reviews the sites and proposes content improvements.",
        ),
    ]:
        routes = [f"/{slug}"]
        endpoints = [
            f"GET /api/v1/site-suggestions?site=&agent={agent_query}&status=",
            "POST /api/v1/site-suggestions/run",
            "POST /api/v1/site-suggestions/{id}/create-story",
            "POST /api/v1/site-suggestions/{id}/dismiss",
        ]
        assert fc.FEATURE_ROUTES[slug] == routes
        assert fc.FEATURE_API_ENDPOINTS[slug] == endpoints
        assert fc.FEATURE_DESCRIPTIONS[slug] == description
        assert fc.FEATURE_OWNING_AGENTS[slug] == owning_agent
        assert fc.FEATURE_DOC_SLUGS[slug] == slug
        expected = {
            "key": slug,
            "name": name,
            "description": description,
            "owning_agent": owning_agent,
            "routes": routes,
            "api_endpoints": endpoints,
            "docs_slug": slug,
            "source": "auto",
            "status": "live",
            "canonical_feature_key": name,
            "done": 0,
            "total": 0,
        }
        assert {field: entries[slug][field] for field in expected} == expected


def test_seed_idempotent():
    put_item = AsyncMock()

    with (
        patch("feature_catalog.query_items", new=AsyncMock(return_value=[])),
        patch("feature_catalog.put_item", new=put_item),
    ):
        assert asyncio.run(seed_feature_catalog()) == 14
        assert put_item.await_count == 14

    with (
        patch(
            "feature_catalog.query_items",
            new=AsyncMock(return_value=[{"id": "product-owner"}]),
        ),
        patch("feature_catalog.put_item", new=put_item),
    ):
        assert asyncio.run(seed_feature_catalog()) == 13
        assert put_item.await_count == 27


def test_build_degrades_to_curated_when_rollup_and_wiki_fail():
    with (
        patch("feature_catalog.query_items", new=AsyncMock(return_value=[])),
        patch("feature_catalog.put_item", new=AsyncMock()),
        patch(
            "feature_catalog.rollup_story_features",
            new=AsyncMock(side_effect=RuntimeError),
        ),
        patch(
            "feature_catalog.list_articles",
            new=AsyncMock(side_effect=RuntimeError),
        ),
    ):
        entries = asyncio.run(build_feature_catalog())

    assert len(entries) == 15
    assert entries[0]["key"] == "product-owner"
    assert entries[0]["name"] == "Product Owner"
    assert entries[0]["done"] == 0


def test_build_joins_rollup():
    with (
        patch("feature_catalog.query_items", new=AsyncMock(return_value=[])),
        patch("feature_catalog.put_item", new=AsyncMock()),
        patch(
            "feature_catalog.rollup_story_features",
            new=AsyncMock(
                return_value={
                    "features": [{"feature": "Product Owner", "done": 3, "total": 5}]
                }
            ),
        ),
        patch("feature_catalog.list_articles", new=AsyncMock(return_value=[])),
    ):
        entries = asyncio.run(build_feature_catalog())

    assert entries[0]["done"] == 3
    assert entries[0]["total"] == 5


def test_build_matches_wiki():
    with (
        patch("feature_catalog.query_items", new=AsyncMock(return_value=[])),
        patch("feature_catalog.put_item", new=AsyncMock()),
        patch(
            "feature_catalog.rollup_story_features",
            new=AsyncMock(return_value={"features": []}),
        ),
        patch(
            "feature_catalog.list_articles",
            new=AsyncMock(
                return_value=[
                    {
                        "id": "product-owner",
                        "title": "Product Owner",
                        "content": "",
                        "tags": [],
                    }
                ]
            ),
        ),
    ):
        entries = asyncio.run(build_feature_catalog())

    assert entries[0]["docs_slug"] == "product-owner"
    assert entries[0]["docs_title"] == "Product Owner"


def test_build_includes_curated_process_entries():
    """Curated records outside FEATURE_KEYS surface as manual/process entries."""
    curated = [
        {"id": "product-owner", "name": "Product Owner"},
        {
            "id": "delivery-standards",
            "name": "Delivery Standards",
            "description": "How we build and verify stories.",
            "status": "live",
            "owning_agent": "Elara",
            "docs_slug": "story-definition-of-ready",
            "routes": [],
            "api_endpoints": [],
            "source": "manual",
        },
    ]
    with (
        patch("feature_catalog.query_items", new=AsyncMock(return_value=curated)),
        patch("feature_catalog.put_item", new=AsyncMock()),
        patch(
            "feature_catalog.rollup_story_features",
            new=AsyncMock(return_value={"features": []}),
        ),
        patch(
            "feature_catalog.list_articles",
            new=AsyncMock(
                return_value=[
                    {
                        "id": "story-definition-of-ready",
                        "title": "DoR + Delivery Standards",
                    }
                ]
            ),
        ),
    ):
        entries = asyncio.run(build_feature_catalog())

    keys = [e["key"] for e in entries]
    # 14 canonical + 2 extras (curated + static Kokoro)
    assert len(entries) == 16
    assert "delivery-standards" in keys
    extra = next(e for e in entries if e["key"] == "delivery-standards")
    assert extra["source"] == "manual"
    assert extra["done"] == 0 and extra["total"] == 0
    assert extra["canonical_feature_key"] is None
    assert extra["docs_slug"] == "story-definition-of-ready"
    assert extra["docs_title"] == "DoR + Delivery Standards"
    # extras appended after canonical, sorted
    assert keys.index("delivery-standards") >= 14
    # canonical still present and unchanged
    assert "product-owner" in keys


def test_build_includes_static_kokoro_feature_entry():
    with (
        patch("feature_catalog.query_items", new=AsyncMock(return_value=[])),
        patch("feature_catalog.put_item", new=AsyncMock()),
        patch(
            "feature_catalog.rollup_story_features",
            new=AsyncMock(return_value={"features": []}),
        ),
        patch("feature_catalog.list_articles", new=AsyncMock(return_value=[])),
    ):
        entries = asyncio.run(build_feature_catalog())

    canonical_entry = entries[0]
    kokoro = next(entry for entry in entries if entry["key"] == "kokoro")
    assert kokoro["key"] == KOKORO_FEATURE_ENTRY["id"]
    assert kokoro["name"] == "Kokoro"
    assert kokoro["description"]
    assert kokoro["status"] == "live"
    assert kokoro["api_endpoints"] == ["POST /v1/audio/speech"]
    assert set(kokoro) == set(canonical_entry)
    assert [entry["key"] for entry in entries[:14]] == list(FEATURE_KEYS)
    assert entries[-1]["key"] == "kokoro"


def test_feature_catalog_kokoro_entry_present_with_expected_id_and_name():
    assert KOKORO_FEATURE_ENTRY["id"] == "kokoro"
    assert KOKORO_FEATURE_ENTRY["name"] == "Kokoro"
    with (
        patch("feature_catalog.query_items", new=AsyncMock(return_value=[])),
        patch("feature_catalog.put_item", new=AsyncMock()),
        patch(
            "feature_catalog.rollup_story_features",
            new=AsyncMock(return_value={"features": []}),
        ),
        patch("feature_catalog.list_articles", new=AsyncMock(return_value=[])),
    ):
        entries = asyncio.run(build_feature_catalog())

    kokoro_entries = [entry for entry in entries if entry.get("key") == "kokoro"]
    assert len(kokoro_entries) == 1
    kokoro = kokoro_entries[0]
    assert kokoro["key"] == KOKORO_FEATURE_ENTRY["id"] == "kokoro"
    assert kokoro["name"] == KOKORO_FEATURE_ENTRY["name"] == "Kokoro"
    assert kokoro["api_endpoints"] == ["POST /v1/audio/speech"]
    assert kokoro["status"] == "live"
    assert kokoro["source"] == "manual"


def test_build_feature_catalog_serves_cached_catalog_within_ttl():
    seeded = [
        {
            "id": "product-owner",
            "name": "Product Owner",
            "description": "PO",
            "status": "live",
            "owning_agent": "product-owner",
            "canonical_feature_key": "Product Owner",
            "aliases": [],
            "docs_slug": None,
            "routes": [],
            "api_endpoints": [],
            "last_updated": None,
            "source": "curated",
        }
    ]
    query = AsyncMock(return_value=seeded)
    rollup = AsyncMock(
        return_value={"features": [{"feature": "Product Owner", "done": 1, "total": 2}]}
    )
    articles = AsyncMock(return_value=[])

    with (
        patch("feature_catalog.query_items", new=query),
        patch("feature_catalog.seed_feature_catalog", new=AsyncMock()),
        patch("feature_catalog.rollup_story_features", new=rollup),
        patch("feature_catalog.list_articles", new=articles),
    ):
        first = asyncio.run(build_feature_catalog())
        second = asyncio.run(build_feature_catalog())

    assert query.await_count == 1
    assert rollup.await_count == 1
    assert articles.await_count == 1
    assert second is first


def test_invalidate_forces_rebuild_and_new_rollup():
    query = AsyncMock(return_value=[])
    rollups = [
        AsyncMock(return_value={"features": []}),
        AsyncMock(return_value={"features": []}),
    ]
    articles = AsyncMock(return_value=[])
    calls = {"n": 0}

    async def rollup():
        rollup_mock = rollups[min(calls["n"], 1)]
        calls["n"] += 1
        return await rollup_mock()

    with (
        patch("feature_catalog.query_items", new=query),
        patch("feature_catalog.seed_feature_catalog", new=AsyncMock()),
        patch("feature_catalog.rollup_story_features", new=rollup),
        patch("feature_catalog.list_articles", new=articles),
    ):
        asyncio.run(build_feature_catalog())
        invalidate_feature_catalog_cache()
        asyncio.run(build_feature_catalog())

    assert query.await_count == 2
    assert articles.await_count == 2


def test_stale_catalog_is_served_while_it_refreshes_in_the_background():
    stale = [{"key": "product-owner"}]
    fresh = [{"key": "product-owner", "done": 3}]
    fc._catalog_cache = (time.monotonic() - 1.0, stale)

    async def run():
        assemble = AsyncMock(return_value=fresh)
        with patch("feature_catalog._assemble_feature_catalog", new=assemble):
            served = await fc.build_feature_catalog()
            await asyncio.sleep(0)
            refreshed = await fc.build_feature_catalog()
        return served, refreshed, assemble

    served, refreshed, assemble = asyncio.run(run())
    assert served is stale
    assert refreshed is fresh
    assert assemble.await_count == 1


def test_failed_background_refresh_keeps_the_cached_catalog():
    stale = [{"key": "product-owner"}]
    fc._catalog_cache = (time.monotonic() - 1.0, stale)

    async def run():
        failing = AsyncMock(side_effect=RuntimeError("upstream down"))
        with patch("feature_catalog._assemble_feature_catalog", new=failing):
            served = await fc.build_feature_catalog()
            await asyncio.sleep(0)
            again = await fc.build_feature_catalog()
        return served, again, failing

    served, again, failing = asyncio.run(run())
    assert served is stale
    assert again is stale
    assert failing.await_count == 1
