import asyncio
from contextlib import contextmanager
from unittest.mock import AsyncMock, patch

import pytest
import scope_profiles


def _scope():
    return {
        "scope_text": "Current scope\nline",
        "in_scope": ["platform", "shared"],
        "out_of_scope": ["finance"],
        "version": 3,
    }


def _profiles(active_profile="admin"):
    return {
        "profiles": {
            "admin": {
                "name": "admin",
                "label": "Admin",
                "scope_text": "Current scope\nline",
                "in_scope": ["platform", "shared"],
                "out_of_scope": ["finance"],
            },
            "vimalmenon": {
                "name": "vimalmenon",
                "label": "Vimal Menon",
                "scope_text": "Personal scope\nline",
                "in_scope": ["portfolio", "shared"],
                "out_of_scope": ["finance", "admin console"],
            },
            "completeautomate": {
                "name": "completeautomate",
                "label": "Complete Automate",
                "scope_text": "Marketing scope",
                "in_scope": ["marketing"],
                "out_of_scope": ["personal matters"],
            },
        },
        "active_profile": active_profile,
        "version": 1,
    }


def _store(initial):
    holder = {"item": initial}

    async def _get(app, id_):
        return holder["item"]

    async def _put(app, id_, **fields):
        holder["item"] = {"app": app, "id": id_, **fields}
        return holder["item"]

    return AsyncMock(side_effect=_get), AsyncMock(side_effect=_put)


@contextmanager
def _patch_service(stored, set_scope=None):
    get_item, put_item = _store(stored)
    with patch("scope_profiles.get_item", new=get_item), patch(
        "scope_profiles.put_item", new=put_item
    ), patch("scope_profiles.get_scope", new=AsyncMock(return_value=_scope())):
        if set_scope is None:
            yield
        else:
            with patch("scope_profiles.set_scope", new=set_scope):
                yield


def test_preview_profiles_include_confirmation_diff_and_hash():
    with _patch_service(_profiles()):
        previews = {
            name: asyncio.run(scope_profiles.preview_profile_activation(name))
            for name in ("admin", "vimalmenon", "completeautomate")
        }

    assert previews["admin"]["requires_confirmation"] is False
    assert previews["vimalmenon"]["requires_confirmation"] is True
    assert previews["completeautomate"]["requires_confirmation"] is True
    preview = previews["vimalmenon"]
    assert preview["current_version"] == 3
    assert preview["current_scope"]["scope_text"] == _scope()["scope_text"]
    assert preview["proposed_scope"]["in_scope"] == ["portfolio", "shared"]
    assert preview["diff"]["changed"] is True
    assert preview["diff"]["in_scope_added"] == ["portfolio"]
    assert preview["diff"]["in_scope_removed"] == ["platform"]
    assert preview["diff"]["out_of_scope_added"] == ["admin console"]
    assert preview["diff"]["out_of_scope_removed"] == []
    assert "--- current" in preview["diff"]["scope_text_unified"]
    assert preview["diff_hash"]


def test_preview_rejects_missing_or_empty_profiles():
    stored = _profiles()
    stored["profiles"]["empty-text"] = {
        "name": "empty-text",
        "scope_text": " ",
        "in_scope": ["x"],
        "out_of_scope": [],
    }
    stored["profiles"]["empty-in"] = {
        "name": "empty-in",
        "scope_text": "Text",
        "in_scope": [],
        "out_of_scope": [],
    }
    with _patch_service(stored):
        with pytest.raises(ValueError, match="profile missing not found"):
            asyncio.run(scope_profiles.preview_profile_activation("missing"))
        with pytest.raises(ValueError, match="scope_text is empty"):
            asyncio.run(scope_profiles.preview_profile_activation("empty-text"))
        with pytest.raises(ValueError, match="in_scope is empty"):
            asyncio.run(scope_profiles.preview_profile_activation("empty-in"))


def test_non_admin_activation_requires_confirmation_without_persisting():
    set_scope = AsyncMock()
    get_item, put_item = _store(_profiles())
    with patch("scope_profiles.get_item", new=get_item), patch(
        "scope_profiles.put_item", new=put_item
    ), patch("scope_profiles.get_scope", new=AsyncMock(return_value=_scope())), patch(
        "scope_profiles.set_scope", new=set_scope
    ):
        with pytest.raises(scope_profiles.ActivationConfirmationRequired) as raised:
            asyncio.run(scope_profiles.activate_profile("vimalmenon"))

    assert raised.value.preview["profile"] == "vimalmenon"
    assert raised.value.stale is False
    set_scope.assert_not_awaited()
    put_item.assert_not_awaited()


def test_non_admin_activation_with_matching_confirmation_succeeds():
    set_scope = AsyncMock(return_value={"version": 4})
    get_item, put_item = _store(_profiles())
    with patch("scope_profiles.get_item", new=get_item), patch(
        "scope_profiles.put_item", new=put_item
    ), patch("scope_profiles.get_scope", new=AsyncMock(return_value=_scope())), patch(
        "scope_profiles.set_scope", new=set_scope
    ):
        preview = asyncio.run(scope_profiles.preview_profile_activation("vimalmenon"))
        result = asyncio.run(
            scope_profiles.activate_profile(
                "vimalmenon",
                confirmed=True,
                diff_hash=preview["diff_hash"],
            )
        )

    set_scope.assert_awaited_once_with(
        "Personal scope\nline",
        ["portfolio", "shared"],
        ["finance", "admin console"],
        updated_by="activate:vimalmenon",
        validate=False,
    )
    assert result["active_profile"] == "vimalmenon"
    assert result["scope_version"] == 4
    assert put_item.await_count == 1


def test_non_admin_activation_rejects_stale_or_missing_hash():
    set_scope = AsyncMock()
    get_item, put_item = _store(_profiles())
    with patch("scope_profiles.get_item", new=get_item), patch(
        "scope_profiles.put_item", new=put_item
    ), patch("scope_profiles.get_scope", new=AsyncMock(return_value=_scope())), patch(
        "scope_profiles.set_scope", new=set_scope
    ):
        for diff_hash in ("wrong", None):
            with pytest.raises(scope_profiles.ActivationConfirmationRequired) as raised:
                asyncio.run(
                    scope_profiles.activate_profile(
                        "completeautomate", confirmed=True, diff_hash=diff_hash
                    )
                )
            assert raised.value.stale is True

    set_scope.assert_not_awaited()
    put_item.assert_not_awaited()


def test_admin_activation_remains_immediate_without_get_scope():
    set_scope = AsyncMock(return_value={"version": 6})
    get_item, put_item = _store(_profiles(active_profile="vimalmenon"))
    get_scope = AsyncMock(side_effect=AssertionError("admin should not preview"))
    with patch("scope_profiles.get_item", new=get_item), patch(
        "scope_profiles.put_item", new=put_item
    ), patch("scope_profiles.get_scope", new=get_scope), patch(
        "scope_profiles.set_scope", new=set_scope
    ):
        result = asyncio.run(scope_profiles.activate_profile("admin"))

    set_scope.assert_awaited_once()
    get_scope.assert_not_awaited()
    assert result["active_profile"] == "admin"


def test_already_active_non_admin_is_idempotent_without_confirmation():
    get_item, put_item = _store(_profiles(active_profile="vimalmenon"))
    set_scope = AsyncMock()
    with patch("scope_profiles.get_item", new=get_item), patch(
        "scope_profiles.put_item", new=put_item
    ), patch("scope_profiles.get_scope", new=AsyncMock(return_value=_scope())), patch(
        "scope_profiles.set_scope", new=set_scope
    ):
        result = asyncio.run(scope_profiles.activate_profile("vimalmenon"))

    assert result["active_profile"] == "vimalmenon"
    set_scope.assert_not_awaited()
    put_item.assert_not_awaited()


def test_activation_routes_preview_confirmation_and_stale_hash(client, admin_headers):
    stored = _profiles()
    set_scope = AsyncMock(return_value={"version": 4})
    with _patch_service(stored, set_scope=set_scope):
        preview_response = client.get(
            "/api/v1/oracle/scope/profiles/completeautomate/activation-preview",
            headers=admin_headers,
        )
        preview = preview_response.json()
        missing_confirmation = client.post(
            "/api/v1/oracle/scope/profiles/completeautomate/activate",
            headers=admin_headers,
        )
        confirmed = client.post(
            "/api/v1/oracle/scope/profiles/completeautomate/activate",
            headers=admin_headers,
            json={"confirm": True, "diff_hash": preview["diff_hash"]},
        )

    assert preview_response.status_code == 200
    assert preview["requires_confirmation"] is True
    assert preview["diff"]
    assert missing_confirmation.status_code == 409
    assert missing_confirmation.json()["detail"]["confirmation_required"] is True
    assert missing_confirmation.json()["detail"]["stale"] is False
    assert missing_confirmation.json()["detail"]["preview"]["diff_hash"]
    assert confirmed.status_code == 200


def test_activation_route_returns_fresh_preview_for_stale_hash(client, admin_headers):
    stored = _profiles()
    with _patch_service(stored, set_scope=AsyncMock()):
        response = client.post(
            "/api/v1/oracle/scope/profiles/completeautomate/activate",
            headers=admin_headers,
            json={"confirm": True, "diff_hash": "stale"},
        )

    assert response.status_code == 409
    assert response.json()["detail"]["stale"] is True
    assert response.json()["detail"]["preview"]["diff_hash"]


def test_activation_route_admin_remains_bodyless(client, admin_headers):
    result = {
        "active_profile": "admin",
        "scope_version": 4,
        "profile": {
            "name": "admin",
            "label": "Admin",
            "scope_text": "Admin scope",
            "in_scope": ["platform"],
            "out_of_scope": ["finance"],
        },
    }
    with patch("src.main.activate_profile", new=AsyncMock(return_value=result)):
        response = client.post(
            "/api/v1/oracle/scope/profiles/admin/activate",
            headers=admin_headers,
        )

    assert response.status_code == 200
