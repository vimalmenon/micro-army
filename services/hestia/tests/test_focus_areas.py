import asyncio
from unittest.mock import AsyncMock

import focus_areas
import pytest
from clio_client import UpstreamError

EMPTY = {"focuses": [], "active": None, "features": {}}
ADMIN = {
    "focuses": ["Admin PWA", "Growth"],
    "active": "Admin PWA",
    "features": {"Admin PWA": "Product Owner", "Growth": "Oracle"},
}


@pytest.fixture
def store(monkeypatch):
    read = AsyncMock(return_value={"profiles": {"admin": ADMIN}})
    put = AsyncMock()
    audit = AsyncMock()
    monkeypatch.setattr(focus_areas, "get_item", read)
    monkeypatch.setattr(focus_areas, "get_item_strict", read)
    monkeypatch.setattr(focus_areas, "put_item", put)
    monkeypatch.setattr(focus_areas, "record_focus_change", audit)
    return read, put, audit


@pytest.mark.parametrize("catalog", [None, ADMIN])
def test_list_legacy_and_missing_catalog(store, catalog):
    read, _, _ = store
    read.return_value = catalog
    expected = catalog or EMPTY

    assert asyncio.run(focus_areas.list_focus_areas()) == {
        **expected,
        "profile": "admin",
        "inherited": True,
        "version": 0,
        "updated_at": None,
        "fallback": expected,
    }


def test_add_first_focus_strips_name_sets_active_and_persists(store):
    read, put, _ = store
    read.return_value = None

    result = asyncio.run(focus_areas.add_focus_area("  Admin PWA  ", "product owner"))

    catalog = {
        "focuses": ["Admin PWA"],
        "active": "Admin PWA",
        "features": {"Admin PWA": "Product Owner"},
    }
    updated_at = result["updated_at"]
    assert updated_at
    assert result == {
        **catalog,
        "profile": "admin",
        "inherited": False,
        "version": 1,
        "updated_at": updated_at,
        "fallback": EMPTY,
    }
    put.assert_awaited_once_with(
        "oracle-focus",
        "areas",
        **EMPTY,
        profiles={
            "admin": {**catalog, "source": "manual", "updated_at": updated_at},
        },
        version=1,
        updated_at=updated_at,
    )


@pytest.mark.parametrize(
    ("operation", "args", "message"),
    [
        (focus_areas.add_focus_area, ("  ",), "Focus name is required"),
        (focus_areas.add_focus_area, ("x" * 81,), "Focus name is too long"),
        (focus_areas.add_focus_area, ("x", "Nope"), "Unknown feature"),
        (focus_areas.add_focus_area, ("admin pwa",), "already exists"),
        (focus_areas.activate_focus_area, (" ",), "Focus name is required"),
        (focus_areas.activate_focus_area, ("Missing",), "does not exist"),
        (focus_areas.set_active_focus_area, (" ",), "Focus name is required"),
        (focus_areas.delete_focus_area, ("Missing",), "does not exist"),
    ],
)
def test_validation_does_not_write(store, operation, args, message):
    _, put, audit = store
    with pytest.raises(ValueError, match=message):
        asyncio.run(operation(*args))
    put.assert_not_awaited()
    audit.assert_not_awaited()


@pytest.mark.parametrize("feature", [None, "seo", " "])
def test_activate_existing_matches_case_and_preserves_or_updates_feature(
    store, feature
):
    _, put, _ = store
    result = asyncio.run(focus_areas.activate_focus_area("growth", feature))
    mapped = {None: "Oracle", "seo": "SEO", " ": None}[feature]

    assert result["active"] == "Growth"
    assert result["focuses"] == ADMIN["focuses"]
    assert result["features"] == {**ADMIN["features"], "Growth": mapped}
    assert put.await_args.kwargs["profiles"]["admin"]["features"] == result["features"]


@pytest.mark.parametrize("name", ["growth", "Content"])
def test_set_activates_existing_or_appends_new_focus(store, name):
    result = asyncio.run(focus_areas.set_active_focus_area(name, "SEO"))
    canonical = "Growth" if name == "growth" else name

    assert result["active"] == canonical
    assert result["focuses"] == (
        ADMIN["focuses"] if name == "growth" else [*ADMIN["focuses"], name]
    )
    assert result["features"][canonical] == "SEO"


@pytest.mark.parametrize("name", ["admin pwa", "growth"])
def test_delete_removes_mapping_and_clears_active_only_if_deleted(store, name):
    result = asyncio.run(focus_areas.delete_focus_area(name))
    deleted_active = name == "admin pwa"
    remaining = "Growth" if deleted_active else "Admin PWA"

    assert result["focuses"] == [remaining]
    assert result["active"] == (None if deleted_active else remaining)
    assert result["features"] == {remaining: ADMIN["features"][remaining]}


def test_clear_own_focus_keeps_catalog(store):
    result = asyncio.run(focus_areas.clear_active_focus())

    assert result["active"] is None
    assert result["focuses"] == ADMIN["focuses"]
    assert result["features"] == ADMIN["features"]


def test_active_area_and_feature_getters(store):
    read, _, _ = store
    assert asyncio.run(focus_areas.get_active_focus_area()) == "Admin PWA"
    assert asyncio.run(focus_areas.get_active_focus_feature()) == "Product Owner"
    assert asyncio.run(focus_areas.get_active_focus_feature("Growth")) == "Oracle"
    assert asyncio.run(focus_areas.get_active_focus_feature("Missing")) is None
    read.return_value = None
    assert asyncio.run(focus_areas.get_active_focus_area()) is None
    assert asyncio.run(focus_areas.get_active_focus_feature()) is None


def test_write_does_not_replace_store_when_read_fails(store):
    read, put, audit = store
    read.side_effect = UpstreamError("Clio is unavailable")

    with pytest.raises(UpstreamError, match="Clio is unavailable"):
        asyncio.run(focus_areas.clear_active_focus())

    put.assert_not_awaited()
    audit.assert_not_awaited()
