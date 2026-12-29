"""Tests for agent hierarchy queries and inheritance (COM-33)."""

import asyncio
from unittest.mock import AsyncMock

import pytest

import agent_hierarchy as hierarchy
from agent_registry import AgentRegistryRecord


def _record(agent_id, name, role, parent_id=None, responsibilities=None):
    return AgentRegistryRecord(
        agent_id=agent_id,
        name=name,
        role=role,
        parent_id=parent_id,
        responsibilities=responsibilities or [],
    )


class TestHierarchyTree:
    def test_builds_tree_from_records(self, monkeypatch):
        records = [
            _record("oracle", "Oracle", "Root", parent_id=None),
            _record("product-owner", "PO", "Product Owner", parent_id="oracle"),
            _record("code-analyst", "Apollo", "Code Analyst", parent_id="product-owner"),
            _record("seo", "SEO", "SEO Agent", parent_id="product-owner"),
            _record("quality-assurance", "Quality Assurance", "Knowledge", parent_id="oracle"),
        ]
        monkeypatch.setattr(hierarchy, "list_agent_records", AsyncMock(return_value=records))
        tree = asyncio.run(hierarchy.get_hierarchy_tree())
        assert len(tree) == 1  # one root
        assert tree[0]["agent_id"] == "oracle"
        assert tree[0]["name"] == "Oracle"
        assert len(tree[0]["children"]) == 2  # product-owner and sophia
        po = next(c for c in tree[0]["children"] if c["agent_id"] == "product-owner")
        assert len(po["children"]) == 2  # code-analyst and seo
        assert po["children"][0]["agent_id"] == "code-analyst"
        assert po["children"][1]["agent_id"] == "seo"

    def test_multiple_roots(self, monkeypatch):
        records = [
            _record("oracle", "Oracle", "Root", parent_id=None),
            _record("quality-assurance", "Quality Assurance", "Knowledge", parent_id=None),
        ]
        monkeypatch.setattr(hierarchy, "list_agent_records", AsyncMock(return_value=records))
        tree = asyncio.run(hierarchy.get_hierarchy_tree())
        assert len(tree) == 2
        assert tree[0]["agent_id"] == "oracle"
        assert tree[1]["agent_id"] == "quality-assurance"

    def test_empty_registry(self, monkeypatch):
        monkeypatch.setattr(hierarchy, "list_agent_records", AsyncMock(return_value=[]))
        tree = asyncio.run(hierarchy.get_hierarchy_tree())
        assert tree == []


class TestAgentChildren:
    def test_returns_direct_children(self, monkeypatch):
        records = [
            _record("oracle", "Oracle", "Root"),
            _record("product-owner", "PO", "Product Owner", parent_id="oracle"),
            _record("code-analyst", "Apollo", "Code Analyst", parent_id="product-owner"),
            _record("seo", "SEO", "SEO Agent", parent_id="product-owner"),
        ]
        monkeypatch.setattr(hierarchy, "list_agent_records", AsyncMock(return_value=records))
        children = asyncio.run(hierarchy.get_agent_children("product-owner"))
        assert len(children) == 2
        assert children[0]["agent_id"] == "code-analyst"
        assert children[1]["agent_id"] == "seo"

    def test_returns_empty_for_leaf(self, monkeypatch):
        records = [
            _record("oracle", "Oracle", "Root"),
            _record("seo", "SEO", "SEO Agent", parent_id="oracle"),
        ]
        monkeypatch.setattr(hierarchy, "list_agent_records", AsyncMock(return_value=records))
        children = asyncio.run(hierarchy.get_agent_children("seo"))
        assert children == []

    def test_returns_empty_for_unknown_agent(self, monkeypatch):
        monkeypatch.setattr(hierarchy, "list_agent_records", AsyncMock(return_value=[]))
        children = asyncio.run(hierarchy.get_agent_children("unknown"))
        assert children == []


class TestAgentAncestors:
    def test_returns_ancestor_chain(self, monkeypatch):
        records = [
            _record("oracle", "Oracle", "Root"),
            _record("product-owner", "PO", "Product Owner", parent_id="oracle"),
            _record("code-analyst", "Apollo", "Code Analyst", parent_id="product-owner"),
        ]
        monkeypatch.setattr(hierarchy, "list_agent_records", AsyncMock(return_value=records))
        ancestors = asyncio.run(hierarchy.get_agent_ancestors("code-analyst"))
        assert len(ancestors) == 2
        assert ancestors[0]["agent_id"] == "product-owner"
        assert ancestors[1]["agent_id"] == "oracle"

    def test_returns_empty_for_root(self, monkeypatch):
        records = [_record("oracle", "Oracle", "Root")]
        monkeypatch.setattr(hierarchy, "list_agent_records", AsyncMock(return_value=records))
        ancestors = asyncio.run(hierarchy.get_agent_ancestors("oracle"))
        assert ancestors == []

    def test_handles_cycle_gracefully(self, monkeypatch):
        # Create a cycle: A -> B -> A (shouldn't happen but we handle it)
        records = [
            _record("a", "A", "Role A", parent_id="b"),
            _record("b", "B", "Role B", parent_id="a"),
        ]
        monkeypatch.setattr(hierarchy, "list_agent_records", AsyncMock(return_value=records))
        ancestors = asyncio.run(hierarchy.get_agent_ancestors("a"))
        # Should stop at the cycle
        assert len(ancestors) == 1
        assert ancestors[0]["agent_id"] == "b"


class TestAgentDescendants:
    def test_returns_all_descendants(self, monkeypatch):
        records = [
            _record("oracle", "Oracle", "Root"),
            _record("product-owner", "PO", "Product Owner", parent_id="oracle"),
            _record("code-analyst", "Apollo", "Code Analyst", parent_id="product-owner"),
            _record("seo", "SEO", "SEO Agent", parent_id="product-owner"),
        ]
        monkeypatch.setattr(hierarchy, "list_agent_records", AsyncMock(return_value=records))
        descendants = asyncio.run(hierarchy.get_agent_descendants("oracle"))
        assert len(descendants) == 3
        ids = [d["agent_id"] for d in descendants]
        assert "product-owner" in ids
        assert "code-analyst" in ids
        assert "seo" in ids

    def test_returns_empty_for_leaf(self, monkeypatch):
        records = [
            _record("oracle", "Oracle", "Root"),
            _record("seo", "SEO", "SEO Agent", parent_id="oracle"),
        ]
        monkeypatch.setattr(hierarchy, "list_agent_records", AsyncMock(return_value=records))
        descendants = asyncio.run(hierarchy.get_agent_descendants("seo"))
        assert descendants == []

    def test_handles_cycle_gracefully(self, monkeypatch):
        records = [
            _record("a", "A", "Role A", parent_id="b"),
            _record("b", "B", "Role B", parent_id="a"),
        ]
        monkeypatch.setattr(hierarchy, "list_agent_records", AsyncMock(return_value=records))
        descendants = asyncio.run(hierarchy.get_agent_descendants("a"))
        # Should stop at the cycle
        assert len(descendants) == 1
        assert descendants[0]["agent_id"] == "b"


class TestInheritedRequirements:
    def test_returns_own_and_inherited_requirements(self, monkeypatch):
        records = [
            _record("oracle", "Oracle", "Root", responsibilities=["Make decisions"]),
            _record(
                "product-owner",
                "PO",
                "Product Owner",
                parent_id="oracle",
                responsibilities=["Own backlog"],
            ),
            _record(
                "code-analyst",
                "Apollo",
                "Code Analyst",
                parent_id="product-owner",
                responsibilities=["Review code"],
            ),
        ]
        monkeypatch.setattr(hierarchy, "list_agent_records", AsyncMock(return_value=records))
        requirements = asyncio.run(
            hierarchy.get_inherited_requirements("code-analyst", include_own=True)
        )
        assert len(requirements) == 3
        assert requirements[0]["agent_id"] == "code-analyst"
        assert requirements[0]["responsibility"] == "Review code"
        assert requirements[0]["source"] == "own"
        assert requirements[1]["agent_id"] == "product-owner"
        assert requirements[1]["responsibility"] == "Own backlog"
        assert requirements[1]["source"] == "inherited"
        assert requirements[1]["depth"] == 1
        assert requirements[2]["agent_id"] == "oracle"
        assert requirements[2]["responsibility"] == "Make decisions"
        assert requirements[2]["depth"] == 2

    def test_returns_only_inherited_when_include_own_false(self, monkeypatch):
        records = [
            _record("oracle", "Oracle", "Root", responsibilities=["Make decisions"]),
            _record(
                "product-owner",
                "PO",
                "Product Owner",
                parent_id="oracle",
                responsibilities=["Own backlog"],
            ),
        ]
        monkeypatch.setattr(hierarchy, "list_agent_records", AsyncMock(return_value=records))
        requirements = asyncio.run(
            hierarchy.get_inherited_requirements("product-owner", include_own=False)
        )
        assert len(requirements) == 1
        assert requirements[0]["agent_id"] == "oracle"
        assert requirements[0]["responsibility"] == "Make decisions"

    def test_returns_empty_for_unknown_agent(self, monkeypatch):
        monkeypatch.setattr(hierarchy, "list_agent_records", AsyncMock(return_value=[]))
        requirements = asyncio.run(hierarchy.get_inherited_requirements("unknown"))
        assert requirements == []


class TestHierarchySummary:
    def test_computes_summary(self, monkeypatch):
        records = [
            _record("oracle", "Oracle", "Root"),
            _record("product-owner", "PO", "Product Owner", parent_id="oracle"),
            _record("code-analyst", "Apollo", "Code Analyst", parent_id="product-owner"),
            _record("seo", "SEO", "SEO Agent", parent_id="product-owner"),
            _record("quality-assurance", "Quality Assurance", "Knowledge", parent_id="oracle"),
        ]
        monkeypatch.setattr(hierarchy, "list_agent_records", AsyncMock(return_value=records))
        summary = asyncio.run(hierarchy.get_hierarchy_summary())
        assert summary["total_agents"] == 5
        assert summary["root_count"] == 1
        assert summary["roots"] == ["oracle"]
        assert summary["max_depth"] == 2
        assert summary["level_counts"] == {0: 1, 1: 2, 2: 2}
        assert summary["agents_with_children"] == 2  # oracle and product-owner
        assert summary["leaf_agents"] == 3  # code-analyst, seo, sophia

    def test_multiple_roots(self, monkeypatch):
        records = [
            _record("oracle", "Oracle", "Root"),
            _record("quality-assurance", "Quality Assurance", "Knowledge"),
        ]
        monkeypatch.setattr(hierarchy, "list_agent_records", AsyncMock(return_value=records))
        summary = asyncio.run(hierarchy.get_hierarchy_summary())
        assert summary["root_count"] == 2
        assert summary["roots"] == ["oracle", "quality-assurance"]
        assert summary["max_depth"] == 0

    def test_empty_registry(self, monkeypatch):
        monkeypatch.setattr(hierarchy, "list_agent_records", AsyncMock(return_value=[]))
        summary = asyncio.run(hierarchy.get_hierarchy_summary())
        assert summary["total_agents"] == 0
        assert summary["root_count"] == 0
        assert summary["max_depth"] == 0


class TestHierarchyRoutes:
    @pytest.mark.parametrize(
        "path",
        [
            "/api/v1/agent-registry/hierarchy",
            "/api/v1/agent-registry/hierarchy/oracle/children",
            "/api/v1/agent-registry/hierarchy/oracle/ancestors",
            "/api/v1/agent-registry/hierarchy/oracle/descendants",
            "/api/v1/agent-registry/hierarchy/oracle/requirements",
        ],
    )
    def test_routes_require_admin(self, client, non_admin_headers, path):
        assert client.get(path, headers=non_admin_headers).status_code == 403

    def test_hierarchy_endpoint(self, client, admin_headers, monkeypatch):
        tree = [{"agent_id": "oracle", "children": []}]
        summary = {"total_agents": 1, "root_count": 1}
        monkeypatch.setattr(
            "src.main.get_hierarchy_tree", AsyncMock(return_value=tree)
        )
        monkeypatch.setattr(
            "src.main.get_hierarchy_summary", AsyncMock(return_value=summary)
        )
        resp = client.get("/api/v1/agent-registry/hierarchy", headers=admin_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert data["tree"] == tree
        assert data["summary"] == summary

    def test_children_endpoint(self, client, admin_headers, monkeypatch):
        children = [{"agent_id": "product-owner"}]
        monkeypatch.setattr(
            "src.main.get_agent_children", AsyncMock(return_value=children)
        )
        resp = client.get(
            "/api/v1/agent-registry/hierarchy/oracle/children", headers=admin_headers
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["agent_id"] == "oracle"
        assert data["children"] == children
        assert data["count"] == 1

    def test_ancestors_endpoint(self, client, admin_headers, monkeypatch):
        ancestors = [{"agent_id": "oracle"}]
        monkeypatch.setattr(
            "src.main.get_agent_ancestors", AsyncMock(return_value=ancestors)
        )
        resp = client.get(
            "/api/v1/agent-registry/hierarchy/product-owner/ancestors",
            headers=admin_headers,
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["agent_id"] == "product-owner"
        assert data["ancestors"] == ancestors

    def test_descendants_endpoint(self, client, admin_headers, monkeypatch):
        descendants = [{"agent_id": "code-analyst"}, {"agent_id": "seo"}]
        monkeypatch.setattr(
            "src.main.get_agent_descendants", AsyncMock(return_value=descendants)
        )
        resp = client.get(
            "/api/v1/agent-registry/hierarchy/oracle/descendants",
            headers=admin_headers,
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["descendants"] == descendants
        assert data["count"] == 2

    def test_requirements_endpoint(self, client, admin_headers, monkeypatch):
        requirements = [
            {"agent_id": "code-analyst", "responsibility": "Review code", "source": "own"}
        ]
        monkeypatch.setattr(
            "src.main.get_inherited_requirements", AsyncMock(return_value=requirements)
        )
        resp = client.get(
            "/api/v1/agent-registry/hierarchy/code-analyst/requirements",
            headers=admin_headers,
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["requirements"] == requirements
        assert data["count"] == 1
