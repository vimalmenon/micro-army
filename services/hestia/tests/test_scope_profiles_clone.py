import asyncio
from unittest.mock import AsyncMock, patch

import pytest
import scope_profiles


def _store(initial):
    holder = {"item": initial}

    async def _get(app, id_):
        return holder["item"]

    async def _put(app, id_, **fields):
        holder["item"] = {"app": app, "id": id_, **fields}
        return holder["item"]

    return AsyncMock(side_effect=_get), AsyncMock(side_effect=_put)


def test_clone_profile_copies_scope_inputs_and_sets_source_profile_id():
    stored = {
        "profiles": {
            "admin": {
                "name": "admin",
                "label": "Admin",
                "scope_text": "Admin scope",
                "in_scope": ["admin console"],
                "out_of_scope": ["finance"],
                "created_at": "t0",
                "updated_at": "t0",
            }
        },
        "active_profile": "admin",
        "version": 1,
    }
    get_item, put_item = _store(stored)

    with patch("scope_profiles.get_item", new=get_item), patch(
        "scope_profiles.put_item", new=put_item
    ):
        profile = asyncio.run(scope_profiles.clone_profile("admin", "admin-copy"))

    assert profile["name"] == "admin-copy"
    assert profile["scope_text"] == "Admin scope"
    assert profile["in_scope"] == ["admin console"]
    assert profile["out_of_scope"] == ["finance"]
    assert profile["source_profile_id"] == "admin"
    put_item.assert_awaited()


def test_clone_profile_rejects_duplicate_and_empty_name():
    stored = {
        "profiles": {
            "admin": {"name": "admin"},
            "admin-copy": {"name": "admin-copy"},
        },
        "active_profile": "admin",
        "version": 1,
    }
    get_item, put_item = _store(stored)

    with patch("scope_profiles.get_item", new=get_item), patch(
        "scope_profiles.put_item", new=put_item
    ):
        with pytest.raises(ValueError, match="profile admin-copy already exists"):
            asyncio.run(scope_profiles.clone_profile("admin", "admin-copy"))

    put_item.assert_not_awaited()

    get_item, put_item = _store(
        {
            "profiles": {"admin": {"name": "admin"}},
            "active_profile": "admin",
            "version": 1,
        }
    )

    with patch("scope_profiles.get_item", new=get_item), patch(
        "scope_profiles.put_item", new=put_item
    ):
        with pytest.raises(ValueError, match="profile name is required"):
            asyncio.run(scope_profiles.clone_profile("admin", "  "))

    put_item.assert_not_awaited()


def test_clone_profile_rejects_unknown_source():
    get_item, put_item = _store(
        {"profiles": {}, "active_profile": "admin", "version": 1}
    )

    with patch("scope_profiles.get_item", new=get_item), patch(
        "scope_profiles.put_item", new=put_item
    ):
        with pytest.raises(ValueError, match="profile missing not found"):
            asyncio.run(scope_profiles.clone_profile("missing", "admin-copy"))


def test_clone_profile_is_a_deep_copy():
    stored = {
        "profiles": {
            "admin": {
                "name": "admin",
                "label": "Admin",
                "scope_text": "Admin scope",
                "in_scope": ["admin console"],
                "out_of_scope": ["finance"],
                "business_intent": {"product": "Console", "goals": ["Ship"]},
                "created_at": "t0",
                "updated_at": "t0",
            }
        },
        "active_profile": "admin",
        "version": 1,
    }
    get_item, put_item = _store(stored)

    with patch("scope_profiles.get_item", new=get_item), patch(
        "scope_profiles.put_item", new=put_item
    ):
        clone = asyncio.run(scope_profiles.clone_profile("admin", "admin-copy"))
        clone["in_scope"].append("x")
        assert clone["business_intent"] == {
            "what": "Console",
            "audience": "",
            "goals": ["Ship"],
            "metrics": [],
        }
        clone["business_intent"]["goals"].append("Improve")
        source = asyncio.run(scope_profiles.get_profile("admin"))

    assert source["in_scope"] == ["admin console"]
    assert clone["in_scope"] == ["admin console", "x"]
    assert source["business_intent"]["goals"] == ["Ship"]


def test_clone_profile_audits_with_source_profile_id():
    stored = {
        "profiles": {
            "admin": {
                "name": "admin",
                "label": "Admin",
                "scope_text": "Admin scope",
                "in_scope": ["admin console"],
                "out_of_scope": ["finance"],
                "created_at": "t0",
                "updated_at": "t0",
            }
        },
        "active_profile": "admin",
        "version": 1,
    }
    get_item, put_item = _store(stored)
    audit = AsyncMock()

    with patch("scope_profiles.get_item", new=get_item), patch(
        "scope_profiles.put_item", new=put_item
    ), patch("scope_profiles.record_profile_change", new=audit):
        asyncio.run(scope_profiles.clone_profile("admin", "admin-copy"))

    audit.assert_awaited_once_with(
        actor="admin",
        action="clone",
        profile="admin-copy",
        source_profile_id="admin",
    )


def test_clone_profile_audit_failure_is_soft():
    stored = {
        "profiles": {
            "admin": {
                "name": "admin",
                "label": "Admin",
                "scope_text": "Admin scope",
                "in_scope": ["admin console"],
                "out_of_scope": ["finance"],
                "created_at": "t0",
                "updated_at": "t0",
            }
        },
        "active_profile": "admin",
        "version": 1,
    }
    get_item, put_item = _store(stored)

    with patch("scope_profiles.get_item", new=get_item), patch(
        "scope_profiles.put_item", new=put_item
    ), patch(
        "scope_profiles.record_profile_change",
        new=AsyncMock(side_effect=Exception("clio down")),
    ):
        profile = asyncio.run(scope_profiles.clone_profile("admin", "admin-copy"))

    assert profile["name"] == "admin-copy"


def test_update_profile_audits_edit_for_clone():
    name = "admin-copy"
    stored = {
        "profiles": {
            name: {
                "name": name,
                "label": "Old",
                "scope_text": "Admin scope",
                "in_scope": ["admin console"],
                "out_of_scope": ["finance"],
                "created_at": "t0",
                "updated_at": "t0",
                "source_profile_id": "admin",
            }
        },
        "active_profile": name,
        "version": 1,
    }
    get_item, put_item = _store(stored)
    audit = AsyncMock()

    with patch("scope_profiles.get_item", new=get_item), patch(
        "scope_profiles.put_item", new=put_item
    ), patch("scope_profiles.record_profile_change", new=audit):
        asyncio.run(scope_profiles.update_profile(name, label="New"))

    audit.assert_awaited_once_with(
        actor="admin",
        action="edit",
        profile=name,
        source_profile_id="admin",
        from_version=1,
        to_version=2,
    )


def test_update_profile_audits_non_clone():
    name = "admin"
    stored = {
        "profiles": {
            name: {
                "name": name,
                "label": "Old",
                "scope_text": "Admin scope",
                "in_scope": ["admin console"],
                "out_of_scope": ["finance"],
                "created_at": "t0",
                "updated_at": "t0",
            }
        },
        "active_profile": name,
        "version": 1,
    }
    get_item, put_item = _store(stored)
    audit = AsyncMock()

    with patch("scope_profiles.get_item", new=get_item), patch(
        "scope_profiles.put_item", new=put_item
    ), patch("scope_profiles.record_profile_change", new=audit):
        asyncio.run(scope_profiles.update_profile(name, label="New"))

    audit.assert_awaited_once_with(
        actor="admin",
        action="edit",
        profile=name,
        source_profile_id=None,
        from_version=1,
        to_version=2,
    )


def test_clone_route_returns_200(client, admin_headers):
    profile = {
        "name": "admin-copy",
        "label": "Admin",
        "scope_text": "Admin scope",
        "in_scope": ["admin console"],
        "out_of_scope": ["finance"],
        "created_at": "t0",
        "updated_at": "t1",
        "source_profile_id": "admin",
    }

    with patch("src.main.clone_profile", new=AsyncMock(return_value=profile)):
        resp = client.post(
            "/api/v1/oracle/scope/profiles/admin/clone",
            json={"name": "admin-copy"},
            headers=admin_headers,
        )

    assert resp.status_code == 200
    assert resp.json()["name"] == "admin-copy"


def test_clone_route_returns_400_field_error(client, admin_headers):
    with patch(
        "src.main.clone_profile",
        new=AsyncMock(side_effect=ValueError("profile admin-copy already exists")),
    ):
        resp = client.post(
            "/api/v1/oracle/scope/profiles/admin/clone",
            json={"name": "admin-copy"},
            headers=admin_headers,
        )

    assert resp.status_code == 400
    assert resp.json()["detail"] == {
        "field": "name",
        "message": "profile admin-copy already exists",
    }
