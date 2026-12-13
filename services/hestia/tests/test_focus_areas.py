import asyncio
from unittest.mock import AsyncMock, patch

import pytest

from focus_areas import (
    activate_focus_area,
    add_focus_area,
    clear_active_focus,
    delete_focus_area,
    get_active_focus_area,
    get_active_focus_feature,
    list_focus_areas,
    set_active_focus_area,
)


def test_list_focus_areas_missing_returns_empty():
    with patch("focus_areas.get_item", new=AsyncMock(return_value=None)):
        assert asyncio.run(list_focus_areas()) == {
            "focuses": [],
            "active": None,
            "features": {},
        }


def test_list_focus_areas_returns_existing_state():
    with patch(
        "focus_areas.get_item",
        new=AsyncMock(
            return_value={"focuses": ["Admin", "Growth"], "active": "Growth"}
        ),
    ):
        assert asyncio.run(list_focus_areas()) == {
            "focuses": ["Admin", "Growth"],
            "active": "Growth",
            "features": {},
        }


def test_add_focus_area_first_focus_sets_active_and_persists():
    with patch("focus_areas.get_item", new=AsyncMock(return_value=None)), patch(
        "focus_areas.put_item", new=AsyncMock()
    ) as put:
        result = asyncio.run(add_focus_area("  Admin PWA  "))

    assert result == {
        "focuses": ["Admin PWA"],
        "active": "Admin PWA",
        "features": {"Admin PWA": None},
    }
    put.assert_awaited_once_with(
        "oracle-focus",
        "areas",
        focuses=["Admin PWA"],
        active="Admin PWA",
        features={"Admin PWA": None},
    )


def test_add_focus_area_with_feature_persists():
    with patch("focus_areas.get_item", new=AsyncMock(return_value=None)), patch(
        "focus_areas.put_item", new=AsyncMock()
    ) as put:
        result = asyncio.run(add_focus_area("Admin", feature="Product Owner"))

    assert result["features"] == {"Admin": "Product Owner"}
    put.assert_awaited_once_with(
        "oracle-focus",
        "areas",
        focuses=["Admin"],
        active="Admin",
        features={"Admin": "Product Owner"},
    )


def test_add_focus_area_rejects_unknown_feature():
    with pytest.raises(ValueError, match="Unknown feature"):
        asyncio.run(add_focus_area("X", feature="Nope"))


def test_add_focus_area_duplicate_is_case_insensitive():
    with patch(
        "focus_areas.get_item",
        new=AsyncMock(return_value={"focuses": ["Admin PWA"], "active": "Admin PWA"}),
    ):
        with pytest.raises(ValueError, match="Focus 'admin pwa' already exists"):
            asyncio.run(add_focus_area("admin pwa"))


def test_add_focus_area_rejects_empty_name():
    with pytest.raises(ValueError, match="Focus name is required"):
        asyncio.run(add_focus_area("  "))


def test_activate_focus_area_sets_active_and_persists():
    with patch(
        "focus_areas.get_item",
        new=AsyncMock(return_value={"focuses": ["Admin", "Growth"], "active": "Admin"}),
    ), patch("focus_areas.put_item", new=AsyncMock()) as put:
        result = asyncio.run(activate_focus_area("Growth"))

    assert result == {
        "focuses": ["Admin", "Growth"],
        "active": "Growth",
        "features": {},
    }
    put.assert_awaited_once_with(
        "oracle-focus",
        "areas",
        focuses=["Admin", "Growth"],
        active="Growth",
        features={},
    )


def test_activate_focus_area_with_feature_updates_mapping():
    with patch(
        "focus_areas.get_item",
        new=AsyncMock(return_value={"focuses": ["Admin"], "active": "Admin"}),
    ), patch("focus_areas.put_item", new=AsyncMock()) as put:
        result = asyncio.run(activate_focus_area("Admin", feature="Oracle"))

    assert result["features"] == {"Admin": "Oracle"}
    put.assert_awaited_once_with(
        "oracle-focus",
        "areas",
        focuses=["Admin"],
        active="Admin",
        features={"Admin": "Oracle"},
    )


def test_activate_focus_area_unknown_name_raises():
    with patch(
        "focus_areas.get_item",
        new=AsyncMock(return_value={"focuses": ["Admin"], "active": "Admin"}),
    ):
        with pytest.raises(ValueError, match="Focus 'Growth' does not exist"):
            asyncio.run(activate_focus_area("Growth"))


def test_activate_focus_area_matches_case_insensitively():
    with patch(
        "focus_areas.get_item",
        new=AsyncMock(return_value={"focuses": ["Admin PWA"], "active": None}),
    ), patch("focus_areas.put_item", new=AsyncMock()) as put:
        result = asyncio.run(activate_focus_area("admin pwa"))

    assert result == {
        "focuses": ["Admin PWA"],
        "active": "Admin PWA",
        "features": {},
    }
    put.assert_awaited_once_with(
        "oracle-focus",
        "areas",
        focuses=["Admin PWA"],
        active="Admin PWA",
        features={},
    )


def test_get_active_focus_area_returns_active():
    with patch(
        "focus_areas.get_item",
        new=AsyncMock(
            return_value={"focuses": ["Admin", "Growth"], "active": "Growth"}
        ),
    ):
        assert asyncio.run(get_active_focus_area()) == "Growth"


def test_get_active_focus_area_unset_returns_none():
    with patch("focus_areas.get_item", new=AsyncMock(return_value=None)):
        assert asyncio.run(get_active_focus_area()) is None


def test_get_active_focus_feature_returns_explicit():
    with patch(
        "focus_areas.get_item",
        new=AsyncMock(
            return_value={
                "focuses": ["Admin"],
                "active": "Admin",
                "features": {"Admin": "Oracle"},
            }
        ),
    ):
        assert asyncio.run(get_active_focus_feature()) == "Oracle"


def test_get_active_focus_feature_none_when_unset():
    with patch(
        "focus_areas.get_item",
        new=AsyncMock(return_value={"focuses": [], "active": None}),
    ):
        assert asyncio.run(get_active_focus_feature()) is None


def test_get_active_focus_feature_none_when_active_lacks_feature():
    with patch(
        "focus_areas.get_item",
        new=AsyncMock(return_value={"focuses": ["Admin"], "active": "Admin"}),
    ):
        assert asyncio.run(get_active_focus_feature()) is None


def test_set_active_focus_area_new_adds_and_activates():
    with patch(
        "focus_areas.get_item",
        new=AsyncMock(return_value={"focuses": ["Admin"], "active": "Admin"}),
    ), patch("focus_areas.put_item", new=AsyncMock()) as put:
        result = asyncio.run(set_active_focus_area("Growth"))

    assert result == {
        "focuses": ["Admin", "Growth"],
        "active": "Growth",
        "features": {},
    }
    put.assert_awaited_once_with(
        "oracle-focus",
        "areas",
        focuses=["Admin", "Growth"],
        active="Growth",
        features={},
    )


def test_set_active_focus_area_existing_activates():
    with patch(
        "focus_areas.get_item",
        new=AsyncMock(return_value={"focuses": ["Admin", "Growth"], "active": "Admin"}),
    ), patch("focus_areas.put_item", new=AsyncMock()) as put:
        result = asyncio.run(set_active_focus_area("growth"))

    assert result == {
        "focuses": ["Admin", "Growth"],
        "active": "Growth",
        "features": {},
    }
    put.assert_awaited_once_with(
        "oracle-focus",
        "areas",
        focuses=["Admin", "Growth"],
        active="Growth",
        features={},
    )


def test_set_active_focus_area_rejects_empty():
    with pytest.raises(ValueError, match="Focus name is required"):
        asyncio.run(set_active_focus_area("   "))


def test_delete_focus_area_active_sets_active_none():
    with patch(
        "focus_areas.get_item",
        new=AsyncMock(
            return_value={"focuses": ["Admin", "Growth"], "active": "Growth"}
        ),
    ), patch("focus_areas.put_item", new=AsyncMock()) as put:
        result = asyncio.run(delete_focus_area("Growth"))

    assert result == {
        "focuses": ["Admin"],
        "active": None,
        "features": {},
    }
    put.assert_awaited_once_with(
        "oracle-focus",
        "areas",
        focuses=["Admin"],
        active=None,
        features={},
    )


def test_delete_focus_area_non_active_keeps_active():
    with patch(
        "focus_areas.get_item",
        new=AsyncMock(return_value={"focuses": ["Admin", "Growth"], "active": "Admin"}),
    ), patch("focus_areas.put_item", new=AsyncMock()) as put:
        result = asyncio.run(delete_focus_area("growth"))

    assert result == {
        "focuses": ["Admin"],
        "active": "Admin",
        "features": {},
    }
    put.assert_awaited_once_with(
        "oracle-focus",
        "areas",
        focuses=["Admin"],
        active="Admin",
        features={},
    )


def test_delete_focus_area_missing_raises():
    with patch(
        "focus_areas.get_item",
        new=AsyncMock(return_value={"focuses": ["Admin"], "active": "Admin"}),
    ):
        with pytest.raises(ValueError, match="Focus 'Growth' does not exist"):
            asyncio.run(delete_focus_area("Growth"))


def test_clear_active_focus_sets_none():
    with patch(
        "focus_areas.get_item",
        new=AsyncMock(
            return_value={"focuses": ["Admin", "Growth"], "active": "Growth"}
        ),
    ), patch("focus_areas.put_item", new=AsyncMock()) as put:
        result = asyncio.run(clear_active_focus())

    assert result == {
        "focuses": ["Admin", "Growth"],
        "active": None,
        "features": {},
    }
    put.assert_awaited_once_with(
        "oracle-focus",
        "areas",
        focuses=["Admin", "Growth"],
        active=None,
        features={},
    )
