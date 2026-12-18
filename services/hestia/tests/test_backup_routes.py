import asyncio
from datetime import datetime
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException

import backup_routes


def test_create_backup_returns_requested_record_and_logs(caplog):
    with caplog.at_level("INFO", logger="backup_routes"):
        created = asyncio.run(backup_routes.create_backup())

    assert created["id"].startswith("backup-")
    assert len(created["id"]) == len("backup-") + 12
    assert created["name"] == created["id"]
    assert created["status"] == "requested"
    assert created["created_at"] == created["updated_at"]
    assert datetime.fromisoformat(created["created_at"]).tzinfo is not None
    assert any(
        f"backup requested: id={created['id']}" in record.getMessage()
        for record in caplog.records
    )


def test_create_backup_generates_unique_ids():
    first = asyncio.run(backup_routes.create_backup())
    second = asyncio.run(backup_routes.create_backup())

    assert first["id"] != second["id"]


def test_list_backups_success_with_asyncmock(caplog):
    backups = [
        {
            "name": "homelab-backup-123",
            "status": "success",
            "created_at": "2026-12-13T02:01:00Z",
        },
        {
            "name": "homelab-backup-124",
            "status": "failed",
            "created_at": "2026-12-14T02:01:00Z",
        },
    ]
    status_mock = AsyncMock(return_value={"healthy": True, "backups": backups})

    with (
        patch.object(backup_routes, "get_backup_status", new=status_mock),
        caplog.at_level("INFO", logger="backup_routes"),
    ):
        result = asyncio.run(backup_routes.list_backups())

    status_mock.assert_awaited_once_with()
    assert result == {"items": backups, "total": 2}
    assert any(
        "backups listed: count=2" in record.getMessage() for record in caplog.records
    )


def test_list_backups_fail_soft_when_upstream_raises(caplog):
    status_mock = AsyncMock(side_effect=RuntimeError("kube api unreachable"))

    with (
        patch.object(backup_routes, "get_backup_status", new=status_mock),
        caplog.at_level("ERROR", logger="backup_routes"),
    ):
        result = asyncio.run(backup_routes.list_backups())

    status_mock.assert_awaited_once_with()
    assert result == {"items": [], "total": 0, "error": "kube api unreachable"}
    assert any(
        record.levelname == "ERROR" and "kube api unreachable" in record.getMessage()
        for record in caplog.records
    )


def test_list_backups_fail_soft_when_upstream_times_out(caplog):
    status_mock = AsyncMock(side_effect=TimeoutError("kube api timeout"))

    with (
        patch.object(backup_routes, "get_backup_status", new=status_mock),
        caplog.at_level("ERROR", logger="backup_routes"),
    ):
        result = asyncio.run(backup_routes.list_backups())

    assert result["items"] == []
    assert result["total"] == 0
    assert "kube api timeout" in result["error"]
    assert any("kube api timeout" in record.getMessage() for record in caplog.records)


def test_list_backups_handles_non_dict_status():
    status_mock = AsyncMock(return_value=["unexpected"])

    with patch.object(backup_routes, "get_backup_status", new=status_mock):
        result = asyncio.run(backup_routes.list_backups())

    assert result == {"items": [], "total": 0}


def test_list_backups_handles_non_list_backups():
    status_mock = AsyncMock(return_value={"backups": "corrupt"})

    with patch.object(backup_routes, "get_backup_status", new=status_mock):
        result = asyncio.run(backup_routes.list_backups())

    assert result == {"items": [], "total": 0}


def test_restore_backup_returns_restore_requested(caplog):
    with caplog.at_level("INFO", logger="backup_routes"):
        restored = asyncio.run(backup_routes.restore_backup("backup-abc123"))

    assert restored["id"] == "backup-abc123"
    assert restored["status"] == "restore_requested"
    assert restored["created_at"] == restored["updated_at"]
    assert datetime.fromisoformat(restored["created_at"]).tzinfo is not None
    assert any(
        "backup restore requested: id=backup-abc123" in record.getMessage()
        for record in caplog.records
    )


def test_download_backup_returns_metadata():
    downloaded = asyncio.run(backup_routes.download_backup("backup-abc123"))

    assert downloaded == {
        "id": "backup-abc123",
        "name": "backup-abc123",
        "download_url": "/api/v1/backups/backup-abc123/download",
    }


def test_download_backup_rejects_blank_id():
    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(backup_routes.download_backup("   "))

    assert exc_info.value.status_code == 404
    assert exc_info.value.detail == "Backup not found"
