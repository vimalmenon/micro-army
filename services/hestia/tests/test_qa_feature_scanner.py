"""Tests for the QA feature scanner (COM-53)."""

import asyncio
import json
from unittest.mock import AsyncMock

import pytest

import qa_feature_scanner as scanner
from athena_client import UpstreamError

BASE = "/api/v1/qa"


def _scope(profile, in_scope, out_of_scope=None, scope_text="Scope text"):
    return {
        "profile": profile,
        "scope_text": scope_text,
        "in_scope": in_scope,
        "out_of_scope": out_of_scope or [],
    }


def _llm_json(**overrides):
    data = {
        "purpose": "Documented purpose",
        "summary": "Documented summary",
        "business_rules": ["Rule one"],
        "workflow_steps": ["Step one"],
        "inputs": ["Input one"],
        "outputs": ["Output one"],
        "actors": ["Admin"],
        "dependencies": ["clio"],
        "states": ["live"],
        "edge_cases": ["Clio down"],
        "gaps": ["None"],
    }
    data.update(overrides)
    return json.dumps(data)


class TestScopedFeatureSelection:
    def test_admin_profile_scans_admin_features_only(self):
        features = scanner.select_scoped_features(
            "admin",
            _scope(
                "admin",
                [
                    "Complete Automate admin console",
                    "supporting microservices",
                    "platform maturity",
                ],
            ),
        )
        names = [f["name"] for f in features]
        assert set(names) == {
            "Product Owner",
            "Oracle",
            "Code Analyst",
            "UX Designer",
            "Quality Assurance",
            "Wiki",
            "Observability",
            "Governance",
            "Security",
        }
        assert "SEO" not in names
        assert "Marketing" not in names

    def test_completeautomate_profile_scans_marketing_features(self):
        features = scanner.select_scoped_features(
            "completeautomate",
            _scope(
                "completeautomate",
                ["Complete Automate marketing website", "SEO", "content", "brand"],
            ),
        )
        assert [f["key"] for f in features] == [
            "marketing",
            "seo",
            "content-strategy",
        ]

    def test_vimalmenon_profile_scans_blog_and_youtube_features(self):
        features = scanner.select_scoped_features(
            "vimalmenon",
            _scope("vimalmenon", ["personal brand", "writing"]),
        )
        assert [f["key"] for f in features] == ["blog-writer", "youtube-script"]

    def test_scope_narrows_to_explicit_feature_names(self):
        features = scanner.select_scoped_features(
            "completeautomate", _scope("completeautomate", ["SEO"])
        )
        assert [f["key"] for f in features] == ["seo"]

    def test_out_of_scope_excludes_feature(self):
        features = scanner.select_scoped_features(
            "completeautomate",
            _scope("completeautomate", ["Complete Automate marketing site"], ["SEO"]),
        )
        keys = [f["key"] for f in features]
        assert "seo" not in keys
        assert "marketing" in keys
        assert "content-strategy" in keys

    def test_feature_entries_include_routes_and_endpoints(self):
        entries = {f["key"]: f for f in scanner.feature_entries()}
        assert entries["seo"]["routes"] == FEATURE_SEO_ROUTES
        assert "POST /api/v1/code/analyze" in entries["code-analyst"]["api_endpoints"]
        assert entries["oracle"]["owning_agent"] == "Business Oracle"


FEATURE_SEO_ROUTES = ["/seo"]


class TestScopeLoading:
    def test_loads_from_oracle_scope_and_normalizes(self, monkeypatch):
        monkeypatch.setattr(
            scanner.oracle_scope,
            "get_scope",
            AsyncMock(
                return_value={
                    "scope_text": " S ",
                    "in_scope": ["SEO", " SEO ", ""],
                    "out_of_scope": ["admin"],
                }
            ),
        )
        scope = asyncio.run(scanner.load_profile_scope("completeautomate"))
        assert scope["source"] == "oracle_scope"
        assert scope["profile"] == "completeautomate"
        assert scope["in_scope"] == ["SEO"]
        assert scope["out_of_scope"] == ["admin"]
        assert scope["scope_text"] == "S"

    def test_falls_back_to_defaults_when_scope_read_fails(self, monkeypatch):
        monkeypatch.setattr(
            scanner.oracle_scope,
            "get_scope",
            AsyncMock(side_effect=RuntimeError("Clio down")),
        )
        scope = asyncio.run(scanner.load_profile_scope("admin"))
        assert scope["source"] == "defaults"
        assert scope["in_scope"]
        assert scope["profile"] == "admin"


class TestBusinessLogicParsing:
    def test_parses_fenced_json_and_normalizes_lists(self):
        raw = "```json\n" + _llm_json(business_rules=[" A ", "A", "", "B"]) + "\n```"
        parsed = scanner._parse_business_logic(raw)
        assert parsed["purpose"] == "Documented purpose"
        assert parsed["business_rules"] == ["A", "B"]
        assert parsed["summary"] == "Documented summary"

    def test_missing_purpose_and_invalid_json_raise(self):
        with pytest.raises(ValueError, match="Missing purpose"):
            scanner._parse_business_logic(_llm_json(purpose=""))
        with pytest.raises(Exception):
            scanner._parse_business_logic("not json")
        with pytest.raises(ValueError, match="Expected a JSON object"):
            scanner._parse_business_logic("[]")


class TestAnalyzeFeature:
    def _feature(self):
        return next(f for f in scanner.feature_entries() if f["key"] == "seo")

    def test_builds_structured_doc_with_llm(self, monkeypatch):
        generate = AsyncMock(return_value=_llm_json())
        monkeypatch.setattr(scanner.pythia_client, "generate_text", generate)
        scope = _scope("completeautomate", ["SEO"], ["admin"])
        doc = asyncio.run(
            scanner.analyze_feature(self._feature(), "completeautomate", scope)
        )
        assert doc["profile"] == "completeautomate"
        assert doc["feature_key"] == "seo"
        assert doc["feature"] == "SEO"
        assert doc["owning_agent"] == "SEO Agent"
        assert doc["routes"] == ["/seo"]
        assert doc["scope"]["in_scope"] == ["SEO"]
        assert doc["scope"]["out_of_scope"] == ["admin"]
        assert doc["business_logic"]["purpose"] == "Documented purpose"
        assert doc["documentation"] == doc["business_logic"]
        assert doc["purpose"] == "Documented purpose"
        assert doc["business_rules"] == ["Rule one"]
        assert doc["documentation_source"] == "pythia"
        assert doc["degraded"] is False
        assert "error" not in doc
        generate.assert_awaited_once()
        prompt = generate.await_args.args[0]
        assert "Profile: completeautomate" in prompt
        assert '"key": "seo"' in prompt

    def test_llm_failure_falls_back_to_deterministic_documentation(self, monkeypatch):
        monkeypatch.setattr(
            scanner.pythia_client,
            "generate_text",
            AsyncMock(side_effect=RuntimeError("Pythia unavailable")),
        )
        scope = _scope("completeautomate", ["SEO"])
        doc = asyncio.run(
            scanner.analyze_feature(self._feature(), "completeautomate", scope)
        )
        assert doc["degraded"] is True
        assert doc["documentation_source"] == "fallback"
        assert "Pythia unavailable" in doc["error"]
        assert doc["business_logic"]["purpose"]
        assert doc["business_logic"]["business_rules"]
        assert "Entry point: /seo" in doc["business_logic"]["workflow_steps"]
        assert any("LLM documentation unavailable" in g for g in doc["gaps"])

    def test_invalid_llm_json_falls_back(self, monkeypatch):
        monkeypatch.setattr(
            scanner.pythia_client,
            "generate_text",
            AsyncMock(return_value="not-json"),
        )
        doc = asyncio.run(
            scanner.analyze_feature(
                self._feature(), "completeautomate", _scope("completeautomate", ["SEO"])
            )
        )
        assert doc["degraded"] is True
        assert doc["documentation_source"] == "fallback"


class TestAnalyzeQaFeatures:
    def _patch(self, monkeypatch, scope=None, llm_raw=None):
        monkeypatch.setattr(
            scanner.oracle_scope,
            "get_scope",
            AsyncMock(return_value=scope or _scope("completeautomate", ["SEO", "content"])),
        )
        monkeypatch.setattr(
            scanner.pythia_client,
            "generate_text",
            AsyncMock(return_value=llm_raw or _llm_json()),
        )
        put = AsyncMock(return_value={})
        monkeypatch.setattr(scanner, "put_item", put)
        return put

    def test_scans_profile_features_and_stores_documents(self, monkeypatch):
        put = self._patch(monkeypatch)
        result = asyncio.run(scanner.analyze_qa_features("completeautomate"))
        assert result["profile"] == "completeautomate"
        assert result["feature_count"] == 3
        assert [d["feature_key"] for d in result["features"]] == [
            "marketing",
            "seo",
            "content-strategy",
        ]
        assert result["items"] == result["features"]
        assert result["degraded"] is False
        assert result["errors"] == []
        assert result["scope"]["profile"] == "completeautomate"
        assert result["scope"]["in_scope"] == ["SEO", "content"]
        assert put.await_count == 3
        stored_keys = [call.args[1] for call in put.await_args_list]
        assert stored_keys == [
            "completeautomate:marketing",
            "completeautomate:seo",
            "completeautomate:content-strategy",
        ]
        assert put.await_args_list[0].args[0] == "qa-feature-docs"
        assert put.await_args_list[0].kwargs["feature_key"] == "marketing"

    def test_feature_filter_limits_scan(self, monkeypatch):
        put = self._patch(monkeypatch)
        result = asyncio.run(
            scanner.analyze_qa_features("completeautomate", feature="SEO")
        )
        assert [d["feature_key"] for d in result["features"]] == ["seo"]
        assert put.await_count == 1

    def test_feature_outside_scope_or_unknown_profile_raises(self, monkeypatch):
        self._patch(monkeypatch)
        with pytest.raises(ValueError, match="not in the completeautomate profile scope"):
            asyncio.run(scanner.analyze_qa_features("completeautomate", feature="oracle"))
        with pytest.raises(ValueError, match="unknown profile"):
            asyncio.run(scanner.analyze_qa_features("bogus"))
        with pytest.raises(ValueError, match="unknown profile"):
            asyncio.run(scanner.analyze_qa_features("   "))

    def test_uses_active_profile_when_none(self, monkeypatch):
        self._patch(monkeypatch, scope=_scope("vimalmenon", ["writing"]))
        monkeypatch.setattr(
            scanner.scope_profiles,
            "get_active_story_profile",
            AsyncMock(return_value="vimalmenon"),
        )
        result = asyncio.run(scanner.analyze_qa_features())
        assert result["profile"] == "vimalmenon"
        assert [d["feature_key"] for d in result["features"]] == [
            "blog-writer",
            "youtube-script",
        ]

    def test_storage_failure_is_recorded_but_docs_returned(self, monkeypatch):
        self._patch(monkeypatch)
        monkeypatch.setattr(
            scanner, "put_item", AsyncMock(side_effect=RuntimeError("Clio down"))
        )
        result = asyncio.run(scanner.analyze_qa_features("completeautomate"))
        assert result["feature_count"] == 3
        assert result["errors"] == [
            "could not store marketing",
            "could not store seo",
            "could not store content-strategy",
        ]
        assert result["degraded"] is True


class TestCronRunAndListing:
    def test_run_scans_all_profiles_and_stores_run(self, monkeypatch):
        async def fake_scan(profile=None):
            return {
                "profile": profile,
                "feature_count": 1 if profile == "admin" else 2,
                "features": [],
                "degraded": profile == "vimalmenon",
                "errors": [],
            }

        monkeypatch.setattr(scanner, "analyze_qa_features", fake_scan)
        put = AsyncMock(return_value={})
        monkeypatch.setattr(scanner, "put_item", put)
        result = asyncio.run(scanner.run_qa_feature_scan())
        assert result["profile_count"] == 3
        assert result["total_features"] == 5
        assert [p["profile"] for p in result["profiles"]] == [
            "admin",
            "completeautomate",
            "vimalmenon",
        ]
        assert result["degraded"] is True
        put.assert_awaited_once()
        assert put.await_args.args[0] == "qa-feature-runs"
        assert put.await_args.args[1].startswith("run:")

    def test_run_single_profile_and_survives_profile_error(self, monkeypatch):
        async def fake_scan(profile=None):
            if profile == "admin":
                raise RuntimeError("boom")
            return {"profile": profile, "feature_count": 1, "features": [], "degraded": False, "errors": []}

        monkeypatch.setattr(scanner, "analyze_qa_features", fake_scan)
        monkeypatch.setattr(scanner, "put_item", AsyncMock(return_value={}))
        single = asyncio.run(scanner.run_qa_feature_scan("vimalmenon"))
        assert single["profile_count"] == 1
        assert single["total_features"] == 1
        all_profiles = asyncio.run(scanner.run_qa_feature_scan())
        assert all_profiles["profile_count"] == 2
        assert any("admin" in e for e in all_profiles["errors"])
        assert all_profiles["degraded"] is True

    def test_run_storage_failure_is_ignored(self, monkeypatch):
        monkeypatch.setattr(
            scanner,
            "analyze_qa_features",
            AsyncMock(
                return_value={
                    "profile": "admin",
                    "feature_count": 0,
                    "features": [],
                    "degraded": False,
                    "errors": [],
                }
            ),
        )
        monkeypatch.setattr(
            scanner, "put_item", AsyncMock(side_effect=RuntimeError("Clio down"))
        )
        result = asyncio.run(scanner.run_qa_feature_scan("admin"))
        assert result["profile_count"] == 1

    def test_list_feature_docs_filters_and_fails_soft(self, monkeypatch):
        items = [
            {"profile": "admin", "feature_key": "oracle"},
            {"profile": "vimalmenon", "feature_key": "blog-writer"},
            "junk",
        ]
        monkeypatch.setattr(scanner, "query_items", AsyncMock(return_value=items))
        docs = asyncio.run(scanner.list_feature_docs("admin"))
        assert docs == [{"profile": "admin", "feature_key": "oracle"}]
        all_docs = asyncio.run(scanner.list_feature_docs())
        assert len(all_docs) == 2
        with pytest.raises(ValueError):
            asyncio.run(scanner.list_feature_docs("bogus"))
        monkeypatch.setattr(
            scanner, "query_items", AsyncMock(side_effect=RuntimeError("Clio down"))
        )
        assert asyncio.run(scanner.list_feature_docs()) == []


class TestQaRoutes:
    @pytest.mark.parametrize(
        ("method", "path"),
        [
            ("POST", f"{BASE}/analyze"),
            ("GET", f"{BASE}/features"),
        ],
    )
    def test_routes_require_admin(self, client, non_admin_headers, method, path):
        response = client.request(method, path, headers=non_admin_headers, json={})
        assert response.status_code == 403

    def test_analyze_route(self, client, admin_headers, monkeypatch):
        result = {
            "generated_at": "2026-12-26T00:00:00+00:00",
            "profile": "completeautomate",
            "feature_count": 1,
            "features": [{"feature_key": "seo", "business_logic": {"purpose": "SEO"}}],
            "items": [{"feature_key": "seo"}],
            "scope": {"profile": "completeautomate"},
            "errors": [],
            "degraded": False,
        }
        scan = AsyncMock(return_value=result)
        monkeypatch.setattr("sophia_routes.analyze_qa_features", scan)
        resp = client.post(
            f"{BASE}/analyze",
            headers=admin_headers,
            json={"profile": "completeautomate", "feature": "seo"},
        )
        assert resp.status_code == 200
        assert resp.json()["features"][0]["feature_key"] == "seo"
        scan.assert_awaited_once_with("completeautomate", feature="seo")

        scan.reset_mock()
        resp = client.post(f"{BASE}/analyze", headers=admin_headers)
        assert resp.status_code == 200
        scan.assert_awaited_once_with(None, feature=None)

    def test_analyze_route_errors(self, client, admin_headers, monkeypatch):
        monkeypatch.setattr(
            "sophia_routes.analyze_qa_features",
            AsyncMock(side_effect=ValueError("unknown profile 'x'")),
        )
        assert (
            client.post(f"{BASE}/analyze", headers=admin_headers, json={}).status_code
            == 400
        )
        monkeypatch.setattr(
            "sophia_routes.analyze_qa_features",
            AsyncMock(side_effect=UpstreamError("Clio down")),
        )
        assert (
            client.post(f"{BASE}/analyze", headers=admin_headers, json={}).status_code
            == 502
        )

    def test_features_list_route(self, client, admin_headers, monkeypatch):
        fetch = AsyncMock(
            return_value=[{"profile": "admin", "feature_key": "oracle"}]
        )
        monkeypatch.setattr("sophia_routes.list_feature_docs", fetch)
        resp = client.get(
            f"{BASE}/features", headers=admin_headers, params={"profile": "admin"}
        )
        assert resp.status_code == 200
        assert resp.json()["count"] == 1
        fetch.assert_awaited_once_with("admin")
        monkeypatch.setattr(
            "sophia_routes.list_feature_docs",
            AsyncMock(side_effect=ValueError("unknown profile")),
        )
        assert (
            client.get(f"{BASE}/features?profile=x", headers=admin_headers).status_code
            == 400
        )
