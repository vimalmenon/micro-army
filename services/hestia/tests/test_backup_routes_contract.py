import asyncio
from unittest.mock import AsyncMock, patch

import backup_routes
import main


def test_backup_routes_are_documented_in_backup_routes_module():
    paths = {
        (route.path, tuple(sorted(route.methods)))
        for route in backup_routes.router.routes
    }
    assert ("/api/v1/backups", ("GET",)) in paths
    assert ("/api/v1/backups", ("POST",)) in paths
    assert ("/api/v1/backups/{backup_id}/restore", ("POST",)) in paths
    assert ("/api/v1/backups/{backup_id}/download", ("GET",)) in paths
    for handler in (
        backup_routes.list_backups,
        backup_routes.create_backup,
        backup_routes.restore_backup,
        backup_routes.download_backup,
    ):
        assert handler.__doc__


def test_backup_routes_registered_in_main_openapi():
    schema = main.app.openapi()
    for path, method in (
        ("/api/v1/backups", "get"),
        ("/api/v1/backups", "post"),
        ("/api/v1/backups/{backup_id}/restore", "post"),
        ("/api/v1/backups/{backup_id}/download", "get"),
    ):
        assert path in schema["paths"]
        assert method in schema["paths"][path]


def test_list_backups_returns_items_envelope_and_fails_soft(caplog):
    status = {"backups": [{"name": "daily", "status": "success"}]}
    with patch.object(
        backup_routes, "get_backup_status", new=AsyncMock(return_value=status)
    ):
        result = asyncio.run(backup_routes.list_backups())

    assert result == {"items": [{"name": "daily", "status": "success"}], "total": 1}

    with patch.object(
        backup_routes,
        "get_backup_status",
        new=AsyncMock(side_effect=RuntimeError("kube down")),
    ), caplog.at_level("ERROR", logger="backup_routes"):
        failed = asyncio.run(backup_routes.list_backups())

    assert failed["items"] == []
    assert failed["total"] == 0
    assert "kube down" in failed["error"]
    assert any("kube down" in r.getMessage() for r in caplog.records)


def test_create_restore_download_backup_contracts():
    created = asyncio.run(backup_routes.create_backup())
    assert created["id"].startswith("backup-")
    assert created["status"] == "requested"
    assert created["created_at"] == created["updated_at"]

    restored = asyncio.run(backup_routes.restore_backup("backup-1"))
    assert restored["id"] == "backup-1"
    assert restored["status"] == "restore_requested"

    downloaded = asyncio.run(backup_routes.download_backup("backup-1"))
    assert downloaded == {
        "id": "backup-1",
        "name": "backup-1",
        "download_url": "/api/v1/backups/backup-1/download",
    }
