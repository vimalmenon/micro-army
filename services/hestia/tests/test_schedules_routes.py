from unittest.mock import AsyncMock, patch

from athena_client import UpstreamError
from horae_client import HoraeValidationError

JOB = {
    "name": "daily",
    "cron_expr": "0 9 * * *",
    "timezone": "Asia/Hong_Kong",
    "enabled": True,
    "target_type": "http",
    "target": "https://example.com",
    "reporting_medium": "telegram",
    "reporting_target": "123",
}


def test_list_schedules(client, headers):
    with patch(
        "src.main.list_jobs",
        new=AsyncMock(return_value=[JOB]),
    ):
        response = client.get("/api/v1/schedules", headers=headers)

    assert response.status_code == 200
    assert response.json() == {"items": [JOB]}


def test_get_schedule(client, headers):
    with patch(
        "src.main.get_job",
        new=AsyncMock(return_value=JOB),
    ):
        response = client.get("/api/v1/schedules/daily", headers=headers)

    assert response.status_code == 200
    assert response.json() == JOB


def test_update_schedule_forwards_fields(client, headers):
    payload = {
        "cron_expr": "0 10 * * *",
        "timezone": "Asia/Hong_Kong",
        "target_type": "http",
        "target": "https://example.com",
        "reporting_medium": "telegram",
        "reporting_target": "123",
        "enabled": True,
    }
    updated = {**JOB, **payload}

    with patch(
        "src.main.update_job",
        new=AsyncMock(return_value=updated),
    ) as mock_update:
        response = client.put(
            "/api/v1/schedules/daily",
            json=payload,
            headers=headers,
        )

    assert response.status_code == 200
    assert response.json() == {"job": updated}
    mock_update.assert_awaited_once_with("daily", payload)


def test_preview_schedule(client, headers):
    preview = {
        "cron_expr": "0 10 * * *",
        "timezone": "Asia/Hong_Kong",
        "description": "Every day at 10:00",
        "next_runs": ["2026-01-01T10:00:00+08:00"],
    }
    with patch(
        "src.main.preview_cron",
        new=AsyncMock(return_value=preview),
    ) as mock_preview:
        response = client.post(
            "/api/v1/schedules/preview",
            json={"cron_expr": "0 10 * * *", "timezone": "Asia/Hong_Kong"},
            headers=headers,
        )
    assert response.status_code == 200
    assert response.json()["description"] == "Every day at 10:00"
    assert response.json()["next_runs"] == preview["next_runs"]
    mock_preview.assert_awaited_once_with("0 10 * * *", "Asia/Hong_Kong")


def test_preview_schedule_validation_error(client, headers):
    with patch(
        "src.main.preview_cron",
        new=AsyncMock(side_effect=HoraeValidationError("cron expression never fires")),
    ):
        response = client.post(
            "/api/v1/schedules/preview",
            json={"cron_expr": "0 0 31 2 *", "timezone": "UTC"},
            headers=headers,
        )
    assert response.status_code == 400
    assert "never fires" in response.json()["detail"]


def test_preview_schedule_upstream_error(client, headers):
    with patch(
        "src.main.preview_cron",
        new=AsyncMock(side_effect=UpstreamError("horae unavailable")),
    ):
        response = client.post(
            "/api/v1/schedules/preview",
            json={"cron_expr": "0 * * * *", "timezone": "UTC"},
            headers=headers,
        )
    assert response.status_code == 502


def test_update_schedule_validation_error(client, headers):
    with patch(
        "src.main.update_job",
        new=AsyncMock(side_effect=HoraeValidationError("cron expression never fires")),
    ):
        response = client.put(
            "/api/v1/schedules/daily",
            json={
                "cron_expr": "0 0 31 2 *",
                "timezone": "UTC",
                "target_type": "http",
                "target": "https://example.com",
            },
            headers=headers,
        )
    assert response.status_code == 400
    assert "never fires" in response.json()["detail"]


def test_enable_schedule_forwards_enabled(client, headers):
    updated = {**JOB, "enabled": False}

    with patch(
        "src.main.set_enabled",
        new=AsyncMock(return_value=updated),
    ) as mock_set_enabled:
        response = client.patch(
            "/api/v1/schedules/daily",
            json={"enabled": False},
            headers=headers,
        )

    assert response.status_code == 200
    assert response.json() == {"job": updated}
    mock_set_enabled.assert_awaited_once_with("daily", False)


def test_run_schedule(client, headers):
    result = {"job": JOB, "status": "success", "last_run_at": None}

    with patch(
        "src.main.dispatch_job",
        new=AsyncMock(return_value=result),
    ) as mock_dispatch:
        response = client.post(
            "/api/v1/schedules/daily/run",
            headers=headers,
        )

    assert response.status_code == 200
    assert response.json() == result
    mock_dispatch.assert_awaited_once_with("daily")


def test_list_schedule_upstream_error_returns_502(client, headers):
    with patch(
        "src.main.list_jobs",
        new=AsyncMock(side_effect=UpstreamError("horae unavailable")),
    ):
        response = client.get("/api/v1/schedules", headers=headers)

    assert response.status_code == 502


def test_get_schedule_upstream_error_returns_404(client, headers):
    with patch(
        "src.main.get_job",
        new=AsyncMock(side_effect=UpstreamError("job daily not found")),
    ):
        response = client.get("/api/v1/schedules/daily", headers=headers)

    assert response.status_code == 404
