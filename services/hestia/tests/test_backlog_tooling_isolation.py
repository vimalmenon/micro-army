"""Regression checks for the backlog tooling review."""

import ast
import asyncio
from pathlib import Path
from unittest.mock import patch

import config
import issue_client
import linear_client
import mnemosyne_client
import po
import product_management_map

REVIEWED_MODULES = (linear_client, po, product_management_map)


def _source(module):
    return Path(module.__file__).read_text(encoding="utf-8")


def _import_roots(module):
    roots = set()
    for node in ast.walk(ast.parse(_source(module))):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                roots.add(node.module.split(".")[0])
            else:
                roots.update(alias.name for alias in node.names)
    return roots


def test_reviewed_tooling_has_no_business_operations_references():
    for module in REVIEWED_MODULES:
        source = _source(module)
        for reference in ("COM-135", "COM-138", "/leads", "/portfolio"):
            assert reference not in source, module.__name__
        if module is not product_management_map:
            assert "Business Operations" not in source, module.__name__


def test_po_does_not_import_linear_client_directly():
    imports = _import_roots(po)
    assert "linear_client" not in imports
    assert "issue_client" in imports

    business_operations = {"leads", "portfolio", "analytics", "pythia"}
    for module in REVIEWED_MODULES:
        assert _import_roots(module).isdisjoint(business_operations), module.__name__


def test_linear_client_is_isolated_to_http_and_config():
    assert _import_roots(linear_client) <= {
        "asyncio",
        "logging",
        "re",
        "httpx",
        "athena_client",
        "config",
    }


def test_issue_store_selector_prefers_mnemosyne_production():
    for store, expected in (
        ("mnemosyne", mnemosyne_client),
        ("linear", linear_client),
        ("other", linear_client),
    ):
        with patch.object(config.settings, "issue_store", store):
            assert issue_client._selected() is expected

    assert po._store_get_backlog is issue_client.get_backlog
    assert po.update_state is issue_client.update_state
    assert po.create_issue is issue_client.create_issue


def test_rendered_map_documents_business_operations_independence():
    markdown = product_management_map.render_product_management_map()
    for phrase in (
        "Business Operations independence",
        "ISSUE_STORE",
        "mnemosyne_client.py",
        "issue_client.py",
        "legacy read-only/fallback `linear_client.py`",
    ):
        assert phrase in markdown
    assert "COM-135" not in markdown
    assert "COM-138" not in markdown


def test_linear_client_get_backlog_remains_fail_soft_without_key():
    with patch.object(linear_client.settings, "linear_api_key", ""):
        assert asyncio.run(linear_client.get_backlog()) == []
