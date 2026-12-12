"""Tests for step_store.py (Clio-backed workflow step persistence)."""

import asyncio
from unittest.mock import AsyncMock, patch

from sophia_models import WorkflowStep
from step_store import (
    APP_PARTITION,
    create_step,
    delete_step,
    get_step,
    list_steps,
    update_step,
)


class _Resp:
    def __init__(self, status_code, json_data=None, text=""):
        self.status_code = status_code
        self._json = json_data or {}
        self.text = text

    def json(self):
        return self._json


class TestCreateStep:
    def test_creates_step(self):
        mock_post = AsyncMock(return_value=_Resp(200))
        with patch("step_store.httpx.AsyncClient") as cls:
            cls.return_value.__aenter__.return_value.post = mock_post
            item = asyncio.run(
                create_step(
                    "Research",
                    purpose="Find sources",
                    outputs=["sources"],
                    research_only=True,
                    order=2,
                )
            )

        assert item["name"] == "Research"
        assert item["purpose"] == "Find sources"
        assert item["outputs"] == ["sources"]
        assert item["research_only"] is True
        assert item["order"] == 2
        assert item["id"]
        assert item["created_at"] == item["updated_at"]
        assert mock_post.call_args.kwargs["json"]["app"] == APP_PARTITION

    def test_validates_as_workflow_step(self):
        mock_post = AsyncMock(return_value=_Resp(200))
        with patch("step_store.httpx.AsyncClient") as cls:
            cls.return_value.__aenter__.return_value.post = mock_post
            item = asyncio.run(create_step("Research"))

        assert WorkflowStep(**item).outputs == []


class TestGetStep:
    def test_found(self):
        mock_get = AsyncMock(
            return_value=_Resp(200, {"item": {"id": "abc", "name": "Research"}})
        )
        with patch("step_store.httpx.AsyncClient") as cls:
            cls.return_value.__aenter__.return_value.get = mock_get
            item = asyncio.run(get_step("abc"))

        assert item["name"] == "Research"

    def test_not_found(self):
        mock_get = AsyncMock(return_value=_Resp(404))
        with patch("step_store.httpx.AsyncClient") as cls:
            cls.return_value.__aenter__.return_value.get = mock_get
            assert asyncio.run(get_step("nope")) is None


class TestListSteps:
    def test_sorts_by_order_then_name(self):
        items = [
            {"id": "1", "name": "Z", "order": 1},
            {"id": "2", "name": "B", "order": 1},
            {"id": "3", "name": "A", "order": 0},
        ]
        mock_post = AsyncMock(return_value=_Resp(200, {"items": items}))
        with patch("step_store.httpx.AsyncClient") as cls:
            cls.return_value.__aenter__.return_value.post = mock_post
            result = asyncio.run(list_steps())

        assert [item["id"] for item in result] == ["3", "2", "1"]


class TestUpdateStep:
    def test_merges_fields_and_bumps_updated_at(self):
        old_timestamp = "2026-01-01T00:00:00+00:00"
        existing = {
            "app": APP_PARTITION,
            "id": "abc",
            "name": "Research",
            "purpose": "",
            "outputs": [],
            "research_only": False,
            "order": 1,
            "created_at": old_timestamp,
            "updated_at": old_timestamp,
        }
        mock_get = AsyncMock(return_value=_Resp(200, {"item": existing}))
        mock_post = AsyncMock(return_value=_Resp(200))

        with patch("step_store.httpx.AsyncClient") as cls:
            cls.return_value.__aenter__.return_value.get = mock_get
            cls.return_value.__aenter__.return_value.post = mock_post
            item = asyncio.run(update_step("abc", name="Write", order=2))

        assert item["name"] == "Write"
        assert item["purpose"] == ""
        assert item["order"] == 2
        assert item["updated_at"] != old_timestamp
        assert mock_post.call_args.kwargs["json"]["name"] == "Write"


class TestDeleteStep:
    def test_returns_true(self):
        mock_delete = AsyncMock(return_value=_Resp(200))
        with patch("step_store.httpx.AsyncClient") as cls:
            cls.return_value.__aenter__.return_value.delete = mock_delete
            assert asyncio.run(delete_step("abc")) is True

    def test_returns_false_on_not_found(self):
        mock_delete = AsyncMock(return_value=_Resp(404))
        with patch("step_store.httpx.AsyncClient") as cls:
            cls.return_value.__aenter__.return_value.delete = mock_delete
            assert asyncio.run(delete_step("abc")) is False
