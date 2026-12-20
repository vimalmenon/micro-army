import asyncio
import inspect
import sqlite3
import threading
import time
from contextlib import closing

import main
import pytest
from db import readyz_ping
from fastapi import HTTPException
from fastapi.testclient import TestClient


def test_readyz_ok(client: TestClient):
    response = client.get("/readyz")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_readyz_ping_does_not_initialize_database(sqlite_db_path: str):
    assert readyz_ping(sqlite_db_path) is None

    with closing(sqlite3.connect(sqlite_db_path)) as conn:
        assert conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall() == []
        assert conn.execute("PRAGMA journal_mode").fetchone() == ("delete",)


def test_readyz_runs_probe_on_dedicated_worker(monkeypatch):
    event_loop_thread = threading.current_thread()

    def ping():
        worker = threading.current_thread()
        assert worker is not event_loop_thread
        assert worker.name.startswith("readyz")

    monkeypatch.setattr(main, "readyz_ping", ping)

    assert inspect.iscoroutinefunction(main.readyz)
    assert asyncio.run(main.readyz()) == {"status": "ok"}


def test_readyz_timeout(monkeypatch):
    def slow_ping():
        time.sleep(0.2)

    monkeypatch.setattr(main, "readyz_ping", slow_ping)
    monkeypatch.setattr(main, "_READYZ_TIMEOUT_SECONDS", 0.01)

    with pytest.raises(HTTPException) as exc:
        asyncio.run(main.readyz())

    assert exc.value.status_code == 503
    assert exc.value.detail == "sqlite probe timed out"


def test_readyz_sqlite_error(sqlite_client: TestClient, monkeypatch):
    def locked_ping():
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(main, "readyz_ping", locked_ping)

    response = sqlite_client.get("/readyz")

    assert response.status_code == 503
    assert response.json() == {"detail": "sqlite probe failed"}
