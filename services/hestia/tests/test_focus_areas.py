import asyncio
from unittest.mock import AsyncMock, patch

import pytest

from focus_areas import activate_focus_area, add_focus_area, list_focus_areas


def test_list_focus_areas_missing_returns_empty():
    with patch("focus_areas.get_item", new=AsyncMock(return_value=None)):
        assert asyncio.run(list_focus_areas()) == {"focuses": [], "active": None}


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
        }


def test_add_focus_area_first_focus_sets_active_and_persists():
    with patch("focus_areas.get_item", new=AsyncMock(return_value=None)), patch(
        "focus_areas.put_item", new=AsyncMock()
    ) as put:
        result = asyncio.run(add_focus_area("  Admin PWA  "))

    assert result == {"focuses": ["Admin PWA"], "active": "Admin PWA"}
    put.assert_awaited_once_with(
        "oracle-focus", "areas", focuses=["Admin PWA"], active="Admin PWA"
    )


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

    assert result == {"focuses": ["Admin", "Growth"], "active": "Growth"}
    put.assert_awaited_once_with(
        "oracle-focus", "areas", focuses=["Admin", "Growth"], active="Growth"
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

    assert result["active"] == "Admin PWA"
    put.assert_awaited_once_with(
        "oracle-focus", "areas", focuses=["Admin PWA"], active="Admin PWA"
    )
