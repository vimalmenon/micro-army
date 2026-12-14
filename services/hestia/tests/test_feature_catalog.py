"""Tests for the feature catalog."""

import asyncio
from unittest.mock import AsyncMock, patch

from feature_catalog import build_feature_catalog, seed_feature_catalog
from feature_classifier import CANONICAL_FEATURES, FEATURE_KEYS, SLUG_BY_FEATURE


def test_canonical_features_unchanged():
    assert CANONICAL_FEATURES == [
        "Product Owner",
        "Oracle",
        "Blog Writer",
        "YouTube Script",
        "Code Analyst",
        "Wiki",
        "Q&A",
        "UX Designer",
        "Marketing",
        "Observability",
    ]
    assert SLUG_BY_FEATURE["Product Owner"] == "product-owner"
    assert len(FEATURE_KEYS) == len(CANONICAL_FEATURES)


def test_seed_idempotent():
    put_item = AsyncMock()

    with (
        patch("feature_catalog.query_items", new=AsyncMock(return_value=[])),
        patch("feature_catalog.put_item", new=put_item),
    ):
        assert asyncio.run(seed_feature_catalog()) == 10
        assert put_item.await_count == 10

    with (
        patch(
            "feature_catalog.query_items",
            new=AsyncMock(return_value=[{"id": "product-owner"}]),
        ),
        patch("feature_catalog.put_item", new=put_item),
    ):
        assert asyncio.run(seed_feature_catalog()) == 9
        assert put_item.await_count == 19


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

    assert len(entries) == 10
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
                    "features": [
                        {"feature": "Product Owner", "done": 3, "total": 5}
                    ]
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
