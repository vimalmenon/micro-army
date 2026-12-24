import asyncio
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from fastapi import HTTPException


@pytest.fixture(autouse=True)
def _set_internal_api_key(monkeypatch, headers):
    from config import settings

    monkeypatch.setattr(settings, "api_key", headers["X-API-Key"])


@pytest.mark.parametrize(
    ("method", "path", "handler", "result"),
    [
        ("POST", "/api/v1/digest/generate", "src.main.run_digest", {"text": "digest"}),
        (
            "POST",
            "/api/v1/self-health/check",
            "src.main.check_self_health_and_notify",
            {"healthy": True},
        ),
        (
            "POST",
            "/po/digest",
            "sophia_routes.digest",
            {"next": "n", "improvements": "i", "drift": "d"},
        ),
        (
            "GET",
            "/api/v1/backups/status",
            "src.main.get_backup_status",
            {"backups": []},
        ),
    ],
)
def test_migrated_admin_endpoints(
    client, headers, admin_headers, method, path, handler, result
):
    with patch(handler, new=AsyncMock(return_value=result)) as run:
        assert client.request(method, path).status_code == 401
        run.assert_not_awaited()

        for auth_headers in (headers, admin_headers):
            response = client.request(method, path, headers=auth_headers)
            assert response.status_code == 200
            assert response.json() == result
            run.assert_awaited_once_with()
            run.reset_mock()


def test_weight_check_requires_internal_key(client, headers, admin_headers):
    path = "/api/v1/internal/weight-check"
    result = {"status": "sent"}
    with patch(
        "src.main.send_weight_check_reminder", new=AsyncMock(return_value=result)
    ) as send:
        assert client.post(path).status_code == 401
        assert client.post(path, headers=admin_headers).status_code == 401
        send.assert_not_awaited()

        response = client.post(path, headers=headers)
        assert response.status_code == 200
        assert response.json() == result
        send.assert_awaited_once_with()


@pytest.mark.parametrize(
    ("outcome", "error"),
    [(204, None), (503, "notifications service returned 503"), (None, "connection unavailable")],
)
def test_send_weight_check_reminder(monkeypatch, outcome, error):
    from src.main import send_weight_check_reminder, settings

    monkeypatch.setattr(settings, "notifications_svc_url", "http://notifications:8000/")
    post = AsyncMock(
        return_value=httpx.Response(outcome) if outcome is not None else None,
        side_effect=httpx.ConnectError(error) if outcome is None else None,
    )
    with patch("src.main.httpx.AsyncClient") as client:
        client.return_value.__aenter__.return_value.post = post
        if error is None:
            assert asyncio.run(send_weight_check_reminder()) == {
                "status": "sent",
                "reminder": "weekly-weight-check",
            }
        else:
            with pytest.raises(HTTPException) as exc:
                asyncio.run(send_weight_check_reminder())
            assert exc.value.status_code == 502
            assert exc.value.detail == error

    client.assert_called_once_with(timeout=10.0)
    post.assert_awaited_once_with(
        "http://notifications:8000/notify",
        json={
            "channel": "telegram",
            "template": "⚖️ <b>Weekly weight check reminder</b>\nPlease log this week's weight.",
        },
        headers={},
    )
