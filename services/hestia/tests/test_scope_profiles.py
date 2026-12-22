import asyncio
import inspect
from copy import deepcopy
from unittest.mock import AsyncMock, patch

import oracle_scope
import pytest
import scope_audit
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
    with (
        patch("scope_profiles.get_item", new=get_item),
        patch("scope_profiles.get_scope", new=AsyncMock(return_value=_scope())),
        patch("scope_profiles.put_item", new=put_item),
    ):
        profiles = asyncio.run(scope_profiles.list_profiles())
        active = asyncio.run(scope_profiles.get_active_profile())

    assert profiles[0]["name"] == "default"
    assert profiles[0]["scope_text"] == "Current scope"
    assert profiles[0]["business_intent"] == scope_profiles.DEFAULT_BUSINESS_INTENT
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
    with (
        patch("scope_profiles.get_item", new=get_item),
        patch("scope_profiles.put_item", new=put_item),
        patch("scope_profiles.record_profile_change", new=AsyncMock()),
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
    with (
        patch("scope_profiles.get_item", new=get_item),
        patch("scope_profiles.get_scope", new=AsyncMock(return_value=_scope())),
        patch("scope_profiles.put_item", new=put_item),
    ):
        profile = asyncio.run(scope_profiles.create_profile("snapshot"))

    assert profile["scope_text"] == "Current scope"
    assert profile["in_scope"] == ["platform"]
    assert profile["out_of_scope"] == ["finance"]
    assert profile["business_intent"] == scope_profiles.DEFAULT_BUSINESS_INTENT


def test_profile_business_intent_is_preserved_when_omitted_and_replaced_when_set():
    stored = {"profiles": {"admin": {"name": "admin"}}}
    get_item, put_item = _store(stored)
    raw_intent = {"product": " Console ", "goals": [" Release "]}
    with (
        patch("scope_profiles.get_item", new=get_item),
        patch("scope_profiles.put_item", new=put_item),
        patch("scope_profiles.get_scope", new=AsyncMock(return_value=_scope())),
        patch("scope_profiles.record_profile_change", new=AsyncMock()),
    ):
        created = asyncio.run(
            scope_profiles.create_profile("work", business_intent=raw_intent)
        )
        raw_intent["goals"].append("Another goal")
        kept = asyncio.run(scope_profiles.update_profile("work", label="New label"))
        cleared = asyncio.run(scope_profiles.update_profile("work", business_intent={}))
        persisted = asyncio.run(scope_profiles.get_profile("work"))

    assert (
        kept["business_intent"]
        == created["business_intent"]
        == {
            "what": "Console",
            "audience": "",
            "goals": ["Release"],
            "metrics": [],
        }
    )
    assert (
        cleared["business_intent"]
        == persisted["business_intent"]
        == scope_profiles.DEFAULT_BUSINESS_INTENT
    )


def test_get_profile_coerces_malformed_stored_business_intent():
    stored = {
        "profiles": {
            "work": {
                "name": "work",
                "business_intent": {
                    "product": 42,
                    "audience": "Operator",
                    "goals": ["Ship", 99],
                    "outcomes": "More releases",
                },
            },
        }
    }
    with patch("scope_profiles.get_item", new=AsyncMock(return_value=stored)):
        profile = asyncio.run(scope_profiles.get_profile("work"))

    assert profile["business_intent"] == {
        "what": "",
        "audience": "Operator",
        "goals": ["Ship"],
        "metrics": [],
    }


def test_create_profile_with_scope_text_snapshots_lists():
    get_item, put_item = _store({"profiles": {}, "version": 1})
    with (
        patch("scope_profiles.get_item", new=get_item),
        patch("scope_profiles.get_scope", new=AsyncMock(return_value=_scope())),
        patch("scope_profiles.put_item", new=put_item),
    ):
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
    with (
        patch("scope_profiles.get_item", new=get_item),
        patch("scope_profiles.put_item", new=put_item),
        patch("scope_profiles.record_profile_change", new=AsyncMock()),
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
    with (
        patch("scope_profiles.get_item", new=get_item),
        patch("scope_profiles.put_item", new=put_item),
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
    with (
        patch("scope_profiles.get_item", new=get_item),
        patch("scope_profiles.put_item", new=put_item),
        patch("scope_profiles.get_scope", new=AsyncMock(return_value=_scope())),
        patch("scope_profiles.set_scope", new=set_scope),
    ):
        preview = asyncio.run(scope_profiles.preview_profile_activation("work"))
        result = asyncio.run(
            scope_profiles.activate_profile(
                "work", confirmed=True, diff_hash=preview["diff_hash"]
            )
        )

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

    with (
        patch("scope_profiles.get_item", new=get_item),
        patch("scope_profiles.put_item", new=put_item),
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

    with (
        patch("scope_profiles.get_item", new=get_item),
        patch("scope_profiles.put_item", new=put_item),
    ):
        result = asyncio.run(scope_profiles.rename_profile("default", "admin"))

    assert result is None
    put_item.assert_not_awaited()


def test_seed_scope_profiles_creates_missing_and_renames():
    get_item, put_item = _store(None)

    with (
        patch("scope_profiles.get_item", new=get_item),
        patch("scope_profiles.get_scope", new=AsyncMock(return_value=_scope())),
        patch("scope_profiles.put_item", new=put_item),
    ):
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
    intents = {profile["name"]: profile["business_intent"] for profile in profiles}
    assert intents == {
        "admin": scope_profiles.DEFAULT_ADMIN_BUSINESS_INTENT,
        **{
            seed["name"]: seed["business_intent"]
            for seed in scope_profiles.SEED_PROFILES
        },
    }
    assert all(all(intent.values()) for intent in intents.values())


def test_seed_scope_profiles_idempotent_second_run():
    get_item, put_item = _store(
        {
            "profiles": {"admin": {"name": "admin"}},
            "active_profile": "admin",
            "version": 1,
        }
    )

    with (
        patch("scope_profiles.get_item", new=get_item),
        patch("scope_profiles.put_item", new=put_item),
        patch("scope_profiles.record_profile_change", new=AsyncMock()),
    ):
        first = asyncio.run(scope_profiles.seed_scope_profiles())
        assert asyncio.run(scope_profiles.get_profile("admin"))["business_intent"] == (
            scope_profiles.DEFAULT_ADMIN_BUSINESS_INTENT
        )
        custom = asyncio.run(
            scope_profiles.update_profile(
                "admin", business_intent={"goals": ["Custom"]}
            )
        )
        before = asyncio.run(scope_profiles.list_profiles())
        put_item.reset_mock()

        result = asyncio.run(scope_profiles.seed_scope_profiles())
        after = asyncio.run(scope_profiles.list_profiles())

    assert first == {
        "renamed": None,
        "created": ["completeautomate", "vimalmenon"],
        "remitted": ["admin"],
    }
    assert result == {"renamed": None, "created": [], "remitted": []}
    assert after == before
    assert (
        next(profile for profile in after if profile["name"] == "admin")[
            "business_intent"
        ]
        == custom["business_intent"]
    )
    put_item.assert_not_awaited()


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

    with (
        patch("scope_profiles.get_item", new=get_item),
        patch("scope_profiles.put_item", new=put_item),
        patch("scope_profiles.set_scope", new=set_scope),
    ):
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

    with (
        patch("scope_profiles.get_item", new=get_item),
        patch("scope_profiles.put_item", new=put_item),
        patch("scope_profiles.set_scope", new=set_scope),
    ):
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

    with (
        patch("scope_profiles.get_item", new=get_item),
        patch("scope_profiles.put_item", new=put_item),
        patch("scope_profiles.set_scope", new=set_scope),
        patch("scope_profiles.get_scope", new=get_scope),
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

    with (
        patch("scope_profiles.get_item", new=get_item),
        patch("scope_profiles.put_item", new=put_item),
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


def test_get_allocations_defaults_when_absent():
    get_item, put_item = _store(
        {"profiles": {"admin": {"name": "admin"}}, "version": 1}
    )
    with (
        patch("scope_profiles.get_item", get_item),
        patch("scope_profiles.put_item", put_item),
    ):
        assert asyncio.run(scope_profiles.get_allocations()) == {
            "admin": 20,
            "vimalmenon": 30,
            "completeautomate": 50,
        }


def test_set_allocations_valid_persists_and_round_trips():
    get_item, put_item = _store(
        {
            "profiles": {"admin": {"name": "admin"}},
            "active_profile": "admin",
            "version": 1,
        }
    )
    allocations = {"admin": 25, "vimalmenon": 25, "completeautomate": 50}
    with (
        patch("scope_profiles.get_item", get_item),
        patch("scope_profiles.put_item", put_item),
        patch("scope_profiles.record_allocation_change", new=AsyncMock()),
    ):
        assert asyncio.run(scope_profiles.set_allocations(allocations)) == allocations
        assert asyncio.run(scope_profiles.get_allocations()) == allocations


def test_get_stored_allocations_distinguishes_unset_from_persisted():
    item = {"profiles": {"admin": {"name": "admin"}}, "version": 1}
    allocations = {"admin": 25, "vimalmenon": 30, "completeautomate": 45}
    with patch(
        "scope_profiles.get_item",
        new=AsyncMock(side_effect=[item, {**item, "allocations": allocations}]),
    ):
        assert asyncio.run(scope_profiles.get_stored_allocations()) is None
        assert asyncio.run(scope_profiles.get_stored_allocations()) == allocations


@pytest.mark.parametrize(
    "bad",
    [
        {"admin": 20, "vimalmenon": 30, "completeautomate": 49},
        {"admin": 0, "vimalmenon": 30, "completeautomate": 70},
        {"admin": -5, "vimalmenon": 30, "completeautomate": 75},
        {"admin": 20.5, "vimalmenon": 30, "completeautomate": 49.5},
        {"admin": 120, "vimalmenon": 30, "completeautomate": -50},
        {"admin": 20, "vimalmenon": 30},
        {"admin": 20, "vimalmenon": 30, "completeautomate": 40, "foo": 10},
    ],
)
def test_set_allocations_rejects_invalid_without_persisting(bad):
    get_item, put_item = _store(
        {"profiles": {"admin": {"name": "admin"}}, "version": 1}
    )
    with (
        patch("scope_profiles.get_item", get_item),
        patch("scope_profiles.put_item", put_item),
    ):
        with pytest.raises(ValueError):
            asyncio.run(scope_profiles.set_allocations(bad))
        put_item.assert_not_awaited()


def test_set_allocations_leaves_active_profile_and_scope_text_byte_identical():
    get_item, put_item = _store(
        {
            "profiles": {
                "admin": {
                    "name": "admin",
                    "scope_text": "Scope text",
                    "in_scope": ["a"],
                    "out_of_scope": ["b"],
                }
            },
            "active_profile": "admin",
            "version": 3,
        }
    )
    with (
        patch("scope_profiles.get_item", get_item),
        patch("scope_profiles.put_item", put_item),
        patch("scope_profiles.record_allocation_change", new=AsyncMock()),
    ):
        asyncio.run(
            scope_profiles.set_allocations(
                {"admin": 25, "vimalmenon": 30, "completeautomate": 45}
            )
        )

    assert put_item.await_args.kwargs["active_profile"] == "admin"
    assert put_item.await_args.kwargs["profiles"]["admin"]["scope_text"] == "Scope text"
    assert put_item.await_args.kwargs["profiles"]["admin"]["in_scope"] == ["a"]
    assert put_item.await_args.kwargs["profiles"]["admin"]["out_of_scope"] == ["b"]


def test_set_allocations_leaves_oracle_scope_byte_identical():
    scope_key = ("oracle-scope", "current")
    profiles_key = ("oracle-scope-profiles", "profiles")
    scope = {
        "scope_text": "  Exact scope text\n\twith whitespace & symbols \u2014 \u2713  ",
        "in_scope": ["platform"],
        "out_of_scope": ["finance"],
        "version": 3,
        "updated_by": "admin",
        "updated_at": "2026-12-17T00:00:00+00:00",
        "history": [],
    }
    collection = {
        "profiles": {
            "admin": {
                "name": "admin",
                "label": "Admin",
                "scope_text": "Profile scope text",
                "in_scope": ["platform"],
                "out_of_scope": ["finance"],
                "business_intent": deepcopy(
                    scope_profiles.DEFAULT_ADMIN_BUSINESS_INTENT
                ),
                "created_at": "",
                "updated_at": "",
                "source_profile_id": None,
                "last_applied_at": None,
                "last_applied_by": None,
                "oracle_query_count": 0,
                "po_pick_count": 0,
            }
        },
        "allocations": {"admin": 20, "vimalmenon": 30, "completeautomate": 50},
        "active_profile": "admin",
        "version": 1,
        "updated_at": "2026-12-17T00:00:00+00:00",
    }
    store = deepcopy({scope_key: scope, profiles_key: collection})

    async def get_item(app, id_):
        return store.get((app, id_))

    async def put_item(app, id_, **fields):
        store[(app, id_)] = fields
        return fields

    profiles_put = AsyncMock(side_effect=put_item)
    scope_put = AsyncMock(side_effect=put_item)
    allocations = {"admin": 25, "vimalmenon": 25, "completeautomate": 50}
    with (
        patch("scope_profiles.get_item", new=AsyncMock(side_effect=get_item)),
        patch("scope_profiles.put_item", new=profiles_put),
        patch("oracle_scope.get_item", new=AsyncMock(side_effect=get_item)),
        patch("oracle_scope.put_item", new=scope_put),
        patch("scope_profiles.record_allocation_change", new=AsyncMock()),
    ):
        before = asyncio.run(oracle_scope.get_scope())
        result = asyncio.run(scope_profiles.set_allocations(allocations))
        after = asyncio.run(oracle_scope.get_scope())

    assert result == allocations
    assert profiles_put.await_args.kwargs["allocations"] == allocations
    assert before == scope
    assert after["scope_text"] == before["scope_text"]
    assert after["scope_text"].encode("utf-8") == before["scope_text"].encode("utf-8")
    assert after == before
    scope_put.assert_not_awaited()
    assert store[scope_key] == scope
    assert store[profiles_key]["profiles"] == collection["profiles"]
    assert store[profiles_key]["active_profile"] == collection["active_profile"]
    assert store[profiles_key]["allocations"] == allocations


def test_allocation_write_leaves_oracle_scope_get_scope_byte_identical():
    scope_item = {
        "scope_text": (
            "You are the Oracle.\n\n  Keep exact spacing & unicode: "
            "\u00b110pt \u2014 \u2705\n"
        ),
        "in_scope": ["platform", "oracle"],
        "out_of_scope": ["finance"],
        "version": 3,
    }
    get_item, put_item = _store(
        {
            "profiles": {
                "admin": {
                    "name": "admin",
                    "scope_text": scope_item["scope_text"],
                    "in_scope": list(scope_item["in_scope"]),
                    "out_of_scope": list(scope_item["out_of_scope"]),
                }
            },
            "active_profile": "admin",
            "version": 3,
        }
    )
    with (
        patch("oracle_scope.get_item", new=AsyncMock(return_value=scope_item)),
        patch("oracle_scope.put_item", new=AsyncMock()) as scope_put,
        patch("scope_profiles.get_item", new=get_item),
        patch("scope_profiles.put_item", new=put_item),
        patch("scope_profiles.record_allocation_change", new=AsyncMock()),
        patch("scope_profiles.set_scope", new=AsyncMock()) as profile_set_scope,
        patch("oracle_scope.set_scope", new=AsyncMock()) as oracle_set_scope,
    ):
        before = asyncio.run(oracle_scope.get_scope())
        assert asyncio.run(scope_profiles.get_scope()) == before
        asyncio.run(
            scope_profiles.set_allocations(
                {"admin": 25, "vimalmenon": 30, "completeautomate": 45}, actor="admin"
            )
        )
        after = asyncio.run(oracle_scope.get_scope())
        assert asyncio.run(scope_profiles.get_scope()) == after

    assert after["scope_text"].encode("utf-8") == before["scope_text"].encode("utf-8")
    assert after == before
    profile_set_scope.assert_not_awaited()
    oracle_set_scope.assert_not_awaited()
    scope_put.assert_not_awaited()


def test_allocation_write_persists_only_allocations_key_on_profile_item():
    collection = {
        "profiles": {
            "admin": {
                "name": "admin",
                "label": "",
                "scope_text": "Scope text",
                "in_scope": ["a"],
                "out_of_scope": ["b"],
                "business_intent": deepcopy(
                    scope_profiles.DEFAULT_ADMIN_BUSINESS_INTENT
                ),
                "created_at": "",
                "updated_at": "",
                "source_profile_id": None,
                "last_applied_at": None,
                "last_applied_by": None,
                "oracle_query_count": 0,
                "po_pick_count": 0,
            }
        },
        "active_profile": "admin",
        "version": 3,
    }
    allocations = {"admin": 25, "vimalmenon": 30, "completeautomate": 45}
    get_item, put_item = _store(deepcopy(collection))
    with (
        patch("scope_profiles.get_item", new=get_item),
        patch("scope_profiles.put_item", new=put_item),
        patch("scope_profiles.record_allocation_change", new=AsyncMock()) as audit,
        patch("scope_profiles.set_scope", new=AsyncMock()) as profile_set_scope,
        patch("oracle_scope.set_scope", new=AsyncMock()) as oracle_set_scope,
    ):
        asyncio.run(scope_profiles.set_allocations(dict(allocations), actor="admin"))

    put_item.assert_awaited_once()
    kwargs = put_item.await_args.kwargs
    assert set(kwargs) == {
        "profiles",
        "allocations",
        "active_profile",
        "version",
        "updated_at",
        "remits_version",
    }
    assert kwargs["allocations"] == allocations
    assert kwargs["profiles"] == collection["profiles"]
    assert kwargs["active_profile"] == "admin"
    assert kwargs["version"] == 4
    profile_set_scope.assert_not_awaited()
    oracle_set_scope.assert_not_awaited()
    audit.assert_awaited_once()


def test_allocation_write_path_helpers_do_not_reference_oracle_set_scope():
    assert "set_scope(" not in inspect.getsource(scope_profiles.set_allocations)
    for name in ("_load_collection", "_save_collection"):
        if hasattr(scope_profiles, name):
            assert "set_scope(" not in inspect.getsource(getattr(scope_profiles, name))


def test_set_allocations_audits_on_success_only():
    get_item, put_item = _store(
        {"profiles": {"admin": {"name": "admin"}}, "version": 1}
    )
    with (
        patch("scope_profiles.get_item", get_item),
        patch("scope_profiles.put_item", put_item),
        patch("scope_profiles.record_allocation_change", new=AsyncMock()) as audit,
    ):
        asyncio.run(
            scope_profiles.set_allocations(
                {"admin": 25, "vimalmenon": 30, "completeautomate": 45}
            )
        )
        audit.assert_awaited_once()

    get_item, put_item = _store(
        {"profiles": {"admin": {"name": "admin"}}, "version": 1}
    )
    with (
        patch("scope_profiles.get_item", get_item),
        patch("scope_profiles.put_item", put_item),
        patch("scope_profiles.record_allocation_change", new=AsyncMock()) as audit2,
    ):
        with pytest.raises(ValueError):
            asyncio.run(
                scope_profiles.set_allocations(
                    {"admin": 10, "vimalmenon": 10, "completeautomate": 10}
                )
            )
        audit2.assert_not_awaited()


def test_set_allocations_audit_entry_has_old_new_and_actor():
    get_item, put_item = _store(
        {
            "profiles": {"admin": {"name": "admin"}},
            "allocations": {"admin": 20, "vimalmenon": 30, "completeautomate": 50},
            "active_profile": "admin",
            "version": 1,
        }
    )
    allocations = {"admin": 25, "vimalmenon": 30, "completeautomate": 45}
    with (
        patch("scope_profiles.get_item", get_item),
        patch("scope_profiles.put_item", put_item),
        patch("scope_profiles.record_allocation_change", new=AsyncMock()) as audit,
    ):
        asyncio.run(scope_profiles.set_allocations(allocations, actor="elara"))

    audit.assert_awaited_once_with(
        actor="elara",
        old_allocations={"admin": 20, "vimalmenon": 30, "completeautomate": 50},
        new_allocations=allocations,
    )


def test_set_allocations_audit_defaults_actor_to_admin():
    get_item, put_item = _store(
        {
            "profiles": {"admin": {"name": "admin"}},
            "allocations": {"admin": 20, "vimalmenon": 30, "completeautomate": 50},
            "active_profile": "admin",
            "version": 1,
        }
    )
    allocations = {"admin": 25, "vimalmenon": 30, "completeautomate": 45}
    with (
        patch("scope_profiles.get_item", get_item),
        patch("scope_profiles.put_item", put_item),
        patch("scope_profiles.record_allocation_change", new=AsyncMock()) as audit,
    ):
        asyncio.run(scope_profiles.set_allocations(allocations))

    audit.assert_awaited_once_with(
        actor="admin",
        old_allocations={"admin": 20, "vimalmenon": 30, "completeautomate": 50},
        new_allocations=allocations,
    )


def test_record_allocation_change_persists_audit_fields():
    old_allocations = {"admin": 20, "vimalmenon": 30, "completeautomate": 50}
    new_allocations = {"admin": 25, "vimalmenon": 30, "completeautomate": 45}
    with patch("scope_audit.put_item", new=AsyncMock(return_value={})) as put_item:
        asyncio.run(
            scope_audit.record_allocation_change(
                actor="admin",
                old_allocations=old_allocations,
                new_allocations=new_allocations,
            )
        )

    put_item.assert_awaited_once()
    app, event_id = put_item.await_args.args
    assert app == "scope-allocation-audit"
    assert event_id.startswith("alloc-")
    fields = put_item.await_args.kwargs
    assert fields["id"] == event_id
    assert fields["actor"] == "admin"
    assert fields["old_allocations"] == old_allocations
    assert fields["new_allocations"] == new_allocations
    assert isinstance(fields["changed_at"], str) and fields["changed_at"]


def test_list_route_includes_allocations(client, admin_headers):
    with (
        patch("src.main.list_profiles", new=AsyncMock(return_value=[])),
        patch("src.main.get_active_profile", new=AsyncMock(return_value="admin")),
        patch(
            "src.main.get_allocations",
            new=AsyncMock(
                return_value={"admin": 20, "vimalmenon": 30, "completeautomate": 50}
            ),
        ),
    ):
        resp = client.get("/api/v1/oracle/scope/profiles", headers=admin_headers)

    assert resp.status_code == 200
    assert resp.json()["allocations"] == {
        "admin": 20,
        "vimalmenon": 30,
        "completeautomate": 50,
    }


def test_put_allocations_route_200(client, admin_headers):
    allocations = {"admin": 25, "vimalmenon": 30, "completeautomate": 45}
    persisted = {"admin": 26, "vimalmenon": 30, "completeautomate": 44}
    with (
        patch(
            "sophia_routes.get_stored_allocations",
            new=AsyncMock(return_value=None),
        ),
        patch(
            "sophia_routes.set_allocations",
            new=AsyncMock(return_value=persisted),
        ) as setter,
    ):
        resp = client.put(
            "/api/v1/oracle/scope/profiles/allocations",
            json=allocations,
            headers=admin_headers,
        )

    assert resp.status_code == 200
    assert resp.json() == persisted
    setter.assert_awaited_once_with(allocations, actor="admin")


def test_put_allocations_route_400(client, admin_headers):
    with (
        patch(
            "sophia_routes.get_stored_allocations",
            new=AsyncMock(return_value=None),
        ),
        patch(
            "sophia_routes.set_allocations",
            new=AsyncMock(side_effect=ValueError("allocation write rejected")),
        ),
    ):
        resp = client.put(
            "/api/v1/oracle/scope/profiles/allocations",
            json={"admin": 20, "vimalmenon": 30, "completeautomate": 50},
            headers=admin_headers,
        )

    assert resp.status_code == 400


def test_put_allocations_route_validates_and_audits(client, admin_headers):
    get_item, put_item = _store(
        {
            "profiles": {"admin": {"name": "admin"}},
            "active_profile": "admin",
            "version": 1,
        }
    )
    with (
        patch("scope_profiles.get_item", get_item),
        patch("scope_profiles.put_item", put_item),
        patch("scope_profiles.record_allocation_change", new=AsyncMock()) as audit,
    ):
        resp = client.put(
            "/api/v1/oracle/scope/profiles/allocations",
            json={"admin": 25, "vimalmenon": 30, "completeautomate": 45},
            headers=admin_headers,
        )

    assert resp.status_code == 200
    assert resp.json() == {"admin": 25, "vimalmenon": 30, "completeautomate": 45}
    audit.assert_awaited_once()


def test_put_allocations_route_emits_exactly_one_audit_with_actor(
    client, admin_headers
):
    get_item, put_item = _store(
        {
            "profiles": {"admin": {"name": "admin"}},
            "allocations": {"admin": 20, "vimalmenon": 30, "completeautomate": 50},
            "active_profile": "admin",
            "version": 1,
        }
    )
    allocations = {"admin": 25, "vimalmenon": 30, "completeautomate": 45}
    with (
        patch("scope_profiles.get_item", get_item),
        patch("scope_profiles.put_item", put_item),
        patch("scope_profiles.record_allocation_change", new=AsyncMock()) as audit,
    ):
        resp = client.put(
            "/api/v1/oracle/scope/profiles/allocations",
            json=allocations,
            headers=admin_headers,
        )

    assert resp.status_code == 200
    audit.assert_awaited_once()
    assert audit.await_args.kwargs == {
        "actor": "admin",
        "old_allocations": {"admin": 20, "vimalmenon": 30, "completeautomate": 50},
        "new_allocations": allocations,
    }


def test_put_allocations_route_422_without_audit(client, admin_headers):
    get_item, put_item = _store(
        {"profiles": {"admin": {"name": "admin"}}, "version": 1}
    )
    with (
        patch("scope_profiles.get_item", get_item),
        patch("scope_profiles.put_item", put_item),
        patch("scope_profiles.record_allocation_change", new=AsyncMock()) as audit,
    ):
        resp = client.put(
            "/api/v1/oracle/scope/profiles/allocations",
            json={"admin": 20, "vimalmenon": 30, "completeautomate": 49},
            headers=admin_headers,
        )

    assert resp.status_code == 422
    detail = resp.json()["detail"]
    assert detail["schema_version"] == 1
    assert detail["errors"][0]["field"] == "allocations"
    audit.assert_not_awaited()


def test_set_allocations_rejects_min_10_violation():
    get_item, put_item = _store(
        {"profiles": {"admin": {"name": "admin"}}, "version": 1}
    )
    with (
        patch("scope_profiles.get_item", get_item),
        patch("scope_profiles.put_item", put_item),
    ):
        with pytest.raises(ValueError, match="at least 10"):
            asyncio.run(
                scope_profiles.set_allocations(
                    {"admin": 5, "vimalmenon": 45, "completeautomate": 50}
                )
            )

    put_item.assert_not_awaited()


def test_set_allocations_rejects_swing_gt_10():
    get_item, put_item = _store(
        {
            "profiles": {"admin": {"name": "admin"}},
            "allocations": {"admin": 20, "vimalmenon": 30, "completeautomate": 50},
            "active_profile": "admin",
            "version": 1,
        }
    )
    with (
        patch("scope_profiles.get_item", get_item),
        patch("scope_profiles.put_item", put_item),
    ):
        with pytest.raises(ValueError, match="may not change by more than 10 points"):
            asyncio.run(
                scope_profiles.set_allocations(
                    {"admin": 31, "vimalmenon": 30, "completeautomate": 39}
                )
            )

    put_item.assert_not_awaited()


def test_set_allocations_allows_exactly_10_swing():
    get_item, put_item = _store(
        {
            "profiles": {"admin": {"name": "admin"}},
            "allocations": {"admin": 20, "vimalmenon": 30, "completeautomate": 50},
            "active_profile": "admin",
            "version": 1,
        }
    )
    allocations = {"admin": 30, "vimalmenon": 30, "completeautomate": 40}
    with (
        patch("scope_profiles.get_item", get_item),
        patch("scope_profiles.put_item", put_item),
        patch("scope_profiles.record_allocation_change", new=AsyncMock()),
    ):
        result = asyncio.run(scope_profiles.set_allocations(allocations))

    assert result == allocations


def test_set_allocations_allows_exactly_10_percent():
    get_item, put_item = _store(
        {
            "profiles": {"admin": {"name": "admin"}},
            "allocations": {"admin": 20, "vimalmenon": 30, "completeautomate": 50},
            "active_profile": "admin",
            "version": 1,
        }
    )
    allocations = {"admin": 10, "vimalmenon": 40, "completeautomate": 50}
    with (
        patch("scope_profiles.get_item", get_item),
        patch("scope_profiles.put_item", put_item),
        patch("scope_profiles.record_allocation_change", new=AsyncMock()),
    ):
        result = asyncio.run(scope_profiles.set_allocations(allocations))

    assert result == allocations


def test_set_allocations_exempts_swing_on_default_init():
    get_item, put_item = _store(
        {
            "profiles": {"admin": {"name": "admin"}},
            "active_profile": "admin",
            "version": 1,
        }
    )
    allocations = {"admin": 50, "vimalmenon": 20, "completeautomate": 30}
    with (
        patch("scope_profiles.get_item", get_item),
        patch("scope_profiles.put_item", put_item),
        patch("scope_profiles.record_allocation_change", new=AsyncMock()),
    ):
        result = asyncio.run(scope_profiles.set_allocations(allocations))

    assert result == allocations


def test_put_allocations_route_422_on_swing_violation(client, admin_headers):
    get_item, put_item = _store(
        {
            "profiles": {"admin": {"name": "admin"}},
            "allocations": {"admin": 20, "vimalmenon": 30, "completeautomate": 50},
            "active_profile": "admin",
            "version": 1,
        }
    )
    with (
        patch("scope_profiles.get_item", get_item),
        patch("scope_profiles.put_item", put_item),
        patch("scope_profiles.record_allocation_change", new=AsyncMock()) as audit,
    ):
        resp = client.put(
            "/api/v1/oracle/scope/profiles/allocations",
            json={"admin": 31, "vimalmenon": 30, "completeautomate": 39},
            headers=admin_headers,
        )

    assert resp.status_code == 422
    detail = resp.json()["detail"]
    assert detail["errors"][0]["field"] == "admin"
    assert "change by more than 10 points" in detail["errors"][0]["message"]
    audit.assert_not_awaited()


def test_record_profile_usage_increments_oracle_query_count():
    stored = {
        "profiles": {"admin": {"name": "admin"}},
        "active_profile": "admin",
        "version": 1,
    }
    get_item, put_item = _store(stored)
    with (
        patch("scope_profiles.get_item", new=get_item),
        patch("scope_profiles.put_item", new=put_item),
    ):
        result = asyncio.run(
            scope_profiles.record_profile_usage("admin", "oracle_query")
        )

    assert result["oracle_query_count"] == 1
    assert result["po_pick_count"] == 0


def test_record_profile_usage_increments_po_pick_count():
    stored = {
        "profiles": {"admin": {"name": "admin"}},
        "active_profile": "admin",
        "version": 1,
    }
    get_item, put_item = _store(stored)
    with (
        patch("scope_profiles.get_item", new=get_item),
        patch("scope_profiles.put_item", new=put_item),
    ):
        result = asyncio.run(scope_profiles.record_profile_usage("admin", "po_pick"))

    assert result["po_pick_count"] == 1


def test_record_profile_usage_coerces_stored_string_counts():
    stored = {
        "profiles": {
            "admin": {
                "name": "admin",
                "oracle_query_count": "4",
            }
        },
        "active_profile": "admin",
        "version": 1,
    }
    get_item, put_item = _store(stored)
    with (
        patch("scope_profiles.get_item", new=get_item),
        patch("scope_profiles.put_item", new=put_item),
    ):
        result = asyncio.run(
            scope_profiles.record_profile_usage("admin", "oracle_query")
        )

    assert result["oracle_query_count"] == 5


def test_record_profile_usage_missing_profile_returns_empty():
    stored = {
        "profiles": {"admin": {"name": "admin"}},
        "active_profile": "admin",
        "version": 1,
    }
    get_item, put_item = _store(stored)
    with (
        patch("scope_profiles.get_item", new=get_item),
        patch("scope_profiles.put_item", new=put_item),
    ):
        result = asyncio.run(
            scope_profiles.record_profile_usage("nope", "oracle_query")
        )

    assert result == {}


def test_record_profile_usage_unknown_kind_raises():
    with pytest.raises(ValueError, match="unknown usage kind"):
        asyncio.run(scope_profiles.record_profile_usage("admin", "bogus"))


def test_record_profile_usage_fail_soft_when_clio_errors():
    with patch(
        "scope_profiles.get_item",
        new=AsyncMock(side_effect=RuntimeError("clio down")),
    ):
        result = asyncio.run(
            scope_profiles.record_profile_usage("admin", "oracle_query")
        )

    assert result == {}


def test_record_active_profile_usage_increments_active_profile():
    stored = {
        "profiles": {
            "admin": {"name": "admin"},
            "completeautomate": {"name": "completeautomate"},
        },
        "active_profile": "completeautomate",
        "version": 1,
    }
    get_item, put_item = _store(stored)
    with (
        patch("scope_profiles.get_item", new=get_item),
        patch("scope_profiles.put_item", new=put_item),
    ):
        result = asyncio.run(scope_profiles.record_active_profile_usage("po_pick"))

    assert result["po_pick_count"] == 1
    assert put_item.await_args.kwargs["profiles"]["admin"]["po_pick_count"] == 0


def test_activate_profile_stamps_last_applied():
    stored = {
        "profiles": {
            "work": {
                "name": "work",
                "scope_text": "Work scope",
                "in_scope": ["work"],
                "out_of_scope": ["else"],
            }
        },
        "active_profile": "default",
        "version": 1,
    }
    get_item, put_item = _store(stored)
    with (
        patch("scope_profiles.get_item", new=get_item),
        patch("scope_profiles.put_item", new=put_item),
        patch("scope_profiles.get_scope", new=AsyncMock(return_value=_scope())),
        patch("scope_profiles.set_scope", new=AsyncMock(return_value={"version": 4})),
        patch("scope_profiles.requires_activation_confirmation", return_value=False),
    ):
        result = asyncio.run(scope_profiles.activate_profile("work", actor="elara"))

    assert result["profile"]["last_applied_at"]
    assert result["profile"]["last_applied_by"] == "elara"
    stored_profile = put_item.await_args.kwargs["profiles"]["work"]
    assert stored_profile["last_applied_at"]
    assert stored_profile["last_applied_by"] == "elara"
