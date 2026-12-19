import asyncio
import inspect
import logging
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, patch

import grooming_status_store as store
from grooming_models import GroomingStatus, GroomingStatusResponse
from pydantic import BaseModel

STATUS_PATH = "/api/v1/po/grooming/status"
GROOMING_AT = "2026-01-01T01:00:00+00:00"
SPLIT_AT = "2026-01-01T02:00:00+00:00"


def test_status_model_defaults_and_alias():
    assert GroomingStatus is GroomingStatusResponse
    assert issubclass(GroomingStatusResponse, BaseModel)
    assert GroomingStatusResponse().model_dump() == {
        "promoted": 0,
        "flagged": 0,
        "split": 0,
        "last_grooming_run_at": None,
        "last_split_run_at": None,
        "last_run_at": None,
        "created_at": None,
        "updated_at": None,
    }


def test_build_status_defaults_for_missing_record(monkeypatch):
    get_item = AsyncMock(return_value=None)
    monkeypatch.setattr(store, "get_item", get_item)

    assert asyncio.run(store.build_grooming_status()) == GroomingStatusResponse()
    get_item.assert_awaited_once_with("grooming-status", "latest")


def test_build_status_returns_persisted_counts_and_timestamps(monkeypatch):
    stored = {
        "promoted": "2",
        "flagged": 3,
        "split": "4",
        "last_grooming_run_at": GROOMING_AT,
        "last_split_run_at": SPLIT_AT,
        "last_run_at": "2026-01-01T03:00:00+00:00",
        "created_at": "2026-01-01T00:00:00+00:00",
        "updated_at": "2026-01-01T03:00:00+00:00",
    }
    monkeypatch.setattr(store, "get_item", AsyncMock(return_value=stored))

    assert asyncio.run(store.build_grooming_status()).model_dump() == {
        **stored,
        "promoted": 2,
        "split": 4,
    }


def test_build_status_normalizes_invalid_counts_and_derives_last_run(monkeypatch):
    monkeypatch.setattr(
        store,
        "get_item",
        AsyncMock(
            return_value={
                "promoted": True,
                "flagged": "-3",
                "split": "invalid",
                "last_grooming_run_at": GROOMING_AT,
                "last_split_run_at": SPLIT_AT,
                "last_run_at": "",
                "created_at": 123,
            }
        ),
    )

    assert asyncio.run(store.build_grooming_status()) == GroomingStatusResponse(
        last_grooming_run_at=GROOMING_AT,
        last_split_run_at=SPLIT_AT,
        last_run_at=SPLIT_AT,
    )


def test_build_status_fails_soft_on_clio_read_error(monkeypatch, caplog):
    monkeypatch.setattr(
        store, "get_item", AsyncMock(side_effect=RuntimeError("clio down"))
    )

    with caplog.at_level(logging.ERROR):
        assert asyncio.run(store.build_grooming_status()) == GroomingStatusResponse()
    assert "failed to read grooming status" in caplog.text


def test_write_status_persists_counts_and_iso_timestamps(monkeypatch, caplog):
    monkeypatch.setattr(store, "get_item", AsyncMock(return_value=None))
    put_item = AsyncMock(return_value={})
    monkeypatch.setattr(store, "put_item", put_item)

    with caplog.at_level(logging.INFO):
        record = asyncio.run(
            store.write_grooming_status(promoted=2, flagged=3, split=4)
        )

    assert isinstance(record, GroomingStatusResponse)
    assert record.created_at is not None
    assert record.created_at == record.updated_at
    assert datetime.fromisoformat(record.created_at).utcoffset() == timedelta(0)
    put_item.assert_awaited_once_with(
        "grooming-status",
        "latest",
        promoted=2,
        flagged=3,
        split=4,
        created_at=record.created_at,
        updated_at=record.updated_at,
        last_grooming_run_at=record.updated_at,
        last_split_run_at=record.updated_at,
        last_run_at=record.updated_at,
    )
    assert "wrote grooming status" in caplog.text


def test_write_status_preserves_creation_time_on_update(monkeypatch):
    created_at = "2026-01-01T00:00:00+00:00"
    monkeypatch.setattr(
        store,
        "get_item",
        AsyncMock(return_value={"created_at": created_at, "updated_at": "old"}),
    )
    put_item = AsyncMock(return_value={})
    monkeypatch.setattr(store, "put_item", put_item)

    record = asyncio.run(
        store.write_grooming_status(
            last_grooming_run_at=GROOMING_AT, last_split_run_at=SPLIT_AT
        )
    )

    assert record is not None
    fields = put_item.await_args.kwargs
    assert fields["created_at"] == record.created_at == created_at
    assert fields["updated_at"] == record.updated_at != "old"
    assert fields["last_grooming_run_at"] == GROOMING_AT
    assert fields["last_split_run_at"] == SPLIT_AT


def test_write_status_continues_after_read_error_and_merges_saved_fields(
    monkeypatch, caplog
):
    get_item = AsyncMock(side_effect=RuntimeError("clio read down"))
    monkeypatch.setattr(store, "get_item", get_item)
    monkeypatch.setattr(store, "put_item", AsyncMock(return_value={"flagged": "4"}))

    with caplog.at_level(logging.ERROR):
        record = asyncio.run(store.write_grooming_status(promoted=2))

    get_item.assert_awaited_once_with("grooming-status", "latest")
    assert record is not None
    assert (record.promoted, record.flagged) == (2, 4)
    assert record.created_at == record.updated_at
    assert "failed to read existing grooming status" in caplog.text


def test_write_status_fails_soft_on_clio_write_error(monkeypatch, caplog):
    monkeypatch.setattr(store, "get_item", AsyncMock(return_value=None))
    monkeypatch.setattr(
        store, "put_item", AsyncMock(side_effect=RuntimeError("clio down"))
    )

    with caplog.at_level(logging.ERROR):
        assert asyncio.run(store.write_grooming_status()) is None
    assert "failed to write grooming status" in caplog.text


def test_read_status_delegates_to_builder(monkeypatch):
    record = GroomingStatusResponse(promoted=2)
    build = AsyncMock(return_value=record)
    monkeypatch.setattr(store, "build_grooming_status", build)

    assert asyncio.run(store.read_grooming_status()) is record
    build.assert_awaited_once_with()


def test_status_route_returns_builder_response(client, dev_bypass_active):
    record = GroomingStatusResponse(
        promoted=2,
        flagged=3,
        split=4,
        last_grooming_run_at=GROOMING_AT,
        last_split_run_at=SPLIT_AT,
        last_run_at=SPLIT_AT,
    )
    with patch(
        "src.main.build_grooming_status", new=AsyncMock(return_value=record)
    ) as build:
        response = client.get(STATUS_PATH)

    assert response.status_code == 200
    assert response.json() == record.model_dump()
    build.assert_awaited_once_with()


def test_status_route_registration(app):
    from src.main import require_admin

    [route] = [
        route
        for route in app.routes
        if route.path == STATUS_PATH and route.methods == {"GET"}
    ]
    assert route.response_model is GroomingStatusResponse
    assert inspect.iscoroutinefunction(route.endpoint)
    assert [dependency.dependency for dependency in route.dependencies] == [
        require_admin
    ]


def test_status_route_is_also_served_without_api_prefix(client, dev_bypass_active):
    record = GroomingStatusResponse(promoted=1, flagged=2, split=3)
    with patch(
        "src.main.build_grooming_status", new=AsyncMock(return_value=record)
    ):
        response = client.get("/po/grooming/status")

    assert response.status_code == 200
    assert response.json() == record.model_dump()
