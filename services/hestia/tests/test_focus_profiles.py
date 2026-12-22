import asyncio
from copy import deepcopy
from unittest.mock import AsyncMock, call

import focus_areas
import pytest
import scope_profiles
from clio_client import UpstreamError

EMPTY = {"focuses": [], "active": None, "features": {}}
FALLBACK = {
    "focuses": ["Global Focus", "Global Growth"],
    "active": "Global Focus",
    "features": {"Global Focus": "Oracle", "Global Growth": "Marketing"},
}
MARKETING = {
    "focuses": ["Marketing", "SEO", "Conversion"],
    "features": {"Marketing": "Marketing", "SEO": "SEO", "Conversion": None},
}
MARKETING_PROFILE = {
    "business_intent": {"product": "Consultancy marketing website"},
    "out_of_scope": ["Admin console"],
    "scope_text": "No platform or dashboard work.",
}
PATH = "/api/v1/oracle/focus-areas"


@pytest.fixture
def store(monkeypatch):
    read = AsyncMock(return_value={**FALLBACK, "version": 4})

    async def save(app, item_id, **fields):
        read.return_value = deepcopy(fields)

    put = AsyncMock(side_effect=save)
    audit = AsyncMock()
    monkeypatch.setattr(focus_areas, "get_item", read)
    monkeypatch.setattr(focus_areas, "get_item_strict", read)
    monkeypatch.setattr(focus_areas, "put_item", put)
    monkeypatch.setattr(focus_areas, "record_focus_change", audit)
    return read, put, audit


def test_migration_copies_global_catalog_to_admin_and_is_idempotent(store):
    read, put, audit = store
    result = asyncio.run(
        focus_areas.migrate_focus_store(
            actor="startup", profile_names=[" Partner ", "partner", "admin", ""]
        )
    )
    assert result["migrated"] is True
    assert result["version"] == 5
    assert result["fallback"] == FALLBACK
    assert result["admin_focuses"] == FALLBACK["focuses"]
    assert list(result["profiles"]) == [
        "admin",
        "completeautomate",
        "vimalmenon",
        "partner",
    ]
    updated_at = read.return_value["updated_at"]
    for name, own in result["profiles"].items():
        assert own == {
            **(FALLBACK if name == "admin" else EMPTY),
            "source": "migration",
            "updated_at": updated_at,
        }
    audit.assert_awaited_once_with(
        actor="startup",
        action="focus_migrate",
        profile="admin",
        version=5,
        focuses=FALLBACK["focuses"],
        active=FALLBACK["active"],
        reason="copied global focus list into admin profile",
    )
    assert asyncio.run(focus_areas.migrate_focus_store()) == {
        **result,
        "migrated": False,
    }
    put.assert_awaited_once()
    audit.assert_awaited_once()


def test_migration_initializes_absent_store_but_propagates_failed_read(
    store, monkeypatch
):
    read, put, _ = store
    read.return_value = None
    strict_read = AsyncMock(side_effect=UpstreamError("Clio offline"))
    monkeypatch.setattr(focus_areas, "get_item_strict", strict_read)
    with pytest.raises(UpstreamError, match="Clio offline"):
        asyncio.run(focus_areas.migrate_focus_store())
    put.assert_not_awaited()

    strict_read.side_effect = None
    strict_read.return_value = None
    result = asyncio.run(focus_areas.migrate_focus_store())
    assert result["version"] == 1
    assert result["fallback"] == EMPTY
    assert result["admin_focuses"] == []


def test_empty_profile_inherits_fallback_and_first_add_starts_fresh(store):
    asyncio.run(focus_areas.migrate_focus_store())
    inherited = asyncio.run(focus_areas.list_focus_areas(profile=" CompleteAutomate "))
    assert inherited["profile"] == "completeautomate"
    assert inherited["inherited"] is True
    assert {key: inherited[key] for key in FALLBACK} == FALLBACK
    with pytest.raises(ValueError, match="already exists"):
        asyncio.run(
            focus_areas.add_focus_area("global focus", profile="completeautomate")
        )

    own = asyncio.run(
        focus_areas.add_focus_area("Website", "SEO", profile="completeautomate")
    )
    assert own["inherited"] is False
    assert own["focuses"] == ["Website"]
    assert own["features"] == {"Website": "SEO"}
    assert own["active"] == "Website"
    assert own["fallback"] == FALLBACK
    assert (
        asyncio.run(focus_areas.get_active_focus_area(profile="vimalmenon"))
        == "Global Focus"
    )
    assert (
        asyncio.run(focus_areas.get_active_focus_feature(profile="completeautomate"))
        == "SEO"
    )
    assert (
        asyncio.run(
            focus_areas.get_active_focus_feature(
                "Global Focus", profile="completeautomate"
            )
        )
        is None
    )
    admin = asyncio.run(focus_areas.list_focus_areas(profile="  "))
    assert admin["focuses"] == FALLBACK["focuses"]
    assert admin["inherited"] is False


def test_delete_inherited_is_rejected_and_clear_materializes_a_snapshot(store):
    _, put, audit = store
    with pytest.raises(
        ValueError, match="inherited from the global fallback.*'partner'"
    ):
        asyncio.run(focus_areas.delete_focus_area("global focus", profile="partner"))
    put.assert_not_awaited()
    audit.assert_not_awaited()

    result = asyncio.run(focus_areas.clear_active_focus(profile="partner"))
    assert result["inherited"] is False
    assert result["active"] is None
    assert result["focuses"] == FALLBACK["focuses"]
    assert result["features"] == FALLBACK["features"]
    assert result["fallback"] == FALLBACK
    assert (
        asyncio.run(focus_areas.get_active_focus_area(profile="other"))
        == FALLBACK["active"]
    )


@pytest.mark.parametrize(
    ("operation", "features"),
    [
        (focus_areas.activate_focus_area, {"Global Growth": "Marketing"}),
        (focus_areas.set_active_focus_area, {}),
    ],
)
def test_activate_or_set_on_inherited_profile_materializes_only_target(
    store, operation, features
):
    result = asyncio.run(operation("global growth", profile="partner"))
    assert result["focuses"] == ["Global Growth"]
    assert result["features"] == features
    assert result["active"] == "Global Growth"
    assert result["fallback"] == FALLBACK


def test_writes_increment_version_and_audit_own_state(store, caplog):
    _, _, audit = store
    kwargs = {"profile": " PARTNER ", "actor": "maintainer"}
    operations = [
        (
            focus_areas.add_focus_area("Release", **kwargs),
            "focus_add",
            ["Release"],
            "Release",
        ),
        (
            focus_areas.activate_focus_area("Release", **kwargs),
            "focus_activate",
            ["Release"],
            "Release",
        ),
        (
            focus_areas.set_active_focus_area("Delivery", **kwargs),
            "focus_set",
            ["Release", "Delivery"],
            "Delivery",
        ),
        (
            focus_areas.clear_active_focus(**kwargs),
            "focus_clear",
            ["Release", "Delivery"],
            None,
        ),
        (
            focus_areas.delete_focus_area("Delivery", **kwargs),
            "focus_delete",
            ["Release"],
            None,
        ),
        (focus_areas.delete_focus_area("Release", **kwargs), "focus_delete", [], None),
    ]
    audit.side_effect = RuntimeError("audit sink offline")
    expected_audit = []
    for version, (operation, action, focuses, active) in enumerate(operations, 5):
        result = asyncio.run(operation)
        assert result["version"] == version
        assert result["inherited"] == (not focuses)
        expected_audit.append(
            call(
                actor="maintainer",
                action=action,
                profile="partner",
                version=version,
                focuses=focuses,
                active=active,
                reason="",
            )
        )
    assert result["focuses"] == FALLBACK["focuses"]
    assert audit.await_args_list == expected_audit
    assert "audit sink offline" in caplog.text


def test_list_all_focus_states_coerces_malformed_payload(store):
    read, _, _ = store
    read.return_value = {
        "focuses": ["Global Focus", 1],
        "active": False,
        "features": {"Global Focus": "Oracle", "bad": 4, 9: "SEO"},
        "profiles": {
            " Admin ": {
                "focuses": "bad",
                "active": 3,
                "features": [],
                "source": "unknown",
            },
            "broken": [],
            1: {},
        },
        "version": True,
        "updated_at": 2,
    }
    assert asyncio.run(focus_areas.list_all_focus_states(strict=True)) == {
        "focuses": ["Global Focus"],
        "active": None,
        "features": {"Global Focus": "Oracle"},
        "profiles": {"admin": {**EMPTY, "source": "", "updated_at": ""}},
        "version": 0,
        "updated_at": None,
    }
    read.assert_awaited_once_with("oracle-focus", "areas")
    read.return_value = ["not a store"]
    assert asyncio.run(focus_areas.list_all_focus_states()) == {
        **EMPTY,
        "profiles": {},
        "version": 0,
        "updated_at": None,
    }


@pytest.mark.parametrize(
    ("profile", "expected"),
    [
        (MARKETING_PROFILE, MARKETING),
        ({"business_intent": {"product": "Personal PORTFOLIO"}}, MARKETING),
        (
            {
                "business_intent": {"product": "Admin console/platform"},
                "in_scope": ["Telemetry"],
            },
            {
                "focuses": ["Platform", "Observability"],
                "features": {"Platform": None, "Observability": "Observability"},
            },
        ),
        (
            {"business_intent": {"audience": "Website operators"}},
            {
                "focuses": [*MARKETING["focuses"], "Platform"],
                "features": {**MARKETING["features"], "Platform": None},
            },
        ),
        (
            {"business_intent": {"product": "Blog"}},
            {
                "focuses": ["Content Strategy"],
                "features": {"Content Strategy": "Content Strategy"},
            },
        ),
        ({}, {"focuses": [], "features": {}}),
        (
            {
                "business_intent": {
                    "goals": ["  ", "Reduce delays ", "reduce DELAYS", "x" * 90],
                    "outcomes": ["x" * 80, "Save time", "Ignored"],
                }
            },
            {
                "focuses": ["Reduce delays", "x" * 80, "Save time"],
                "features": {"Reduce delays": None, "x" * 80: None, "Save time": None},
            },
        ),
    ],
)
def test_derive_focus_areas(profile, expected):
    assert focus_areas.derive_focus_areas(profile) == expected


def test_derive_replaces_own_catalog_and_preserves_other_profiles(store, monkeypatch):
    read, _, audit = store
    read.return_value["profiles"] = {
        "admin": FALLBACK,
        "other": {**EMPTY, "focuses": ["Other"]},
    }
    get_profile = AsyncMock(return_value=MARKETING_PROFILE)
    monkeypatch.setattr(scope_profiles, "get_profile", get_profile)

    result = asyncio.run(focus_areas.derive_profile_focus(" ADMIN ", actor="operator"))

    get_profile.assert_awaited_once_with("admin")
    assert result["active"] == "Marketing"
    assert result["focuses"] == MARKETING["focuses"]
    assert result["features"] == MARKETING["features"]
    assert result["fallback"] == FALLBACK
    assert read.return_value["profiles"]["admin"]["source"] == "derived"
    assert asyncio.run(focus_areas.list_focus_areas(profile="other"))["focuses"] == [
        "Other"
    ]
    audit.assert_awaited_once_with(
        actor="operator",
        action="focus_derive",
        profile="admin",
        version=5,
        focuses=MARKETING["focuses"],
        active="Marketing",
        reason="derived from business intent",
    )


def test_derive_empty_inherits_fallback_and_missing_profile_does_not_write(
    store, monkeypatch
):
    read, put, audit = store
    get_profile = AsyncMock(side_effect=[None, {"business_intent": {}}])
    monkeypatch.setattr(scope_profiles, "get_profile", get_profile)
    with pytest.raises(ValueError, match="profile partner not found"):
        asyncio.run(focus_areas.derive_profile_focus("partner"))
    put.assert_not_awaited()

    result = asyncio.run(focus_areas.derive_profile_focus("partner"))
    assert result["inherited"] is True
    assert result["focuses"] == FALLBACK["focuses"]
    assert read.return_value["profiles"]["partner"]["focuses"] == []
    assert audit.await_args.kwargs["focuses"] == []
    assert audit.await_args.kwargs["actor"] == "oracle"


@pytest.mark.parametrize(
    ("method", "suffix", "body", "handler", "expected"),
    [
        ("GET", "?profile=partner", None, "list_focus_areas", call(profile="partner")),
        (
            "POST",
            "",
            {"name": "Name", "feature": "SEO"},
            "add_focus_area",
            call("Name", "SEO", profile="partner", actor="operator"),
        ),
        (
            "POST",
            "/activate",
            {"name": "Name"},
            "activate_focus_area",
            call("Name", None, profile="partner", actor="operator"),
        ),
        (
            "DELETE",
            "",
            {"name": "Name"},
            "delete_focus_area",
            call("Name", profile="partner", actor="operator"),
        ),
        (
            "POST",
            "/delete",
            {"name": "Name"},
            "delete_focus_area",
            call("Name", profile="partner", actor="operator"),
        ),
        (
            "POST",
            "/clear",
            {},
            "clear_active_focus",
            call(profile="partner", actor="operator"),
        ),
        (
            "POST",
            "/derive",
            {},
            "derive_profile_focus",
            call("partner", actor="operator"),
        ),
        (
            "POST",
            "/clear",
            None,
            "clear_active_focus",
            call(profile=None, actor="admin"),
        ),
        ("POST", "/derive", None, "derive_profile_focus", call("admin", actor="admin")),
    ],
)
def test_focus_routes_forward_profile_and_actor(
    client, admin_headers, monkeypatch, method, suffix, body, handler, expected
):
    from src import main

    result = {
        **FALLBACK,
        "profile": "partner",
        "inherited": True,
        "fallback": FALLBACK,
        "version": 4,
    }
    execute = AsyncMock(return_value=result)
    monkeypatch.setattr(main, handler, execute)
    payload = (
        {}
        if body is None
        else {"json": {**body, "profile": "partner", "actor": "operator"}}
    )

    response = client.request(method, PATH + suffix, headers=admin_headers, **payload)

    assert response.status_code == 200
    assert response.json() == {**result, "updated_at": None}
    assert execute.await_args_list == [expected]


def test_focus_derive_route_maps_unknown_profile_and_upstream_errors(
    client, admin_headers, monkeypatch
):
    get_profile = AsyncMock(side_effect=[None, UpstreamError("Clio offline")])
    monkeypatch.setattr(scope_profiles, "get_profile", get_profile)
    for status, message in [(400, "profile missing not found"), (502, "Clio offline")]:
        response = client.post(
            PATH + "/derive", headers=admin_headers, json={"profile": "missing"}
        )
        assert response.status_code == status
        assert response.json()["detail"] == message


def test_focus_routes_reject_non_admin(client, non_admin_headers):
    assert client.get(PATH, headers=non_admin_headers).status_code == 403
    assert client.post(PATH + "/derive", headers=non_admin_headers).status_code == 403


def test_focus_routes_reject_invalid_profile_type(client, admin_headers):
    response = client.post(
        PATH + "/derive", headers=admin_headers, json={"profile": ["invalid"]}
    )
    assert response.status_code == 422
