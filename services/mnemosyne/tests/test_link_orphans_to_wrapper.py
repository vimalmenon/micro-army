"""Tests for link_orphans_to_wrapper helper in mnemosyne main (COM-3110)."""

from __future__ import annotations

import asyncio
import inspect
import logging
from datetime import datetime, timezone

import main


def _run(coro):
    return asyncio.run(coro)


def test_link_orphans_to_wrapper_is_module_level_typed_and_documented():
    assert inspect.iscoroutinefunction(main.link_orphans_to_wrapper)
    assert main.link_orphans_to_wrapper.__module__ == "main"
    assert main.link_orphans_to_wrapper.__doc__
    signature = inspect.signature(main.link_orphans_to_wrapper)
    assert list(signature.parameters) == ["wrapper_id", "orphan_ids", "store"]
    assert signature.return_annotation is int


def test_links_every_orphan_record_with_wrapper_id_and_updated_at(caplog):
    store = {
        "S-1": {"id": "S-1", "parent": None},
        "S-2": {"id": "S-2", "parent": ""},
    }
    with caplog.at_level(logging.INFO, logger="main"):
        linked = _run(main.link_orphans_to_wrapper("MAIN-1", ["S-1", "S-2"], store))

    assert linked == 2
    for orphan_id in ("S-1", "S-2"):
        record = store[orphan_id]
        assert record["wrapper_id"] == "MAIN-1"
        assert record["parent"] == "MAIN-1"
        assert record["linked_at"] == record["updated_at"]
        parsed = datetime.fromisoformat(record["updated_at"])
        assert parsed.tzinfo is not None
        assert parsed.utcoffset() == timezone.utc.utcoffset(None)
        assert any(
            record_log.name == "main"
            and record_log.levelno == logging.INFO
            and record_log.getMessage()
            == f"linked orphan {orphan_id} to wrapper MAIN-1"
            for record_log in caplog.records
        )


def test_deduplicates_and_skips_blank_and_wrapper_ids(caplog):
    store = {
        "MAIN-1": {"id": "MAIN-1", "main_story": True},
        "S-1": {"id": "S-1"},
    }
    linked = _run(
        main.link_orphans_to_wrapper("MAIN-1", ["S-1", "S-1", " ", "MAIN-1"], store)
    )

    assert linked == 1
    assert "wrapper_id" not in store["MAIN-1"]
    assert store["S-1"]["wrapper_id"] == "MAIN-1"
    assert caplog.text.count("linked orphan S-1 to wrapper MAIN-1") == 1


def test_empty_or_missing_orphan_ids_is_noop(caplog):
    store = {"S-1": {"id": "S-1"}}
    assert _run(main.link_orphans_to_wrapper("MAIN-1", [], store)) == 0
    assert _run(main.link_orphans_to_wrapper("MAIN-1", None, store)) == 0
    assert "wrapper_id" not in store["S-1"]
    assert not any(record.levelno >= logging.ERROR for record in caplog.records)


def test_empty_wrapper_id_logs_error_and_does_not_link(caplog):
    store = {"S-1": {"id": "S-1"}}
    with caplog.at_level(logging.ERROR, logger="main"):
        assert _run(main.link_orphans_to_wrapper("  ", ["S-1"], store)) == 0

    assert "wrapper_id" not in store["S-1"]
    assert any(
        record.levelno == logging.ERROR and "empty wrapper id" in record.getMessage()
        for record in caplog.records
    )


def test_missing_record_logs_error_and_continues_with_other_orphans(caplog):
    store = {"S-1": {"id": "S-1"}}
    with caplog.at_level(logging.ERROR, logger="main"):
        linked = _run(main.link_orphans_to_wrapper("MAIN-1", ["S-1", "S-2"], store))

    assert linked == 1
    assert store["S-1"]["wrapper_id"] == "MAIN-1"
    assert any(
        record.name == "main"
        and record.levelno == logging.ERROR
        and "failed to link orphan S-2 to wrapper MAIN-1" in record.getMessage()
        for record in caplog.records
    )


def test_already_linked_orphans_are_skipped_without_timestamp_change(caplog):
    original = "2026-12-01T00:00:00+00:00"
    store = {
        "S-1": {
            "id": "S-1",
            "parent": "MAIN-1",
            "wrapper_id": "MAIN-1",
            "updated_at": original,
        }
    }
    assert _run(main.link_orphans_to_wrapper("MAIN-1", ["S-1"], store)) == 0
    assert store["S-1"]["updated_at"] == original
    assert not any(record.levelno >= logging.ERROR for record in caplog.records)


def test_client_store_put_item_receives_link_record_and_logs(caplog):
    written = []

    class FakeStore:
        async def put_item(self, record):
            written.append(record)
            return record

    store = FakeStore()
    with caplog.at_level(logging.INFO, logger="main"):
        linked = _run(main.link_orphans_to_wrapper("MAIN-1", ["S-1", "S-2"], store))

    assert linked == 2
    assert [record["id"] for record in written] == ["S-1", "S-2"]
    for record in written:
        assert record["app"] == "story"
        assert record["parent"] == "MAIN-1"
        assert record["wrapper_id"] == "MAIN-1"
        assert datetime.fromisoformat(record["updated_at"]).tzinfo is not None
    assert "linked orphan S-1 to wrapper MAIN-1" in caplog.text
    assert "linked orphan S-2 to wrapper MAIN-1" in caplog.text


def test_store_put_item_failure_is_logged_and_does_not_raise(caplog):
    calls = []

    class FailingStore:
        async def put_item(self, record):
            calls.append(record["id"])
            if record["id"] == "S-1":
                raise RuntimeError("store unavailable")
            return record

    with caplog.at_level(logging.INFO, logger="main"):
        linked = _run(
            main.link_orphans_to_wrapper("MAIN-1", ["S-1", "S-2"], FailingStore())
        )

    assert calls == ["S-1", "S-2"]
    assert linked == 1
    assert any(
        record.name == "main"
        and record.levelno == logging.ERROR
        and "failed to link orphan S-1 to wrapper MAIN-1: store unavailable"
        in record.getMessage()
        for record in caplog.records
    )
    assert any(
        record.levelno == logging.INFO
        and "linked orphan S-2 to wrapper MAIN-1" in record.getMessage()
        for record in caplog.records
    )


def test_store_without_put_item_logs_error_and_never_raises(caplog):
    with caplog.at_level(logging.ERROR, logger="main"):
        linked = _run(main.link_orphans_to_wrapper("MAIN-1", ["S-1"], object()))

    assert linked == 0
    assert any(
        record.levelno == logging.ERROR
        and "does not provide put_item" in record.getMessage()
        for record in caplog.records
    )


def test_malformed_orphan_ids_logs_error_and_returns_zero(caplog):
    class BadIds:
        def __iter__(self):
            raise RuntimeError("bad ids")

    with caplog.at_level(logging.ERROR, logger="main"):
        assert _run(main.link_orphans_to_wrapper("MAIN-1", BadIds(), {})) == 0

    assert any(
        record.levelno == logging.ERROR
        and "failed to link orphans to wrapper MAIN-1: bad ids" in record.getMessage()
        for record in caplog.records
    )
