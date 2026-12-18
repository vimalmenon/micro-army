import asyncio
import importlib.util
import inspect
import logging
from pathlib import Path
from unittest.mock import AsyncMock

import httpx
import pytest

script_path = (
    Path(__file__).resolve().parents[1] / "scripts" / "backfill_story_structure.py"
)
spec = importlib.util.spec_from_file_location("backfill_story_structure", script_path)
assert spec is not None and spec.loader is not None
backfill_reader = importlib.util.module_from_spec(spec)
spec.loader.exec_module(backfill_reader)


def test_build_story_reader_annotated_and_documented():
    builder = backfill_reader.build_story_reader
    assert inspect.signature(builder).return_annotation is not inspect.Signature.empty
    assert builder.__doc__
    assert callable(builder())


def test_reader_queries_by_app_and_returns_snake_case_story_dicts(monkeypatch):
    story = {
        "app": "story",
        "id": "S-1",
        "acceptance_criteria": "",
        "parent": None,
        "created_at": "2026-01-01T00:00:00+00:00",
    }
    reader = backfill_reader.build_story_reader()
    query = AsyncMock(return_value=[story, {"not": "story"}, "bad"])
    monkeypatch.setattr(backfill_reader, "query_items", query)

    assert asyncio.run(reader()) == [story]
    query.assert_awaited_once_with("story")


def test_reader_gets_single_story_by_app_and_id(monkeypatch):
    story = {"app": "story", "id": "S-2", "acceptance_criteria": "Done"}
    reader = backfill_reader.build_story_reader()
    get = AsyncMock(return_value=story)
    monkeypatch.setattr(backfill_reader, "get_item", get)

    assert asyncio.run(reader("S-2")) == [story]
    get.assert_awaited_once_with("story", "S-2")

    get.return_value = None
    assert asyncio.run(reader("S-2")) == []


def test_reader_catches_query_exception_and_logs_error(monkeypatch, caplog):
    query = AsyncMock(side_effect=RuntimeError("dynamo down"))
    monkeypatch.setattr(backfill_reader, "query_items", query)
    with caplog.at_level(logging.ERROR, logger=backfill_reader.__name__):
        assert asyncio.run(backfill_reader.build_story_reader()()) == []
    assert (
        backfill_reader.__name__,
        logging.ERROR,
        "failed to read Clio stories for app story: dynamo down",
    ) in caplog.record_tuples


def test_reader_catches_get_exception_and_logs_error(monkeypatch, caplog):
    get = AsyncMock(side_effect=RuntimeError("dynamo down"))
    monkeypatch.setattr(backfill_reader, "get_item", get)
    with caplog.at_level(logging.ERROR, logger=backfill_reader.__name__):
        assert asyncio.run(backfill_reader.build_story_reader()("S-1")) == []
    assert (
        backfill_reader.__name__,
        logging.ERROR,
        "failed to read Clio stories for app story: dynamo down",
    ) in caplog.record_tuples


def test_get_item_and_query_items_http_helpers(monkeypatch):
    monkeypatch.setenv("DYNAMO_SVC_URL", "http://dynamo.test")
    client = AsyncMock()
    client.__aenter__.return_value = client
    monkeypatch.setattr(backfill_reader.httpx, "AsyncClient", lambda: client)
    story = {"app": "story", "id": "S-1"}

    client.post.return_value = httpx.Response(200, json={"items": [story, "bad"]})
    assert asyncio.run(backfill_reader.query_items("story")) == [story]
    client.post.assert_awaited_once_with(
        "http://dynamo.test/vimal/query",
        json={
            "key_condition_expression": "app = :app",
            "expression_attr_values": {":app": "story"},
        },
    )
    client.post.return_value = httpx.Response(503)
    with pytest.raises(RuntimeError, match="clio query items returned 503"):
        asyncio.run(backfill_reader.query_items("story"))
    client.post.return_value = httpx.Response(200, json={"items": story})
    assert asyncio.run(backfill_reader.query_items("story")) == []

    client.get.return_value = httpx.Response(200, json={"item": story})
    assert asyncio.run(backfill_reader.get_item("story", "S-1")) == story
    client.get.assert_awaited_once_with(
        "http://dynamo.test/vimal/item/story", params={"id": "S-1"}
    )
    client.get.return_value = httpx.Response(200, json={"item": "bad"})
    assert asyncio.run(backfill_reader.get_item("story", "S-1")) is None
    client.get.return_value = httpx.Response(404)
    assert asyncio.run(backfill_reader.get_item("story", "S-1")) is None
    client.get.return_value = httpx.Response(503)
    with pytest.raises(RuntimeError, match="clio get item returned 503"):
        asyncio.run(backfill_reader.get_item("story", "S-1"))
