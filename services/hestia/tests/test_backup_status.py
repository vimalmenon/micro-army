import asyncio
from unittest.mock import patch

import backup_status as bs
from backup_status import get_backup_status


def _payloads():
    cronjobs = {
        "items": [
            {
                "metadata": {"name": "homelab-backup"},
                "spec": {"schedule": "0 2 * * *"},
                "status": {
                    "lastScheduleTime": "2026-12-13T02:00:00Z",
                    "lastSuccessfulTime": "2026-12-13T02:01:00Z",
                },
            },
            {
                "metadata": {"name": "homelab-backup-check"},
                "spec": {"schedule": "30 2 * * *"},
            },
        ]
    }
    jobs = {
        "items": [
            {
                "metadata": {
                    "name": "homelab-backup-123",
                    "creationTimestamp": "2026-12-13T02:01:00Z",
                    "ownerReferences": [{"kind": "CronJob", "name": "homelab-backup"}],
                },
                "status": {"succeeded": 1, "failed": 0},
            },
            {
                "metadata": {
                    "name": "homelab-backup-check-123",
                    "creationTimestamp": "2026-12-13T02:31:00Z",
                    "ownerReferences": [
                        {"kind": "CronJob", "name": "homelab-backup-check"}
                    ],
                },
                "status": {"succeeded": 1, "failed": 0},
            },
        ]
    }
    return cronjobs, jobs


def test_get_backup_status_not_in_cluster():
    with patch("backup_status._build_headers", return_value=None):
        result = asyncio.run(get_backup_status())

    assert result["healthy"] is False
    assert result["backups"] == []


def test_get_backup_status_success():
    cronjobs, jobs = _payloads()

    def fake_fetch(url, headers):
        return cronjobs if url == bs.CRONJOBS_API else jobs

    with (
        patch(
            "backup_status._build_headers",
            return_value={"Authorization": "Bearer x"},
        ),
        patch("backup_status._fetch_json", side_effect=fake_fetch),
    ):
        result = asyncio.run(get_backup_status())

    backup = next(
        item for item in result["backups"] if item["name"] == "homelab-backup"
    )
    assert backup["status"] == "success"
    assert backup["healthy"] is True
    assert result["restore_status"] == "verified"
    assert result["healthy"] is True
    assert result["alerts"] == []


def test_get_backup_status_failed_job_alerts():
    cronjobs, _ = _payloads()
    jobs = {
        "items": [
            {
                "metadata": {
                    "name": "homelab-backup-123",
                    "creationTimestamp": "2026-12-13T02:01:00Z",
                    "ownerReferences": [{"kind": "CronJob", "name": "homelab-backup"}],
                },
                "status": {"succeeded": 0, "failed": 1},
            }
        ]
    }

    def fake_fetch(url, headers):
        return cronjobs if url == bs.CRONJOBS_API else jobs

    with (
        patch(
            "backup_status._build_headers",
            return_value={"Authorization": "Bearer x"},
        ),
        patch("backup_status._fetch_json", side_effect=fake_fetch),
    ):
        result = asyncio.run(get_backup_status())

    backup = next(
        item for item in result["backups"] if item["name"] == "homelab-backup"
    )
    assert backup["status"] == "failed"
    assert backup["healthy"] is False
    assert any(alert["name"] == "homelab-backup" for alert in result["alerts"])


def test_get_backup_status_kubernetes_unreachable():
    with (
        patch(
            "backup_status._build_headers",
            return_value={"Authorization": "Bearer x"},
        ),
        patch("backup_status._fetch_json", return_value=None),
    ):
        result = asyncio.run(get_backup_status())

    assert result["healthy"] is False
    assert result["backups"] == []
    assert result["restore_status"] == "unverified"
    assert result["alerts"] == [
        {"name": "hestia", "message": "Kubernetes API unreachable"}
    ]


def test_get_backup_status_restore_check_never_run():
    cronjobs, _ = _payloads()
    jobs = {
        "items": [
            {
                "metadata": {
                    "name": "homelab-backup-123",
                    "creationTimestamp": "2026-12-13T02:01:00Z",
                    "ownerReferences": [{"kind": "CronJob", "name": "homelab-backup"}],
                },
                "status": {"succeeded": 1, "failed": 0},
            }
        ]
    }

    def fake_fetch(url, headers):
        return cronjobs if url == bs.CRONJOBS_API else jobs

    with (
        patch(
            "backup_status._build_headers",
            return_value={"Authorization": "Bearer x"},
        ),
        patch("backup_status._fetch_json", side_effect=fake_fetch),
    ):
        result = asyncio.run(get_backup_status())

    assert result["restore_status"] == "unverified"
