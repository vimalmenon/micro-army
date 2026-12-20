import asyncio

import main
import pytest
from fastapi import HTTPException


def _dynamo_settings(monkeypatch):
    monkeypatch.setattr(main.settings, "store_backend", "dynamo")
    monkeypatch.setattr(main.settings, "dynamo_table", "vimal")


def test_lifespan_skips_sqlite_init_in_dynamo_mode(monkeypatch):
    _dynamo_settings(monkeypatch)
    called = []
    monkeypatch.setattr(main, "init_db", lambda: called.append(True))

    async def run():
        async with main.lifespan(main.app):
            pass

    asyncio.run(run())
    assert called == []


def test_health_reports_dynamo_counts(monkeypatch):
    _dynamo_settings(monkeypatch)
    (
        monkeypatch.setattr(
            main,
            "get_connection",
            lambda: (_ for _ in ()).throw(AssertionError("sqlite touched")),
        )
        if hasattr(main, "get_connection")
        else None
    )
    import dynamo_store

    monkeypatch.setattr(
        dynamo_store,
        "get_table_counts",
        lambda: {"issues": 10, "comments": 4, "history": 7, "labels": 12},
    )

    response = main.health()

    assert response.status == "ok"
    assert response.sqlite_path == "dynamodb"
    assert response.wal_mode == "dynamo"
    assert response.counts.model_dump() == {
        "issues": 10,
        "comments": 4,
        "history": 7,
        "labels": 12,
    }


def test_health_returns_503_when_dynamo_probe_fails(monkeypatch):
    _dynamo_settings(monkeypatch)
    import dynamo_store

    def fail():
        raise RuntimeError("dynamodb down")

    monkeypatch.setattr(dynamo_store, "get_table_counts", fail)

    with pytest.raises(HTTPException) as exc:
        main.health()

    assert exc.value.status_code == 503
    assert exc.value.detail == "dynamodb health probe failed"


def test_readyz_uses_dynamo_probe_in_dynamo_mode(monkeypatch):
    _dynamo_settings(monkeypatch)
    called = []
    monkeypatch.setattr(main, "_dynamo_readyz_ping", lambda: called.append(True))
    monkeypatch.setattr(
        main,
        "readyz_ping",
        lambda: (_ for _ in ()).throw(AssertionError("sqlite probe used")),
    )

    assert asyncio.run(main.readyz()) == {"status": "ok"}
    assert called == [True]


def test_readyz_returns_503_when_dynamo_probe_errors(monkeypatch):
    _dynamo_settings(monkeypatch)

    def fail():
        raise RuntimeError("table missing")

    monkeypatch.setattr(main, "_dynamo_readyz_ping", fail)

    with pytest.raises(HTTPException) as exc:
        asyncio.run(main.readyz())

    assert exc.value.status_code == 503
    assert exc.value.detail == "dynamodb probe failed"


def test_readyz_returns_503_when_dynamo_probe_times_out(monkeypatch):
    _dynamo_settings(monkeypatch)
    monkeypatch.setattr(main, "_READYZ_TIMEOUT_SECONDS", 0.01)

    def slow():
        import time

        time.sleep(0.2)

    monkeypatch.setattr(main, "_dynamo_readyz_ping", slow)

    with pytest.raises(HTTPException) as exc:
        asyncio.run(main.readyz())

    assert exc.value.status_code == 503
    assert exc.value.detail == "dynamodb probe timed out"
