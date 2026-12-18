import asyncio
from unittest.mock import patch

import pytest
from cluster_schedules import _schedule_from_cronjob, list_cluster_cronjobs


def _cronjob(namespace, name, **spec):
    return {
        "metadata": {"name": name, "namespace": namespace},
        "spec": {"schedule": "0 2 * * *", **spec},
    }


@pytest.mark.parametrize("suspend", [True, False])
def test_schedule_maps_cronjob_fields(suspend):
    cronjob = _cronjob("backups", "homelab-backup", timeZone="UTC", suspend=suspend)
    cronjob["status"] = {"lastScheduleTime": "2026-12-13T02:00:00Z"}

    assert _schedule_from_cronjob(cronjob) == {
        "name": "homelab-backup",
        "namespace": "backups",
        "cron_expr": "0 2 * * *",
        "timezone": "UTC",
        "enabled": not suspend,
        "last_schedule_time": "2026-12-13T02:00:00Z",
    }


def test_schedule_defaults_optional_fields():
    assert _schedule_from_cronjob(_cronjob("arachne", "arachne")) == {
        "name": "arachne",
        "namespace": "arachne",
        "cron_expr": "0 2 * * *",
        "timezone": None,
        "enabled": True,
        "last_schedule_time": None,
    }


def test_list_cluster_cronjobs_without_token():
    with (
        patch("cluster_schedules._build_headers", return_value=None),
        patch("cluster_schedules._fetch_json") as fetch,
    ):
        assert asyncio.run(list_cluster_cronjobs()) == []
    fetch.assert_not_called()


@pytest.mark.parametrize("data", [None, [], {"items": None}])
def test_list_cluster_cronjobs_without_valid_payload(data):
    with (
        patch("cluster_schedules._build_headers", return_value={"Authorization": "x"}),
        patch("cluster_schedules._fetch_json", return_value=data),
    ):
        assert asyncio.run(list_cluster_cronjobs()) == []


def test_list_cluster_cronjobs_skips_malformed_entries_and_sorts():
    data = {
        "items": [
            _cronjob("backups", "k3s-server-backup"),
            None,
            {"metadata": []},
            _cronjob("bad-request-report", "bad-request-report"),
            {"metadata": {"namespace": "backups"}},
            {"metadata": {"name": "no-namespace"}},
            {**_cronjob("backups", "bad-spec"), "spec": []},
            {**_cronjob("backups", "bad-status"), "status": []},
            _cronjob("arachne", "arachne"),
            _cronjob("backups", "homelab-backup"),
        ],
    }
    headers = {"Authorization": "Bearer test"}
    with (
        patch("cluster_schedules._build_headers", return_value=headers),
        patch("cluster_schedules._fetch_json", return_value=data) as fetch,
    ):
        schedules = asyncio.run(list_cluster_cronjobs())

    fetch.assert_called_once_with(
        "https://kubernetes.default.svc/apis/batch/v1/cronjobs", headers
    )
    assert [(item["namespace"], item["name"]) for item in schedules] == [
        ("arachne", "arachne"),
        ("backups", "homelab-backup"),
        ("backups", "k3s-server-backup"),
        ("bad-request-report", "bad-request-report"),
    ]
