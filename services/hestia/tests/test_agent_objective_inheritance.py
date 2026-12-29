"""Tests for configurable objective inheritance (COM-34)."""

import asyncio
from unittest.mock import AsyncMock

import pytest

import agent_objective_inheritance as inheritance
from agent_objectives import SOURCE_OVERRIDE, SOURCE_PROFILE_INTENT, AgentNotFoundError, UnknownProfileError
from agent_registry import AgentRegistryRecord


def _record(agent_id, parent_id=None, inherits=True, responsibilities=None):
    return AgentRegistryRecord(
        agent_id=agent_id,
        name=agent_id.title(),
        role=f"{agent_id} role",
        parent_id=parent_id,
        responsibilities=responsibilities or [f"{agent_id} responsibility"],
        inherits_objectives=inherits,
    )


def _effective(agent_id, objectives, source=SOURCE_PROFILE_INTENT):
    items = [
        {
            "text": item,
            "metric": None,
            "source": source,
            "responsibility": None,
            "profile": "completeautomate",
        }
        for item in objectives
    ]
    return {
        "agent_id": agent_id,
        "role_id": agent_id,
        "profile": "completeautomate",
        "profile_id": "completeautomate",
        "source": source,
        "objectives": items,
        "items": items,
        "stored": False,
        "derived": True,
        "version": 1,
        "history": [],
        "responsibilities": [],
        "intent": {},
        "business_intent": {},
    }


@pytest.fixture
def hierarchy(monkeypatch):
    records = [
        _record("oracle"),
        _record("product-owner", parent_id="oracle"),
        _record("code-analyst", parent_id="product-owner"),
        _record("quality-analyst", parent_id="product-owner"),
        _record("seo", parent_id="product-owner"),
        _record("ux-designer", parent_id="product-owner"),
        _record("quality-assurance", parent_id="oracle"),
    ]
    monkeypatch.setattr(
        inheritance, "list_agent_records", AsyncMock(return_value=records)
    )
    monkeypatch.setattr(
        inheritance,
        "get_agent_record",
        AsyncMock(
            side_effect=lambda agent_id: next(
                (r for r in records if r.agent_id == agent_id), None
            )
        ),
    )
    monkeypatch.setattr(
        inheritance,
        "resolve_agent",
        lambda agent_id: (agent_id, {"name": agent_id}),
    )
    monkeypatch.setattr(
        inheritance,
        "resolve_profile",
        AsyncMock(return_value=("completeautomate", {"name": "completeautomate"})),
    )
    effectives = {
        "oracle": _effective("oracle", ["Oracle directive", "Apply guidelines"]),
        "product-owner": _effective("product-owner", ["Own the backlog"]),
        "code-analyst": _effective("code-analyst", ["Inspect code"]),
        "quality-analyst": _effective("quality-analyst", ["Verify stories"]),
        "seo": _effective("seo", ["Audit titles"]),
        "ux-designer": _effective("ux-designer", ["Review screens"]),
        "quality-assurance": _effective("quality-assurance", ["Route requests"]),
    }
    monkeypatch.setattr(
        inheritance,
        "get_effective_objectives",
        AsyncMock(side_effect=lambda agent_id, profile=None: effectives[agent_id]),
    )
    return effectives, records


class TestObjectiveInheritance:
    def test_child_inherits_parent_and_grandparent_objectives(self, hierarchy):
        result = asyncio.run(
            inheritance.get_objectives_with_inheritance("seo", "completeautomate")
        )
        assert result["inherits_objectives"] is True
        assert result["parent_id"] == "product-owner"
        assert result["overridden"] is False
        assert result["own_objectives"][0]["text"] == "Audit titles"
        inherited = result["inherited_objectives"]
        assert [item["text"] for item in inherited] == [
            "Own the backlog",
            "Oracle directive",
            "Apply guidelines",
        ]
        assert inherited[0]["inherited_from"] == "product-owner"
        assert inherited[0]["depth"] == 1
        assert inherited[1]["inherited_from"] == "oracle"
        assert inherited[1]["depth"] == 2
        assert result["inheritance_chain"] == ["product-owner", "oracle"]
        assert [item["text"] for item in result["objectives"]] == [
            "Audit titles",
            "Own the backlog",
            "Oracle directive",
            "Apply guidelines",
        ]
        assert result["objectives"] == result["items"]

    def test_all_product_owner_children_inherit(self, hierarchy):
        for agent_id in ("code-analyst", "quality-analyst", "seo", "ux-designer"):
            result = asyncio.run(
                inheritance.get_objectives_with_inheritance(agent_id)
            )
            assert result["inheritance_chain"] == ["product-owner", "oracle"]
            assert any(
                item["text"] == "Oracle directive"
                for item in result["inherited_objectives"]
            )

    def test_direct_reports_of_oracle_only_inherit_oracle(self, hierarchy):
        result = asyncio.run(inheritance.get_objectives_with_inheritance("quality-assurance"))
        assert result["inheritance_chain"] == ["oracle"]
        assert [item["text"] for item in result["inherited_objectives"]] == [
            "Oracle directive",
            "Apply guidelines",
        ]

    def test_root_has_no_inherited_objectives(self, hierarchy):
        result = asyncio.run(inheritance.get_objectives_with_inheritance("oracle"))
        assert result["parent_id"] is None
        assert result["inherited_objectives"] == []
        assert result["objectives"] == result["own_objectives"]

    def test_own_override_replaces_inherited_in_effective_list(self, hierarchy):
        effectives, _ = hierarchy
        effectives["seo"] = _effective(
            "seo", ["SEO override"], source=SOURCE_OVERRIDE
        )
        result = asyncio.run(inheritance.get_objectives_with_inheritance("seo"))
        assert result["overridden"] is True
        assert result["override_source"] == SOURCE_OVERRIDE
        assert [item["text"] for item in result["objectives"]] == ["SEO override"]
        assert result["own_objectives"][0]["text"] == "SEO override"
        # inherited objectives are still reported for visibility
        assert len(result["inherited_objectives"]) == 3

    def test_inheritance_can_be_disabled_per_agent(self, hierarchy):
        _, records = hierarchy
        seo = next(r for r in records if r.agent_id == "seo")
        seo.inherits_objectives = False
        result = asyncio.run(inheritance.get_objectives_with_inheritance("seo"))
        assert result["inherits_objectives"] is False
        assert result["inherited_objectives"] == []
        assert result["inherited_count"] == 0
        assert result["inheritance_chain"] == []
        assert [item["text"] for item in result["objectives"]] == ["Audit titles"]

    def test_disabled_parent_stops_grandparent_inheritance(self, hierarchy):
        _, records = hierarchy
        po = next(r for r in records if r.agent_id == "product-owner")
        po.inherits_objectives = False
        result = asyncio.run(inheritance.get_objectives_with_inheritance("seo"))
        assert result["inheritance_chain"] == ["product-owner"]
        assert [item["text"] for item in result["inherited_objectives"]] == [
            "Own the backlog"
        ]

    def test_parent_override_flows_down(self, hierarchy):
        effectives, _ = hierarchy
        effectives["oracle"] = _effective(
            "oracle", ["User directive: focus on reliability"], source=SOURCE_OVERRIDE
        )
        result = asyncio.run(inheritance.get_objectives_with_inheritance("seo"))
        oracle_items = [
            item for item in result["inherited_objectives"] if item["inherited_from"] == "oracle"
        ]
        assert oracle_items[0]["text"] == "User directive: focus on reliability"
        assert oracle_items[0]["parent_override"] is True
        assert oracle_items[0]["inheritance_source"] == SOURCE_OVERRIDE

    def test_cycle_is_handled(self, hierarchy, monkeypatch):
        records = [
            _record("a", parent_id="b"),
            _record("b", parent_id="a"),
        ]
        monkeypatch.setattr(
            inheritance, "list_agent_records", AsyncMock(return_value=records)
        )
        monkeypatch.setattr(
            inheritance,
            "get_agent_record",
            AsyncMock(side_effect=lambda agent_id: next(r for r in records if r.agent_id == agent_id)),
        )
        eff = {
            "a": _effective("a", ["A objective"]),
            "b": _effective("b", ["B objective"]),
        }
        monkeypatch.setattr(
            inheritance,
            "get_effective_objectives",
            AsyncMock(side_effect=lambda agent_id, profile=None: eff[agent_id]),
        )
        result = asyncio.run(inheritance.get_objectives_with_inheritance("a"))
        assert result["inheritance_chain"] == ["b"]
        assert [item["text"] for item in result["inherited_objectives"]] == [
            "B objective"
        ]

    def test_parent_lookup_failure_fails_soft(self, hierarchy, monkeypatch):
        async def fail(agent_id, profile=None):
            if agent_id == "oracle":
                raise RuntimeError("Objectives unavailable")
            return _effective(agent_id, [f"{agent_id} objective"])

        monkeypatch.setattr(inheritance, "get_effective_objectives", fail)
        result = asyncio.run(inheritance.get_objectives_with_inheritance("seo"))
        assert result["inheritance_chain"] == ["product-owner"]
        assert [item["text"] for item in result["inherited_objectives"]] == [
            "product-owner objective"
        ]

    def test_unknown_agent_errors_propagate(self, monkeypatch):
        def fail(_agent_id):
            raise ValueError("unknown agent 'missing'")

        monkeypatch.setattr(inheritance, "resolve_agent", fail)
        with pytest.raises(ValueError, match="unknown agent"):
            asyncio.run(inheritance.get_objectives_with_inheritance("missing"))


class TestSetInheritance:
    def test_updates_registry_record(self, hierarchy, monkeypatch):
        saved = AsyncMock(
            side_effect=lambda record: record
        )
        monkeypatch.setattr(inheritance, "save_agent_record", saved)
        result = asyncio.run(inheritance.set_objective_inheritance("seo", False))
        assert result["agent_id"] == "seo"
        assert result["inherits_objectives"] is False
        assert result["record"]["inherits_objectives"] is False
        saved.assert_awaited_once()
        record = saved.await_args[0][0]
        assert record.inherits_objectives is False

    def test_rejects_non_boolean(self, hierarchy):
        with pytest.raises(ValueError, match="boolean"):
            asyncio.run(inheritance.set_objective_inheritance("seo", "no"))

    def test_missing_record_raises(self, hierarchy, monkeypatch):
        monkeypatch.setattr(
            inheritance, "get_agent_record", AsyncMock(return_value=None)
        )
        monkeypatch.setattr(
            inheritance, "list_agent_records", AsyncMock(return_value=[])
        )
        with pytest.raises(ValueError, match="unknown agent"):
            asyncio.run(inheritance.set_objective_inheritance("missing", False))


class TestRegistryInheritanceField:
    def test_registry_record_defaults_and_alias(self):
        default = AgentRegistryRecord(agent_id="seo", name="SEO", role="SEO role")
        assert default.inherits_objectives is True
        alias = AgentRegistryRecord(
            agent_id="seo",
            name="SEO",
            role="SEO role",
            inherit_objectives=False,
        )
        assert alias.inherits_objectives is False
        dumped = alias.model_dump()
        assert dumped["inherits_objectives"] is False

    def test_registry_record_rejects_non_bool(self):
        with pytest.raises(ValueError, match="inherits_objectives must be a boolean"):
            AgentRegistryRecord(
                agent_id="seo",
                name="SEO",
                role="SEO role",
                inherits_objectives="false",
            )


class TestInheritanceRoutes:
    BASE = "/api/v1/agent-objectives"

    @pytest.mark.parametrize(
        ("method", "path"),
        [
            ("GET", "seo/inheritance"),
            ("GET", "seo/inherited"),
            ("POST", "seo/inheritance"),
            ("PUT", "seo/inheritance"),
        ],
    )
    def test_routes_require_admin(self, client, non_admin_headers, method, path):
        response = client.request(
            method, f"{self.BASE}/{path}", headers=non_admin_headers, json={}
        )
        assert response.status_code == 403

    def test_get_inheritance_endpoint(self, client, admin_headers, monkeypatch):
        payload = {
            "agent_id": "seo",
            "profile": "completeautomate",
            "inherits_objectives": True,
            "overridden": False,
            "own_objectives": [{"text": "Audit titles"}],
            "inherited_objectives": [{"text": "Oracle directive"}],
            "objectives": [{"text": "Audit titles"}, {"text": "Oracle directive"}],
        }
        fetch = AsyncMock(return_value=payload)
        monkeypatch.setattr("src.main.get_objectives_with_inheritance", fetch)
        resp = client.get(
            f"{self.BASE}/seo/inheritance",
            headers=admin_headers,
            params={"profile": "completeautomate"},
        )
        assert resp.status_code == 200
        assert resp.json()["inherited_objectives"][0]["text"] == "Oracle directive"
        fetch.assert_awaited_once_with("seo", profile="completeautomate")

    def test_get_inherited_alias_endpoint(self, client, admin_headers, monkeypatch):
        monkeypatch.setattr(
            "src.main.get_objectives_with_inheritance",
            AsyncMock(return_value={"agent_id": "seo", "inherited_objectives": []}),
        )
        resp = client.get(f"{self.BASE}/seo/inherited", headers=admin_headers)
        assert resp.status_code == 200

    def test_get_inheritance_errors(self, client, admin_headers, monkeypatch):
        from athena_client import UpstreamError

        monkeypatch.setattr(
            "src.main.get_objectives_with_inheritance",
            AsyncMock(side_effect=AgentNotFoundError("unknown agent 'x'")),
        )
        assert client.get(f"{self.BASE}/x/inheritance", headers=admin_headers).status_code == 404
        monkeypatch.setattr(
            "src.main.get_objectives_with_inheritance",
            AsyncMock(side_effect=UnknownProfileError("unknown profile")),
        )
        assert (
            client.get(
                f"{self.BASE}/seo/inheritance?profile=x", headers=admin_headers
            ).status_code
            == 404
        )
        monkeypatch.setattr(
            "src.main.get_objectives_with_inheritance",
            AsyncMock(side_effect=UpstreamError("Clio down")),
        )
        assert client.get(f"{self.BASE}/seo/inheritance", headers=admin_headers).status_code == 502

    def test_set_inheritance_endpoint(self, client, admin_headers, monkeypatch):
        save = AsyncMock(
            return_value={"agent_id": "seo", "inherits_objectives": False}
        )
        monkeypatch.setattr("src.main.set_objective_inheritance", save)
        resp = client.post(
            f"{self.BASE}/seo/inheritance",
            headers=admin_headers,
            json={"inherits_objectives": False},
        )
        assert resp.status_code == 200
        assert resp.json()["inherits_objectives"] is False
        save.assert_awaited_once_with("seo", False)

        resp = client.put(
            f"{self.BASE}/seo/inheritance",
            headers=admin_headers,
            json={"inherit_objectives": True},
        )
        assert resp.status_code == 200
        save.assert_awaited_with("seo", True)

    def test_set_inheritance_errors(self, client, admin_headers, monkeypatch):
        from athena_client import UpstreamError

        monkeypatch.setattr(
            "src.main.set_objective_inheritance",
            AsyncMock(side_effect=AgentNotFoundError("unknown agent 'x'")),
        )
        assert (
            client.post(
                f"{self.BASE}/x/inheritance",
                headers=admin_headers,
                json={"inherits_objectives": False},
            ).status_code
            == 404
        )
        monkeypatch.setattr(
            "src.main.set_objective_inheritance",
            AsyncMock(side_effect=UpstreamError("Clio down")),
        )
        assert (
            client.post(
                f"{self.BASE}/seo/inheritance",
                headers=admin_headers,
                json={"inherits_objectives": False},
            ).status_code
            == 502
        )
