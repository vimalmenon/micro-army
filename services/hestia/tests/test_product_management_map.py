"""Tests for the Product Management feature map."""

import asyncio
import re
from unittest.mock import AsyncMock, patch

import feature_catalog
import product_management_map


def test_frontend_routes_match_feature_catalog():
    assert set(product_management_map.PRODUCT_OWNER_FRONTEND_ROUTES) == set(
        feature_catalog.FEATURE_ROUTES["product-owner"]
    )


def test_frontend_routes_match_consolidated_po_shell():
    assert product_management_map.PRODUCT_OWNER_FRONTEND_ROUTES == [
        "/product-owner/overview",
        "/product-owner/epics",
        "/stories/backlog",
        "/stories/create",
    ]
    assert (
        "/product-owner/epics" in product_management_map.PRODUCT_OWNER_FRONTEND_ROUTES
    )
    for retired in (
        "/product-owner/roadmap",
        "/product-owner/traceability",
        "/product-owner/readiness",
        "/product-owner/coverage",
        "/product-owner/focus",
    ):
        assert retired not in product_management_map.PRODUCT_OWNER_FRONTEND_ROUTES
        assert retired not in feature_catalog.FEATURE_ROUTES["product-owner"]

    md = product_management_map.render_product_management_map()
    assert "/product-owner/epics" in md
    assert "/stories/backlog" in md


def test_api_endpoints_are_well_formed():
    endpoints = product_management_map.PRODUCT_OWNER_API_ENDPOINTS
    assert all(re.match(r"^[A-Z]+ /po/", endpoint) for endpoint in endpoints)
    assert len(endpoints) == len(set(endpoints))


def test_render_contains_routes_and_headers():
    md = product_management_map.render_product_management_map()

    for route in product_management_map.PRODUCT_OWNER_FRONTEND_ROUTES:
        assert route in md
    for endpoint in product_management_map.PRODUCT_OWNER_API_ENDPOINTS:
        assert endpoint in md

    assert "## Capabilities → Owning service" in md
    assert "## Frontend routes" in md
    assert "## API endpoints" in md
    for module_name in (
        "linear_client.py",
        "issue_client.py",
        "mnemosyne_client.py",
        "po.py",
        "clio_client.py",
        "feature_classifier.py",
        "feature_catalog.py",
        "sophia_routes.py",
        "backlog_cleanup.py",
        "rag.py",
        "oracle.py",
        "qa_store.py",
    ):
        assert module_name in md


def test_render_notes_no_linear_writeback():
    md = product_management_map.render_product_management_map()
    assert "Linear" in md
    assert "write" in md.lower()
    assert "read-only" in md
    assert "ISSUE_STORE" in md
    assert "Business Operations independence" in md
    assert "independent of Business Operations" in md
    assert "COM-135" not in md
    assert "COM-138" not in md


def test_sync_publishes_wiki_article():
    put_wiki_article = AsyncMock(return_value={"ok": True})

    with patch("product_management_map.put_wiki_article", new=put_wiki_article):
        result = asyncio.run(product_management_map.sync_product_management_map())

    assert result == {"ok": True}
    assert put_wiki_article.await_count == 1
    args = put_wiki_article.await_args.args
    assert args[0] == "product-management-feature-map"
    assert args[1] == "Product Management Feature Map"
    assert args[2] == product_management_map.render_product_management_map()
