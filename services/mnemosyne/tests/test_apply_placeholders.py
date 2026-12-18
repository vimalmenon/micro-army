import asyncio
from unittest.mock import AsyncMock, patch

import apply
import pytest


def _stories():
    return [
        {
            "app": "story",
            "id": "S-1",
            "identifier": "S-1",
            "title": "Missing criteria",
            "acceptance_criteria": "",
            "parent": "MAIN-1",
            "created_at": "2026-01-01T00:00:00+00:00",
        },
        {
            "app": "story",
            "id": "S-2",
            "identifier": "S-2",
            "title": "Already has placeholder",
            "acceptance_criteria": "",
            "parent": "MAIN-1",
            "created_at": "2026-01-01T00:00:00+00:00",
        },
    ]


def test_apply_skips_put_item_when_placeholder_already_exists():
    stories = [_stories()[0]]
    get_item = AsyncMock(
        return_value={
            "app": "story",
            "id": "S-1",
            "acceptance_criteria": apply.PLACEHOLDER,
        }
    )
    put_item = AsyncMock()

    with (
        patch.object(apply, "get_item", new=get_item),
        patch.object(apply, "put_item", new=put_item),
    ):
        writes = asyncio.run(apply.apply_story_structure(stories))

    assert writes == 0
    get_item.assert_awaited_once_with("story", "S-1")
    put_item.assert_not_awaited()


def test_apply_queries_existing_records_and_returns_actual_write_counter():
    get_item = AsyncMock(
        side_effect=[
            None,
            {"app": "story", "id": "S-2", "acceptance_criteria": apply.PLACEHOLDER},
        ]
    )
    put_item = AsyncMock(return_value={"ok": True})

    with (
        patch.object(apply, "get_item", new=get_item),
        patch.object(apply, "put_item", new=put_item),
    ):
        writes = asyncio.run(apply.apply_story_structure(_stories()))

    assert writes == 1
    assert get_item.await_args_list[0].args == ("story", "S-1")
    assert get_item.await_args_list[1].args == ("story", "S-2")
    put_item.assert_awaited_once()
    written = put_item.await_args.args[0]
    assert written["app"] == "story"
    assert written["id"] == "S-1"
    assert written["acceptance_criteria"] == apply.PLACEHOLDER
    assert written["created_at"] == "2026-01-01T00:00:00+00:00"
    assert written["updated_at"].endswith("+00:00")


def test_apply_returns_full_write_count_for_all_new_placeholders():
    stories = [_stories()[0], {**_stories()[0], "id": "S-3", "identifier": "S-3"}]
    get_item = AsyncMock(return_value=None)
    put_item = AsyncMock(return_value={"ok": True})

    with (
        patch.object(apply, "get_item", new=get_item),
        patch.object(apply, "put_item", new=put_item),
    ):
        writes = asyncio.run(apply.apply_story_structure(stories))

    assert writes == 2
    assert put_item.await_count == 2
    assert get_item.await_count == 2


def test_get_item_uses_app_and_id_key_and_handles_404_and_errors():
    captured = []

    class Response:
        def __init__(self, status_code, payload=None):
            self.status_code = status_code
            self._payload = payload or {}

        def json(self):
            return self._payload

    class FakeClient:
        def __init__(self, response):
            self.response = response

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, params, headers):
            captured.append({"url": url, "params": params})
            return self.response

    item = {"app": "story", "id": "S-1"}
    with patch.object(
        apply.httpx,
        "AsyncClient",
        return_value=FakeClient(Response(200, {"item": item})),
    ):
        assert asyncio.run(apply.get_item("story", "S-1")) == item
    assert captured[0]["url"].endswith("/vimal/item/story")
    assert captured[0]["params"] == {"id": "S-1"}

    with patch.object(
        apply.httpx, "AsyncClient", return_value=FakeClient(Response(404))
    ):
        assert asyncio.run(apply.get_item("story", "missing")) is None

    with patch.object(
        apply.httpx, "AsyncClient", return_value=FakeClient(Response(503))
    ):
        with pytest.raises(RuntimeError, match="clio get item returned 503"):
            asyncio.run(apply.get_item("story", "S-1"))
