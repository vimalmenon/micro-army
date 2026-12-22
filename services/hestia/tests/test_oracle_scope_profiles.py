import asyncio
from unittest.mock import AsyncMock, call, patch

import oracle
import oracle_scope
import pytest
import scope_audit
import scope_profiles
from scope_profiles import UnknownScopeProfileError

APP = "oracle-scope"
PROFILE = "completeautomate"
PROFILE_ID = f"scope:{PROFILE}"
MARKETING = {
    "scope_text": "Marketing website scope",
    "version": 2,
    "in_scope": ["SEO"],
    "out_of_scope": ["admin console"],
}
GLOBAL = {
    "scope_text": "Admin platform scope",
    "version": 7,
    "in_scope": ["microservices"],
    "out_of_scope": ["marketing"],
    "history": [{"version": 6, "scope_text": "Previous global scope"}],
}


@pytest.fixture
def store(monkeypatch):
    docs = {"current": GLOBAL, PROFILE_ID: MARKETING}

    def read(app, id_):
        assert app == APP
        return docs.get(id_)

    def write(app, id_, **fields):
        assert app == APP
        docs[id_] = fields
        return fields

    read_item = AsyncMock(side_effect=read)
    put_item = AsyncMock(side_effect=write)
    monkeypatch.setattr(oracle_scope, "get_item", read_item)
    monkeypatch.setattr(oracle_scope, "put_item", put_item)
    return docs, read_item, put_item


def test_reads_normalized_profile_document_without_profile_lookup(store, monkeypatch):
    _, read, _ = store
    lookup = AsyncMock()
    monkeypatch.setattr(scope_profiles, "get_profile", lookup)

    result = asyncio.run(oracle_scope.get_scope(" CompleteAutomate "))
    read.assert_awaited_once_with(APP, PROFILE_ID)
    assert {key: result[key] for key in MARKETING} == MARKETING
    assert result["profile"] == PROFILE
    assert asyncio.run(oracle_scope.get_scope_text(PROFILE)) == MARKETING["scope_text"]
    assert (
        asyncio.run(oracle_scope.get_scope("admin"))["scope_text"]
        != result["scope_text"]
    )
    lookup.assert_not_awaited()


def test_missing_profile_document_inherits_normalized_global_scope(store):
    _, read, _ = store
    inherited = asyncio.run(oracle_scope.get_scope("vimalmenon"))
    assert read.await_args_list == [call(APP, "scope:vimalmenon"), call(APP, "current")]
    global_scope = asyncio.run(oracle_scope.get_scope())
    assert inherited == {**global_scope, "profile": "vimalmenon"}
    assert {key: global_scope[key] for key in GLOBAL if key != "history"} == {
        key: value for key, value in GLOBAL.items() if key != "history"
    }
    assert inherited["history"][0]["scope_text"] == "Previous global scope"
    assert "profile" not in global_scope


def test_profile_edits_and_rollback_keep_separate_history(store, monkeypatch):
    docs, _, put = store
    audit_put = AsyncMock()
    monkeypatch.setattr(scope_audit, "put_item", audit_put)
    validate = AsyncMock(
        return_value={"conflicts": [], "warnings": [], "archived_story_ids": []}
    )
    monkeypatch.setattr(oracle_scope, "validate_scope_change", validate)
    update = asyncio.run(
        oracle_scope.set_scope(
            "New marketing scope", profile=PROFILE, expected_version=2
        )
    )
    assert update["version"] == 3
    assert put.await_args.args == (APP, PROFILE_ID)
    assert docs[PROFILE_ID]["profile"] == update["profile"] == PROFILE
    assert update["history"][0]["scope_text"] == MARKETING["scope_text"]
    assert audit_put.await_args.kwargs["profile"] == PROFILE
    validate.assert_awaited_once_with(["SEO"], ["SEO"], ["admin console"])

    with pytest.raises(oracle_scope.ScopeVersionConflict) as conflict:
        asyncio.run(
            oracle_scope.set_scope("Stale", profile=PROFILE, expected_version=2)
        )
    assert (conflict.value.expected, conflict.value.actual) == (2, 3)
    assert put.await_count == 1

    patched = asyncio.run(
        oracle_scope.patch_scope(in_scope=["Lead generation"], profile=PROFILE)
    )
    assert patched["scope_text"] == "New marketing scope"
    assert patched["out_of_scope"] == ["admin console"]
    versions = asyncio.run(oracle_scope.list_versions(PROFILE))
    assert [(v["version"], v["is_current"]) for v in versions] == [
        (2, False),
        (3, False),
        (4, True),
    ]
    assert asyncio.run(oracle_scope.diff_versions(2, 4, PROFILE))["in_scope"] == {
        "added": ["Lead generation"],
        "removed": ["SEO"],
    }

    rolled_back = asyncio.run(
        oracle_scope.rollback_scope(2, reason="undo", profile=PROFILE)
    )
    assert rolled_back["version"] == 5
    assert rolled_back["scope_text"] == MARKETING["scope_text"]
    assert rolled_back["in_scope"] == ["SEO"]
    assert audit_put.await_args.kwargs["action"] == "rollback"
    assert audit_put.await_args.kwargs["reason"] == "undo"
    assert all(args.args == (APP, PROFILE_ID) for args in put.await_args_list)
    assert docs["current"] == GLOBAL


def test_first_profile_edit_uses_global_fallback_version(store, monkeypatch):
    docs, _, _ = store
    monkeypatch.setattr(scope_audit, "record_scope_change", AsyncMock())
    result = asyncio.run(
        oracle_scope.set_scope(
            "New portfolio scope",
            profile="vimalmenon",
            expected_version=7,
            validate=False,
        )
    )
    assert docs["scope:vimalmenon"]["version"] == 8
    assert result["history"][-1]["scope_text"] == GLOBAL["scope_text"]
    assert result["in_scope"] == GLOBAL["in_scope"]


def test_seeding_creates_distinct_scopes_and_preserves_existing_edits(
    store, monkeypatch
):
    docs, _, put = store
    audit = AsyncMock()
    monkeypatch.setattr(scope_audit, "record_scope_change", audit)
    docs.pop(PROFILE_ID)
    docs["scope:admin"] = {}
    names = ["admin", PROFILE, "vimalmenon"]

    assert asyncio.run(oracle_scope.seed_profile_scopes()) == {
        "created": names,
        "existing": [],
    }
    for name, remit in zip(
        names, ["platform maturity", "marketing website", "personal portfolio website"]
    ):
        doc = docs[f"scope:{name}"]
        assert doc["profile"] == name
        assert doc["version"] == 1
        assert doc["updated_by"] == "seed"
        assert doc["history"] == []
        assert remit in doc["scope_text"]
        assert doc["in_scope"] and doc["out_of_scope"]
    assert put.await_count == 3

    docs[PROFILE_ID]["scope_text"] = "Owner's custom remit"
    put.reset_mock()
    assert asyncio.run(oracle_scope.seed_profile_scopes()) == {
        "created": [],
        "existing": names,
    }
    assert docs[PROFILE_ID]["scope_text"] == "Owner's custom remit"
    put.assert_not_awaited()
    audit.assert_not_awaited()


@pytest.mark.parametrize("failure", [None, RuntimeError("Clio offline")])
def test_unknown_and_blank_profiles_never_read_or_write_scope(
    store, monkeypatch, failure
):
    _, read, put = store
    lookup = AsyncMock(return_value=None, side_effect=failure)
    monkeypatch.setattr(scope_profiles, "get_profile", lookup)
    with pytest.raises(UnknownScopeProfileError, match="unknown profile 'bogus'"):
        asyncio.run(oracle_scope.get_scope(" Bogus "))
    with pytest.raises(UnknownScopeProfileError, match="unknown profile 'bogus'"):
        asyncio.run(oracle_scope.set_scope("New scope", profile="bogus"))
    with pytest.raises(ValueError, match="profile name is required"):
        asyncio.run(oracle_scope.get_scope("  "))
    assert lookup.await_args_list == [call("bogus"), call("bogus")]
    read.assert_not_awaited()
    put.assert_not_awaited()


def test_custom_profile_is_validated_before_falling_back(store, monkeypatch):
    lookup = AsyncMock(return_value={"name": "custom"})
    monkeypatch.setattr(scope_profiles, "get_profile", lookup)
    scope = asyncio.run(oracle_scope.get_scope(" Custom "))
    lookup.assert_awaited_once_with("custom")
    assert scope["profile"] == "custom"
    assert scope["scope_text"] == GLOBAL["scope_text"]


def test_failed_profile_read_is_not_treated_as_missing(monkeypatch):
    strict_read = AsyncMock(side_effect=oracle_scope.UpstreamError("Clio offline"))
    global_read = AsyncMock()
    put = AsyncMock()
    monkeypatch.setattr(oracle_scope, "get_item_strict", strict_read)
    monkeypatch.setattr(oracle_scope, "get_item_soft", global_read)
    monkeypatch.setattr(oracle_scope, "put_item", put)

    with pytest.raises(oracle_scope.UpstreamError, match="Clio offline"):
        asyncio.run(oracle_scope.get_scope(PROFILE))
    with pytest.raises(oracle_scope.UpstreamError, match="Clio offline"):
        asyncio.run(oracle_scope.seed_profile_scopes())

    assert strict_read.await_args_list == [
        call(APP, PROFILE_ID),
        call(APP, "scope:admin"),
    ]
    global_read.assert_not_awaited()
    put.assert_not_awaited()


@pytest.fixture
def oracle_query_mocks(monkeypatch):
    def profile_context(profile):
        if profile == "bogus":
            raise UnknownScopeProfileError("unknown profile 'bogus'")
        return {
            "profile": profile,
            "exists": True,
            "scope_text": "Legacy context scope",
            "focus": "Legacy focus",
        }

    monkeypatch.setattr(
        scope_profiles, "get_profile_focus", AsyncMock(side_effect=profile_context)
    )
    for name, result in {
        "list_guidelines": [{"id": "g1", "content": "Use these guidelines"}],
        "get_knowledge_context": "",
        "get_parameters": [
            {"key": "scope_text", "value": GLOBAL["scope_text"]},
            {"key": "in_scope", "value": "Global-only scope term"},
            {"key": "risk_appetite", "value": "balanced"},
        ],
        "_append_decision_to_wiki": None,
        "record_active_profile_usage": None,
        "generate_text": '{"decision":"yes","guideline_ids":["g1"]}',
    }.items():
        monkeypatch.setattr(oracle, name, AsyncMock(return_value=result))
    monkeypatch.setattr(oracle.profile_guardrails, "capture_agent_run", AsyncMock())
    monkeypatch.setattr(
        oracle, "inject_active_lessons", AsyncMock(side_effect=lambda _, system: system)
    )
    monkeypatch.setattr(
        oracle,
        "get_scope_text",
        AsyncMock(
            side_effect={
                PROFILE: MARKETING["scope_text"],
                "admin": GLOBAL["scope_text"],
            }.__getitem__
        ),
    )
    focuses = {
        PROFILE: {"active": "SEO growth", "focuses": ["Other focus"]},
        "admin": {"focuses": [" ", "Platform reliability"]},
    }
    monkeypatch.setattr(
        oracle,
        "list_focus_areas",
        AsyncMock(side_effect=lambda *, profile: focuses[profile]),
    )


def test_query_uses_profile_scope_in_both_messages_and_catalog_focus(
    oracle_query_mocks,
):
    for profile, scope, other_scope, focus in (
        (PROFILE, MARKETING["scope_text"], GLOBAL["scope_text"], "SEO growth"),
        (
            "admin",
            GLOBAL["scope_text"],
            MARKETING["scope_text"],
            "Platform reliability",
        ),
    ):
        decision = asyncio.run(oracle.query_oracle("q", profile=profile))
        assert decision["profile"] == profile
        prompt, system = oracle.generate_text.await_args.args
        assert scope in prompt and scope in system
        assert other_scope not in prompt and other_scope not in system
        assert f"- scope_text: {scope}" in prompt
        assert "- risk_appetite: balanced" in prompt
        assert "Global-only scope term" not in prompt
        assert f"The current Oracle focus for profile {profile} is: {focus}." in system

    assert oracle.get_scope_text.await_args_list == [call(PROFILE), call("admin")]
    assert oracle.list_focus_areas.await_args_list == [
        call(profile=PROFILE),
        call(profile="admin"),
    ]
    marketing, admin = oracle.generate_text.await_args_list
    assert all(a != b for a, b in zip(marketing.args, admin.args))
    oracle.generate_text.reset_mock()
    with pytest.raises(UnknownScopeProfileError, match="unknown profile 'bogus'"):
        asyncio.run(oracle.query_oracle("q", profile="bogus"))
    oracle.generate_text.assert_not_awaited()


def test_query_falls_back_on_scope_and_focus_read_errors(oracle_query_mocks):
    oracle.get_scope_text.side_effect = [
        oracle_scope.UpstreamError("offline"),
        GLOBAL["scope_text"],
    ]
    oracle.list_focus_areas.side_effect = oracle_scope.UpstreamError("offline")
    asyncio.run(oracle.query_oracle("q", profile=PROFILE))
    assert oracle.get_scope_text.await_args_list == [call(PROFILE), call()]
    prompt, system = oracle.generate_text.await_args.args
    assert GLOBAL["scope_text"] in prompt and GLOBAL["scope_text"] in system
    assert f"The current Oracle focus for profile {PROFILE} is: Legacy focus." in system


def test_query_without_active_profile_reads_global_scope(
    oracle_query_mocks, monkeypatch
):
    monkeypatch.setattr(
        scope_profiles,
        "get_active_profile_focus",
        AsyncMock(return_value={"exists": False}),
    )
    oracle.get_scope_text.side_effect = None
    oracle.get_scope_text.return_value = GLOBAL["scope_text"]
    result = asyncio.run(oracle.query_oracle("q"))
    assert result["profile"] == "admin"
    oracle.get_scope_text.assert_awaited_once_with()


SCOPE_URL = "/api/v1/oracle/scope"
PROFILE_SCOPE = {**MARKETING, "profile": PROFILE}


def test_scope_get_with_and_without_profile(client, admin_headers):
    with patch(
        "src.main.get_scope", new=AsyncMock(side_effect=[PROFILE_SCOPE, GLOBAL])
    ) as get:
        profile = client.get(
            SCOPE_URL, params={"profile": PROFILE}, headers=admin_headers
        )
        global_scope = client.get(SCOPE_URL, headers=admin_headers)
    assert profile.status_code == global_scope.status_code == 200
    assert profile.json()["scope_text"] == MARKETING["scope_text"]
    assert profile.json()["profile"] == PROFILE
    assert global_scope.json()["scope_text"] == GLOBAL["scope_text"]
    assert "profile" not in global_scope.json()
    assert global_scope.json()["updated_at"] is None
    assert get.await_args_list == [call(PROFILE), call(None)]


@pytest.mark.parametrize(
    "method,path,params,body,dependency,result,expected",
    [
        (
            "PUT",
            "",
            {},
            {"scope_text": "New"},
            "set_scope",
            PROFILE_SCOPE,
            call("New", None, None, expected_version=None, profile=PROFILE),
        ),
        (
            "PATCH",
            "",
            {},
            {"in_scope": ["SEO"]},
            "patch_scope",
            PROFILE_SCOPE,
            call(None, ["SEO"], None, expected_version=None, profile=PROFILE),
        ),
        ("GET", "/versions", {}, None, "list_versions", [MARKETING], call(PROFILE)),
        ("GET", "/versions/2", {}, None, "get_version", MARKETING, call(2, PROFILE)),
        (
            "GET",
            "/diff",
            {"a": 1, "b": 2},
            None,
            "diff_versions",
            {
                "from": 1,
                "to": 2,
                "scope_text": {"changed": True, "unified": ""},
                "in_scope": {"added": [], "removed": []},
                "out_of_scope": {"added": [], "removed": []},
            },
            call(1, 2, PROFILE),
        ),
        (
            "POST",
            "/rollback",
            {},
            {"version": 2, "reason": "undo"},
            "rollback_scope",
            PROFILE_SCOPE,
            call(2, "admin", "undo", profile=PROFILE),
        ),
    ],
)
def test_scope_routes_forward_profile_and_map_unknown(
    client, admin_headers, method, path, params, body, dependency, result, expected
):
    with patch(f"src.main.{dependency}", new=AsyncMock(return_value=result)) as handler:
        response = client.request(
            method,
            SCOPE_URL + path,
            params={**params, "profile": PROFILE},
            headers=admin_headers,
            json=body,
        )
        assert response.status_code == 200, response.text
        assert handler.await_args == expected

        handler.side_effect = UnknownScopeProfileError("unknown profile 'bogus'")
        response = client.request(
            method,
            SCOPE_URL + path,
            params={**params, "profile": "bogus"},
            headers=admin_headers,
            json=body,
        )
    assert response.status_code == 404
    assert response.json()["detail"] == "unknown profile 'bogus'"


def test_scope_get_maps_unknown_profile(client, admin_headers):
    with patch(
        "src.main.get_scope",
        new=AsyncMock(side_effect=UnknownScopeProfileError("unknown profile 'bogus'")),
    ):
        response = client.get(
            SCOPE_URL, params={"profile": "bogus"}, headers=admin_headers
        )
    assert response.status_code == 404
    assert response.json()["detail"] == "unknown profile 'bogus'"
