import logging
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

import main

client = TestClient(main.app)


def test_disk_hygiene_route_triggers_helper_and_returns_freed_bytes():
    helper = AsyncMock(return_value=4096)
    with patch.object(main.disk_hygiene, "run_disk_hygiene", helper):
        resp = client.post("/disk-hygiene", json={"dry_run": False})

    assert resp.status_code == 200
    assert resp.json() == {"freed_bytes": 4096, "error": None}
    helper.assert_awaited_once_with(dry_run=False)


def test_disk_hygiene_route_accepts_default_body_and_dry_run():
    helper = AsyncMock(return_value=0)
    with patch.object(main.disk_hygiene, "run_disk_hygiene", helper):
        resp = client.post("/disk-hygiene", json={"dry_run": True})
    assert resp.status_code == 200
    assert resp.json()["freed_bytes"] == 0
    helper.assert_awaited_once_with(dry_run=True)

    helper2 = AsyncMock(return_value=10)
    with patch.object(main, "run_disk_hygiene", helper2):
        resp = client.post("/disk/hygiene")
    assert resp.status_code == 200
    assert resp.json()["freed_bytes"] == 10
    helper2.assert_awaited_once_with(dry_run=False)


def test_disk_hygiene_route_fails_soft_on_helper_exception(caplog):
    helper = AsyncMock(side_effect=RuntimeError("cleanup failed"))
    with (
        patch.object(main.disk_hygiene, "run_disk_hygiene", helper),
        caplog.at_level(logging.ERROR, logger=main.__name__),
    ):
        resp = client.post("/disk-hygiene", json={"dry_run": False})

    assert resp.status_code == 200
    assert resp.json() == {"freed_bytes": 0, "error": "cleanup failed"}
    assert any(
        record.levelno == logging.ERROR and "cleanup failed" in record.getMessage()
        for record in caplog.records
    )


def test_disk_hygiene_route_alias_and_dict_result():
    helper = AsyncMock(return_value={"freed_bytes": 99, "error": None})
    with patch.object(main.disk_hygiene, "run_disk_hygiene", helper):
        resp = client.post("/disk/cleanup", json={})
    assert resp.status_code == 200
    assert resp.json() == {"freed_bytes": 99, "error": None}
