import asyncio
from unittest.mock import AsyncMock, patch

import pytest

import scope_profiles
import scope_validation


def _scope():
    return {
        "scope_text": "Current scope",
        "in_scope": ["platform"],
        "out_of_scope": ["finance"],
        "version": 3,
    }


def _store(initial):
    holder = {"item": initial}

    async def _get(app, id_):
        return holder["item"]

    async def _put(app, id_, **fields):
        holder["item"] = {"app": app, "id": id_, **fields}
        return holder["item"]

    return AsyncMock(side_effect=_get), AsyncMock(side_effect=_put)


def test_list_profiles_bootstraps_default():
    get_item, put_item = _store(None)
    with patch("scope_profiles.get_item", new=get_item), patch(
        "scope_profiles.get_scope", new=AsyncMock(return_value=_scope())
    ), patch("scope_profiles.put_item", new=put_item):
        profiles = asyncio.run(scope_profiles.list_profiles())
        active = asyncio.run(scope_profiles.get_active_profile())

    assert profiles[0]["name"] == "default"
    assert profiles[0]["scope_text"] == "Current scope"
    assert active == "default"
    put_item.assert_awaited_once()


def test_create_profile_and_rejects_duplicate_or_empty_name():
    stored = {
        "profiles": {},
        "active_profile": "default",
        "version": 1,
        "updated_at": "t",
    }
    get_item, put_item = _store(stored)
    with patch("scope_profiles.get_item", new=get_item), patch(
        "scope_profiles.put_item", new=put_item
    ):
        profile = asyncio.run(scope_profiles.create_profile("work", label="Work"))
        with pytest.raises(ValueError, match="profile work already exists"):
            asyncio.run(scope_profiles.create_profile("work"))
        with pytest.raises(ValueError, match="profile name is required"):
            asyncio.run(scope_profiles.create_profile("  "))

    assert profile["name"] == "work"
    assert profile["label"] == "Work"


def test_create_profile_snapshots_current_scope():
    stored = {"profiles": {}, "version": 1}
    get_item, put_item = _store(stored)
    with patch("scope_profiles.get_item", new=get_item), patch(
        "scope_profiles.get_scope", new=AsyncMock(return_value=_scope())
    ), patch("scope_profiles.put_item", new=put_item):
        profile = asyncio.run(scope_profiles.create_profile("snapshot"))

    assert profile["scope_text"] == "Current scope"
    assert profile["in_scope"] == ["platform"]
    assert profile["out_of_scope"] == ["finance"]


def test_create_profile_with_scope_text_snapshots_lists():
    get_item, put_item = _store({"profiles": {}, "version": 1})
    with patch("scope_profiles.get_item", new=get_item), patch(
        "scope_profiles.get_scope", new=AsyncMock(return_value=_scope())
    ), patch("scope_profiles.put_item", new=put_item):
        profile = asyncio.run(
            scope_profiles.create_profile("custom", scope_text="Custom text")
        )

    assert profile["scope_text"] == "Custom text"
    assert profile["in_scope"] == ["platform"]
    assert profile["out_of_scope"] == ["finance"]


def test_update_profile_updates_fields_and_rejects_unknown():
    stored = {
        "profiles": {
            "work": {
                "name": "work",
                "label": "Old",
                "scope_text": "Old scope",
                "in_scope": [],
                "out_of_scope": [],
                "created_at": "t0",
                "updated_at": "t0",
            }
        },
        "active_profile": "default",
        "version": 2,
    }
    get_item, put_item = _store(stored)
    with patch("scope_profiles.get_item", new=get_item), patch(
        "scope_profiles.put_item", new=put_item
    ):
        profile = asyncio.run(
            scope_profiles.update_profile(
                "work", label="New", scope_text="New scope", in_scope=["x"]
            )
        )
        with pytest.raises(ValueError, match="profile missing not found"):
            asyncio.run(scope_profiles.update_profile("missing"))

    assert profile["label"] == "New"
    assert profile["scope_text"] == "New scope"
    assert profile["in_scope"] == ["x"]


def test_update_profile_version_conflict():
    stored = {
        "profiles": {
            "work": {
                "name": "work",
                "created_at": "t0",
                "updated_at": "t0",
            }
        },
        "active_profile": "default",
        "version": 2,
    }
    with patch("scope_profiles.get_item", new=AsyncMock(return_value=stored)):
        with pytest.raises(scope_profiles.ProfileVersionConflict):
            asyncio.run(scope_profiles.update_profile("work", expected_version=1))


def test_delete_profile_removes_and_rejects_invalid_deletes():
    stored = {
        "profiles": {
            "default": {"name": "default"},
            "work": {"name": "work"},
        },
        "active_profile": "default",
        "version": 1,
    }
    get_item, put_item = _store(stored)
    with patch("scope_profiles.get_item", new=get_item), patch(
        "scope_profiles.put_item", new=put_item
    ):
        assert asyncio.run(scope_profiles.delete_profile("work")) == {"deleted": "work"}
        with pytest.raises(ValueError, match="profile missing not found"):
            asyncio.run(scope_profiles.delete_profile("missing"))
        with pytest.raises(ValueError, match="cannot delete the active profile"):
            asyncio.run(scope_profiles.delete_profile("default"))


def test_activate_profile_switches_scope():
    profile = {
        "name": "work",
        "label": "Work",
        "scope_text": "Work scope",
        "in_scope": ["work"],
        "out_of_scope": ["else"],
        "created_at": "t0",
        "updated_at": "t0",
    }
    stored = {
        "profiles": {"work": profile},
        "active_profile": "default",
        "version": 1,
    }
    get_item, put_item = _store(stored)
    set_scope = AsyncMock(return_value={"version": 8})
    with patch("scope_profiles.get_item", new=get_item), patch(
        "scope_profiles.put_item", new=put_item
    ), patch("scope_profiles.set_scope", new=set_scope):
        result = asyncio.run(scope_profiles.activate_profile("work"))

    set_scope.assert_awaited_once_with(
        "Work scope",
        ["work"],
        ["else"],
        updated_by="activate:work",
        validate=False,
    )
    assert result["active_profile"] == "work"
    assert result["scope_version"] == 8


def test_activate_route_returns_409_on_scope_conflict(client, admin_headers):
    conflict = scope_validation.ScopeConflictError(
        [
            {
                "feature": "admin console",
                "conflicting_story_ids": ["COM-1"],
                "message": "x",
            }
        ]
    )
    with patch("src.main.activate_profile", new=AsyncMock(side_effect=conflict)):
        resp = client.post(
            "/api/v1/oracle/scope/profiles/completeautomate/activate",
            headers=admin_headers,
        )
    assert resp.status_code == 409


def test_activate_route_returns_200_on_success(client, admin_headers):
    result = {
        "active_profile": "completeautomate",
        "scope_version": 4,
        "profile": {
            "name": "completeautomate",
            "label": "Complete Automate",
            "scope_text": "Complete Automate scope",
            "in_scope": ["marketing"],
            "out_of_scope": ["admin"],
            "created_at": "t0",
            "updated_at": "t1",
        },
    }
    with patch("src.main.activate_profile", new=AsyncMock(return_value=result)):
        resp = client.post(
            "/api/v1/oracle/scope/profiles/completeautomate/activate",
            headers=admin_headers,
        )
    assert resp.status_code == 200
    assert resp.json()["active_profile"] == "completeautomate"


def test_get_profile_and_active_name():
    stored = {
        "profiles": {"work": {"name": "work"}},
        "active_profile": "work",
        "version": 1,
    }
    with patch("scope_profiles.get_item", new=AsyncMock(return_value=stored)):
        assert asyncio.run(scope_profiles.get_profile("missing")) is None
        assert asyncio.run(scope_profiles.get_active_profile()) == "work"


def test_rename_profile_preserves_scope_byte_identically():
    profile = {
        "name": "default",
        "label": "Default scope",
        "scope_text": "Current scope",
        "in_scope": ["platform"],
        "out_of_scope": ["finance"],
        "created_at": "t0",
        "updated_at": "t0",
    }
    stored = {
        "profiles": {"default": profile},
        "active_profile": "default",
        "version": 1,
    }
    get_item, put_item = _store(stored)

    with patch("scope_profiles.get_item", new=get_item), patch(
        "scope_profiles.put_item", new=put_item
    ):
        result = asyncio.run(scope_profiles.rename_profile("default", "admin"))

    renamed = put_item.await_args.kwargs["profiles"]["admin"]
    assert result == "admin"
    assert "default" not in put_item.await_args.kwargs["profiles"]
    assert renamed["scope_text"] == profile["scope_text"]
    assert renamed["in_scope"] == profile["in_scope"]
    assert renamed["out_of_scope"] == profile["out_of_scope"]
    assert put_item.await_args.kwargs["active_profile"] == "admin"


def test_rename_profile_idempotent_when_already_renamed():
    stored = {
        "profiles": {
            "admin": {
                "name": "admin",
                "scope_text": "Current scope",
                "in_scope": ["platform"],
                "out_of_scope": ["finance"],
            }
        },
        "active_profile": "admin",
        "version": 1,
    }
    get_item, put_item = _store(stored)

    with patch("scope_profiles.get_item", new=get_item), patch(
        "scope_profiles.put_item", new=put_item
    ):
        result = asyncio.run(scope_profiles.rename_profile("default", "admin"))

    assert result is None
    put_item.assert_not_awaited()


def test_seed_scope_profiles_creates_missing_and_renames():
    get_item, put_item = _store(None)

    with patch("scope_profiles.get_item", new=get_item), patch(
        "scope_profiles.get_scope", new=AsyncMock(return_value=_scope())
    ), patch("scope_profiles.put_item", new=put_item):
        result = asyncio.run(scope_profiles.seed_scope_profiles())
        profiles = asyncio.run(scope_profiles.list_profiles())
        active = asyncio.run(scope_profiles.get_active_profile())

    assert {profile["name"] for profile in profiles} == {
        "admin",
        "completeautomate",
        "vimalmenon",
    }
    assert active == "admin"
    assert result["renamed"] == "admin"
    assert set(result["created"]) == {"completeautomate", "vimalmenon"}


def test_seed_scope_profiles_idempotent_second_run():
    get_item, put_item = _store(None)

    with patch("scope_profiles.get_item", new=get_item), patch(
        "scope_profiles.get_scope", new=AsyncMock(return_value=_scope())
    ), patch("scope_profiles.put_item", new=put_item):
        asyncio.run(scope_profiles.seed_scope_profiles())
        before = {
            profile["name"]: profile["scope_text"]
            for profile in asyncio.run(scope_profiles.list_profiles())
        }

        result = asyncio.run(scope_profiles.seed_scope_profiles())

        after = {
            profile["name"]: profile["scope_text"]
            for profile in asyncio.run(scope_profiles.list_profiles())
        }

    assert result == {"renamed": None, "created": []}
    assert after == before


def test_activate_profile_rejects_empty_scope_text():
    stored = {
        "profiles": {
            "work": {
                "name": "work",
                "scope_text": "   ",
                "in_scope": ["work"],
                "out_of_scope": ["else"],
            }
        },
        "active_profile": "default",
        "version": 1,
    }
    get_item, put_item = _store(stored)
    set_scope = AsyncMock()

    with patch("scope_profiles.get_item", new=get_item), patch(
        "scope_profiles.put_item", new=put_item
    ), patch("scope_profiles.set_scope", new=set_scope):
        with pytest.raises(ValueError, match="scope_text is empty"):
            asyncio.run(scope_profiles.activate_profile("work"))

    set_scope.assert_not_awaited()


def test_activate_profile_rejects_empty_in_scope():
    stored = {
        "profiles": {
            "work": {
                "name": "work",
                "scope_text": "Work scope",
                "in_scope": [],
                "out_of_scope": ["else"],
            }
        },
        "active_profile": "default",
        "version": 1,
    }
    get_item, put_item = _store(stored)
    set_scope = AsyncMock()

    with patch("scope_profiles.get_item", new=get_item), patch(
        "scope_profiles.put_item", new=put_item
    ), patch("scope_profiles.set_scope", new=set_scope):
        with pytest.raises(ValueError, match="in_scope is empty"):
            asyncio.run(scope_profiles.activate_profile("work"))

    set_scope.assert_not_awaited()


def test_activate_profile_idempotent_when_already_active():
    profile = {
        "name": "work",
        "scope_text": "Work scope",
        "in_scope": ["work"],
        "out_of_scope": ["else"],
    }
    stored = {
        "profiles": {"work": profile},
        "active_profile": "work",
        "version": 1,
    }
    get_item, put_item = _store(stored)
    set_scope = AsyncMock()
    get_scope = AsyncMock(return_value={"version": 5})

    with patch("scope_profiles.get_item", new=get_item), patch(
        "scope_profiles.put_item", new=put_item
    ), patch("scope_profiles.set_scope", new=set_scope), patch(
        "scope_profiles.get_scope", new=get_scope
    ):
        result = asyncio.run(scope_profiles.activate_profile("work"))

    assert result["active_profile"] == "work"
    assert result["scope_version"] == 5
    set_scope.assert_not_awaited()
    put_item.assert_not_awaited()


def test_delete_profile_rejects_last_remaining():
    stored = {
        "profiles": {
            "work": {
                "name": "work",
                "scope_text": "Work scope",
                "in_scope": ["work"],
                "out_of_scope": ["else"],
            }
        },
        "active_profile": "ghost",
        "version": 1,
    }
    get_item, put_item = _store(stored)

    with patch("scope_profiles.get_item", new=get_item), patch(
        "scope_profiles.put_item", new=put_item
    ):
        with pytest.raises(
            ValueError, match="cannot delete the last remaining profile"
        ):
            asyncio.run(scope_profiles.delete_profile("work"))


def test_activate_route_returns_400_on_empty_scope(client, admin_headers):
    with patch(
        "src.main.activate_profile",
        new=AsyncMock(
            side_effect=ValueError(
                "cannot activate profile 'completeautomate': scope_text is empty"
            )
        ),
    ):
        resp = client.post(
            "/api/v1/oracle/scope/profiles/completeautomate/activate",
            headers=admin_headers,
        )
    assert resp.status_code == 400
    assert "completeautomate" in resp.json()["detail"]
