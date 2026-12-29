import asyncio
from copy import deepcopy
from datetime import datetime
from decimal import Decimal
from unittest.mock import AsyncMock, Mock

import agent_objectives as store
import httpx
import pytest
from athena_client import UpstreamError

BASE = "/api/v1/agent-objectives"
ROLE = "product-owner"
PROFILE = "completeautomate"
OTHER_PROFILE = "vimalmenon"
KEY = f"{ROLE}:profile:{PROFILE}"
INTENT = {
    "what": "Workflow automation",
    "audience": "Small teams",
    "goals": ["Ship useful automations", "Increase adoption"],
    "metrics": ["10 active teams"],
}


@pytest.fixture
def documents(monkeypatch):
    docs = {}
    profiles = {PROFILE: {"business_intent": deepcopy(INTENT)}, OTHER_PROFILE: {}}

    def fetch(app, key):
        assert app == "agent-objectives"
        return deepcopy(docs.get(key))

    def save(app, key, **data):
        assert app == "agent-objectives"
        docs[key] = deepcopy(data)

    monkeypatch.setattr(store, "get_item", AsyncMock(side_effect=fetch))
    monkeypatch.setattr(store, "put_item", AsyncMock(side_effect=save))
    monkeypatch.setattr(
        store.scope_profiles, "get_profile", AsyncMock(side_effect=profiles.get)
    )
    monkeypatch.setattr(
        store.scope_profiles, "get_active_profile", AsyncMock(return_value=PROFILE)
    )
    return docs


def test_derive_from_intent_and_declared_responsibilities(monkeypatch):
    parser = Mock(wraps=store.focus_areas._intent_parts)
    monkeypatch.setattr(store.focus_areas, "_intent_parts", parser)
    profile = {"business_intent": INTENT}
    objectives = store.derive_objectives(ROLE, profile, profile_name=PROFILE)
    parser.assert_called_once_with(profile)
    responsibilities = store.ROLE_RESPONSIBILITIES[ROLE]
    assert objectives == [
        {
            "text": f"{responsibility}: {objective}",
            "metric": INTENT["metrics"][0],
            "source": "profile_intent",
            "responsibility": responsibility,
            "profile": PROFILE,
        }
        for responsibility, objective in zip(
            responsibilities, INTENT["goals"] + INTENT["metrics"], strict=True
        )
    ]
    assert store.resolve_agent(" PO ") == (ROLE, store.ROLE_CATALOG[ROLE])

    legacy = {"business_intent": {"product": "Automation", "outcomes": ["Save time"]}}
    legacy_objectives = store.derive_objectives("po", legacy)
    assert all(item["text"].endswith(": Save time") for item in legacy_objectives)
    assert all(item["metric"] is None for item in legacy_objectives)
    assert store.intent_snapshot(legacy) == {
        "what": "Automation",
        "audience": "",
        "goals": [],
        "metrics": [],
    }

    for agent_id, responsibilities in store.ROLE_RESPONSIBILITIES.items():
        defaults = store.derive_objectives(agent_id, {"business_intent": {}})
        assert defaults
        assert [item["text"] for item in defaults] == responsibilities
        assert all(item["source"] == "role_default" for item in defaults)
        assert store.derive_objectives(agent_id, None) == defaults


def test_get_route_derives_without_writing(client, admin_headers, documents):
    response = client.get(f"{BASE}/PO", headers=admin_headers)
    assert response.status_code == 200
    result = response.json()
    assert (result["agent_id"], result["role_id"], result["agent_name"]) == (
        "po",
        ROLE,
        "Product Owner",
    )
    assert result["profile"] == result["profile_id"] == PROFILE
    assert result["intent"] == result["business_intent"] == INTENT
    assert result["source"] == "profile_intent"
    assert (
        result["objectives"]
        == result["items"]
        == store.derive_objectives(
            ROLE, {"business_intent": INTENT}, profile_name=PROFILE
        )
    )
    assert result["version"] == 1
    assert result["history"] == []
    assert result["created_at"] == result["updated_at"] == ""
    store.scope_profiles.get_active_profile.assert_awaited_once()

    response = client.get(f"{BASE}/{ROLE}?profile={PROFILE}", headers=admin_headers)
    assert response.status_code == 200
    assert response.json()["objectives"] == result["objectives"]
    store.put_item.assert_not_awaited()
    assert documents == {}


def test_refresh_and_derive_routes_save_versioned_snapshots(
    client, admin_headers, documents, monkeypatch
):
    first = "2026-01-01T00:00:00+00:00"
    second = "2026-01-02T00:00:00+00:00"
    monkeypatch.setattr(store, "_timestamp", Mock(side_effect=[first, second]))
    response = client.post(f"{BASE}/{ROLE}/refresh", headers=admin_headers)
    assert response.status_code == 200
    result = response.json()
    assert result["source"] == "profile_intent"
    assert result["stored"] and result["derived"]
    assert result["version"] == 1
    assert result["created_at"] == result["updated_at"] == first
    assert result["created_by"] == result["updated_by"] == "vimal.webs@gmail.com"
    assert result["history"] == [
        {
            "version": 1,
            "action": "derived",
            "at": first,
            "by": "vimal.webs@gmail.com",
            "source": "profile_intent",
            "profile_id": PROFILE,
            "objective_count": len(result["objectives"]),
            "from_version": 0,
            "to_version": 1,
        }
    ]
    assert documents[KEY]["intent"] == INTENT
    assert documents[KEY]["responsibilities"] == store.ROLE_RESPONSIBILITIES[ROLE]

    response = client.post(
        f"{BASE}/po/derive?profile={OTHER_PROFILE}",
        headers=admin_headers,
        json={"profile_id": PROFILE, "actor": "reviewer", "reason": "new intent"},
    )
    assert response.status_code == 200
    refreshed = response.json()
    assert refreshed["version"] == 2
    assert refreshed["created_at"] == first
    assert refreshed["updated_at"] == second
    assert refreshed["created_by"] == result["created_by"]
    assert refreshed["updated_by"] == "reviewer"
    assert len(refreshed["history"]) == 2
    assert refreshed["history"][:1] == result["history"]
    assert refreshed["history"][1]["action"] == "refresh"
    assert refreshed["history"][1]["reason"] == "new intent"

    response = client.get(f"{BASE}/{ROLE}", headers=admin_headers)
    assert response.status_code == 200
    assert response.json()["version"] == documents[KEY]["version"] == 2
    assert (
        response.json()["history"] == documents[KEY]["history"] == refreshed["history"]
    )
    assert store.put_item.await_count == 2


def test_override_precedence_and_forced_refresh(documents):
    async def scenario():
        await store.set_objectives("po", "Role override")
        store.scope_profiles.get_profile.assert_not_awaited()
        for profile in (PROFILE, OTHER_PROFILE):
            effective = await store.get_effective_objectives(ROLE, profile)
            assert effective["source"] == "override"
            assert effective["objectives"][0]["text"] == "Role override"
            assert (
                effective["objectives"][0]["profile"]
                == effective["profile_id"]
                == profile
            )
        assert store.put_item.await_count == 1
        await store.refresh_objectives(ROLE, PROFILE)
        assert (await store.get_effective_objectives(ROLE, PROFILE))[
            "source"
        ] == "override"
        await store.set_objectives(
            ROLE, [{"objective": "Profile override"}], profile_id=PROFILE
        )
        snapshot = deepcopy(documents)
        effective = await store.get_effective_objectives(ROLE, PROFILE)
        assert effective["objectives"][0]["text"] == "Profile override"
        role_override = await store.get_effective_objectives(ROLE, OTHER_PROFILE)
        assert role_override["objectives"][0]["text"] == "Role override"
        protected = await store.refresh_objectives(ROLE, PROFILE)
        assert protected["objectives"] == effective["objectives"]
        assert documents == snapshot
        assert store.put_item.await_count == 3

        refreshed = await store.refresh_objectives(ROLE, PROFILE, force=True)
        assert refreshed["source"] == "profile_intent"
        assert refreshed["version"] == 3
        assert [event["action"] for event in refreshed["history"]] == [
            "derived",
            "override",
            "refresh",
        ]
        assert store.put_item.await_count == 4

    asyncio.run(scenario())


def test_post_override_records_actor_and_appends_history(
    client, admin_headers, documents
):
    response = client.post(
        f"{BASE}/po",
        headers=admin_headers,
        json={"profile": " CompleteAutomate ", "objectives": [" Scope the backlog "]},
    )
    assert response.status_code == 200
    first = response.json()
    saved = deepcopy(documents[KEY])
    assert saved["agent_id"] == ROLE and saved["profile_id"] == PROFILE
    assert saved["intent"] == INTENT
    assert first["agent_id"] == "po"
    assert saved["source"] == first["source"] == "override"
    assert (
        saved["objectives"]
        == first["objectives"]
        == [
            {
                "text": "Scope the backlog",
                "metric": None,
                "source": "override",
                "responsibility": None,
                "profile": PROFILE,
            }
        ]
    )
    assert saved["created_by"] == saved["updated_by"] == "vimal.webs@gmail.com"
    assert datetime.fromisoformat(saved["created_at"]).utcoffset().total_seconds() == 0
    assert datetime.fromisoformat(saved["updated_at"]).utcoffset().total_seconds() == 0

    response = client.post(
        f"{BASE}/{ROLE}",
        headers=admin_headers,
        json={
            "profile_id": PROFILE,
            "objectives": [{"text": "Prioritize", "metric": " 5 stories "}, "Refine"],
            "actor": "reviewer",
            "reason": "revised priorities",
        },
    )
    assert response.status_code == 200
    second = response.json()
    assert saved["version"] == 1 and second["version"] == documents[KEY]["version"] == 2
    assert second["created_by"] == saved["created_by"]
    assert second["created_at"] == saved["created_at"]
    assert second["updated_by"] == "reviewer"
    assert second["history"][:1] == saved["history"]
    assert [event["action"] for event in second["history"]] == ["override", "override"]
    assert second["history"][-1]["from_version"] == 1
    assert second["history"][-1]["to_version"] == 2
    assert second["history"][-1]["reason"] == "revised priorities"
    assert second["objectives"][0]["metric"] == "5 stories"

    response = client.post(
        f"{BASE}/{ROLE}", headers=admin_headers, json={"text": "Check", "metric": "1"}
    )
    assert response.status_code == 200
    assert documents[ROLE]["profile_id"] == ""
    assert documents[ROLE]["objectives"][0]["metric"] == "1"


def test_legacy_role_snapshot_normalizes_fields(documents):
    documents[KEY] = "not a document"
    documents[ROLE] = {
        "version": Decimal("3"),
        "objectives": [None, {"text": " "}, {"text": " Snapshot ", "source": "bad"}],
        "history": [
            None,
            {"version": Decimal("3"), "from_version": "0", "to_version": "3"},
        ],
    }
    result = asyncio.run(store.get_effective_objectives(ROLE, PROFILE))
    assert result["source"] == "role_default"
    assert result["version"] == 3
    assert result["history"] == [{"version": 3, "from_version": 0, "to_version": 3}]
    assert result["intent"] == INTENT
    assert result["objectives"] == [
        {
            "text": "Snapshot",
            "metric": None,
            "source": "role_default",
            "responsibility": None,
            "profile": PROFILE,
        }
    ]
    store.put_item.assert_not_awaited()


def test_unknown_agent_and_profile_service_errors(documents):
    async def scenario():
        for operation in (
            store.get_effective_objectives,
            store.set_objectives,
            store.refresh_objectives,
        ):
            with pytest.raises(
                store.AgentNotFoundError, match="unknown agent 'missing'"
            ):
                await operation("missing")
        with pytest.raises(
            store.UnknownProfileError, match="unknown profile 'missing'"
        ):
            await store.get_effective_objectives(ROLE, "Missing")
        with pytest.raises(ValueError, match="objective text is required"):
            await store.set_objectives(ROLE, ["valid", {}])

    asyncio.run(scenario())
    store.get_item.assert_not_awaited()
    store.put_item.assert_not_awaited()
    assert documents == {}


@pytest.mark.parametrize(
    ("method", "suffix", "body", "status", "detail"),
    [
        ("GET", "/missing", None, 404, "unknown agent"),
        ("POST", "/missing", {"objectives": ["valid"]}, 404, "unknown agent"),
        ("POST", "/missing/refresh", None, 404, "unknown agent"),
        ("GET", f"/{ROLE}?profile=doesnotexist", None, 404, "unknown profile"),
        (
            "POST",
            f"/{ROLE}",
            {"profile": "doesnotexist", "objectives": ["valid"]},
            404,
            "unknown profile",
        ),
        ("POST", f"/{ROLE}/derive?profile=doesnotexist", None, 404, "unknown profile"),
        ("POST", f"/{ROLE}", {"objectives": []}, 400, "at least one objective"),
        ("POST", f"/{ROLE}", {}, 400, "at least one objective"),
    ],
)
def test_route_validation(
    client, admin_headers, documents, method, suffix, body, status, detail
):
    response = client.request(method, BASE + suffix, headers=admin_headers, json=body)
    assert response.status_code == status
    assert detail in response.json()["detail"]
    store.get_item.assert_not_awaited()
    store.put_item.assert_not_awaited()


def test_routes_require_admin(client, non_admin_headers, documents):
    assert client.get(f"{BASE}/{ROLE}").status_code == 401
    assert client.get(f"{BASE}/{ROLE}", headers=non_admin_headers).status_code == 403
    assert (
        client.post(f"{BASE}/{ROLE}", headers=non_admin_headers, json={}).status_code
        == 403
    )
    assert (
        client.post(f"{BASE}/{ROLE}/refresh", headers=non_admin_headers).status_code
        == 403
    )
    store.get_item.assert_not_awaited()
    store.put_item.assert_not_awaited()


def test_routes_surface_upstream_failures(client, admin_headers, documents):
    store.get_item.side_effect = UpstreamError("Clio unavailable")
    response = client.get(f"{BASE}/{ROLE}", headers=admin_headers)
    assert response.status_code == 502
    assert response.json()["detail"] == "Clio failed to load agent objectives"
    store.get_item.side_effect = None
    store.put_item.side_effect = httpx.ConnectError("Clio unavailable")
    response = client.post(
        f"{BASE}/{ROLE}", headers=admin_headers, json={"text": "Test"}
    )
    assert response.status_code == 502
    assert response.json()["detail"] == "Clio failed to save agent objectives"
    response = client.post(f"{BASE}/{ROLE}/refresh", headers=admin_headers)
    assert response.status_code == 502
    assert response.json()["detail"] == "Clio failed to save derived agent objectives"
    assert documents == {}


def test_hierarchy_root():
    """Oracle is the root of the hierarchy."""
    assert store.get_root() == "oracle"
    assert store.get_parent("oracle") is None


def test_hierarchy_parent_child():
    """Test parent-child relationships."""
    # Product Owner reports to Oracle
    assert store.get_parent("product-owner") == "oracle"
    
    # Code Analyst, Quality Analyst, SEO, UX Designer report to Product Owner
    assert store.get_parent("code-analyst") == "product-owner"
    assert store.get_parent("quality-analyst") == "product-owner"
    assert store.get_parent("seo") == "product-owner"
    assert store.get_parent("ux-designer") == "product-owner"
    
    # Quality Assurance, Blog Writer, YouTube Script, Marketing, Content Strategist, Quality Assurance report to Oracle
    assert store.get_parent("quality-assurance") == "oracle"
    assert store.get_parent("blog-writer") == "oracle"
    assert store.get_parent("youtube-script") == "oracle"
    assert store.get_parent("marketing") == "oracle"
    assert store.get_parent("content-strategist") == "oracle"
    assert store.get_parent("quality-assurance") == "oracle"


def test_hierarchy_children():
    """Test get_children returns direct children."""
    # Oracle's children
    oracle_children = store.get_children("oracle")
    assert "product-owner" in oracle_children
    assert "quality-assurance" in oracle_children
    assert "blog-writer" in oracle_children
    assert "youtube-script" in oracle_children
    assert "marketing" in oracle_children
    assert "content-strategist" in oracle_children
    assert "quality-assurance" in oracle_children
    assert len(oracle_children) == 7
    
    # Product Owner's children
    po_children = store.get_children("product-owner")
    assert "code-analyst" in po_children
    assert "quality-analyst" in po_children
    assert "seo" in po_children
    assert "ux-designer" in po_children
    assert len(po_children) == 4
    
    # Leaf agents have no children
    assert store.get_children("code-analyst") == []
    assert store.get_children("quality-assurance") == []


def test_hierarchy_ancestors():
    """Test get_ancestors returns path to root."""
    # Oracle has no ancestors
    assert store.get_ancestors("oracle") == []
    
    # Product Owner's ancestor is Oracle
    assert store.get_ancestors("product-owner") == ["oracle"]
    
    # Code Analyst's ancestors are Product Owner, then Oracle
    ancestors = store.get_ancestors("code-analyst")
    assert ancestors == ["product-owner", "oracle"]
    
    # Quality Analyst's ancestors are Product Owner, then Oracle
    ancestors = store.get_ancestors("quality-analyst")
    assert ancestors == ["product-owner", "oracle"]


def test_hierarchy_descendants():
    """Test get_descendants returns all descendants."""
    # Oracle has all other agents as descendants
    oracle_descendants = store.get_descendants("oracle")
    assert "product-owner" in oracle_descendants
    assert "code-analyst" in oracle_descendants
    assert "quality-analyst" in oracle_descendants
    assert "seo" in oracle_descendants
    assert "ux-designer" in oracle_descendants
    assert "quality-assurance" in oracle_descendants
    assert "blog-writer" in oracle_descendants
    assert "youtube-script" in oracle_descendants
    assert "marketing" in oracle_descendants
    assert "content-strategist" in oracle_descendants
    assert "quality-assurance" in oracle_descendants
    assert len(oracle_descendants) == 11
    
    # Product Owner has 4 descendants
    po_descendants = store.get_descendants("product-owner")
    assert "code-analyst" in po_descendants
    assert "quality-analyst" in po_descendants
    assert "seo" in po_descendants
    assert "ux-designer" in po_descendants
    assert len(po_descendants) == 4
    
    # Leaf agents have no descendants
    assert store.get_descendants("code-analyst") == []
    assert store.get_descendants("quality-assurance") == []


def test_hierarchy_unknown_agent():
    """Test hierarchy functions raise AgentNotFoundError for unknown agents."""
    with pytest.raises(store.AgentNotFoundError):
        store.get_parent("unknown-agent")
    
    with pytest.raises(store.AgentNotFoundError):
        store.get_children("unknown-agent")
    
    with pytest.raises(store.AgentNotFoundError):
        store.get_ancestors("unknown-agent")
    
    with pytest.raises(store.AgentNotFoundError):
        store.get_descendants("unknown-agent")


def test_hierarchy_alias_resolution():
    """Test hierarchy functions resolve agent aliases."""
    # "po" is an alias for "product-owner"
    assert store.get_parent("po") == "oracle"
    assert store.get_children("po") == store.get_children("product-owner")
    
    # "apollo" is an alias for "code-analyst"
    assert store.get_parent("apollo") == "product-owner"
    assert store.get_ancestors("apollo") == ["product-owner", "oracle"]
