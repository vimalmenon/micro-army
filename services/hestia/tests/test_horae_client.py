import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from athena_client import UpstreamError
from config import settings
from horae_client import (
    HoraeValidationError,
    dispatch_job,
    get_job,
    list_jobs,
    preview_cron,
    set_enabled,
    update_job,
)


def test_list_jobs_returns_items():
    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = {"items": [{"name": "daily"}]}

    with patch("horae_client.httpx.AsyncClient") as mc:
        mc.return_value.__aenter__.return_value.get = AsyncMock(return_value=resp)
        result = asyncio.run(list_jobs())

    assert result == [{"name": "daily"}]


def test_horae_api_key_is_injected():
    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = {"items": []}

    with (
        patch.object(settings, "horae_api_key", "secret"),
        patch("horae_client.httpx.AsyncClient") as mc,
    ):
        mc.return_value.__aenter__.return_value.get = AsyncMock(return_value=resp)
        asyncio.run(list_jobs())
        get_call = mc.return_value.__aenter__.return_value.get.call_args

    assert get_call.kwargs["headers"]["X-API-Key"] == "secret"


def test_get_job_returns_dict():
    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = {"name": "daily"}

    with patch("horae_client.httpx.AsyncClient") as mc:
        mc.return_value.__aenter__.return_value.get = AsyncMock(return_value=resp)
        result = asyncio.run(get_job("daily"))

    assert result == {"name": "daily"}


def test_get_job_not_found_raises():
    resp = MagicMock()
    resp.status_code = 404

    with patch("horae_client.httpx.AsyncClient") as mc:
        mc.return_value.__aenter__.return_value.get = AsyncMock(return_value=resp)
        with pytest.raises(UpstreamError, match="job missing not found"):
            asyncio.run(get_job("missing"))


def test_preview_cron_forwards_body_and_headers():
    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = {"description": "Every hour", "next_runs": []}

    with patch("horae_client.httpx.AsyncClient") as mc:
        mc.return_value.__aenter__.return_value.post = AsyncMock(return_value=resp)
        result = asyncio.run(preview_cron("0 * * * *", "UTC"))
        post_call = mc.return_value.__aenter__.return_value.post.call_args

    assert result["description"] == "Every hour"
    assert post_call.kwargs["json"] == {"cron_expr": "0 * * * *", "timezone": "UTC"}
    assert "headers" in post_call.kwargs


def test_preview_cron_validation_error():
    resp = MagicMock()
    resp.status_code = 400
    resp.json.return_value = {"detail": "cron expression never fires"}

    with patch("horae_client.httpx.AsyncClient") as mc:
        mc.return_value.__aenter__.return_value.post = AsyncMock(return_value=resp)
        with pytest.raises(HoraeValidationError, match="never fires"):
            asyncio.run(preview_cron("0 0 31 2 *", "UTC"))


def test_preview_cron_upstream_error():
    resp = MagicMock()
    resp.status_code = 500
    resp.text = "failed"

    with patch("horae_client.httpx.AsyncClient") as mc:
        mc.return_value.__aenter__.return_value.post = AsyncMock(return_value=resp)
        with pytest.raises(UpstreamError, match="preview returned 500"):
            asyncio.run(preview_cron("0 * * * *", "UTC"))


def test_update_job_forwards_body_and_returns_job():
    fields = {
        "cron_expr": "0 9 * * *",
        "timezone": "Asia/Hong_Kong",
        "target_type": "http",
        "target": "https://example.com",
        "reporting_medium": "none",
        "reporting_target": None,
        "enabled": True,
    }
    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = {"job": {"name": "daily"}}

    with patch("horae_client.httpx.AsyncClient") as mc:
        mc.return_value.__aenter__.return_value.put = AsyncMock(return_value=resp)
        result = asyncio.run(update_job("daily", fields))
        put_call = mc.return_value.__aenter__.return_value.put.call_args

    assert result == {"name": "daily"}
    assert put_call.kwargs["json"] == fields


def test_update_job_validation_error():
    resp = MagicMock()
    resp.status_code = 400
    resp.json.return_value = {"detail": "cron expression never fires"}

    with patch("horae_client.httpx.AsyncClient") as mc:
        mc.return_value.__aenter__.return_value.put = AsyncMock(return_value=resp)
        with pytest.raises(HoraeValidationError, match="never fires"):
            asyncio.run(update_job("daily", {}))


def test_set_enabled_forwards_enabled():
    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = {"job": {"name": "daily", "enabled": False}}

    with patch("horae_client.httpx.AsyncClient") as mc:
        mc.return_value.__aenter__.return_value.patch = AsyncMock(return_value=resp)
        result = asyncio.run(set_enabled("daily", False))
        patch_call = mc.return_value.__aenter__.return_value.patch.call_args

    assert result == {"name": "daily", "enabled": False}
    assert patch_call.kwargs["json"] == {"enabled": False}


def test_dispatch_job_accepts_success():
    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = {"status": "success"}

    with patch("horae_client.httpx.AsyncClient") as mc:
        mc.return_value.__aenter__.return_value.post = AsyncMock(return_value=resp)
        result = asyncio.run(dispatch_job("daily"))

    assert result == {"status": "success"}


def test_dispatch_job_accepts_unsupported_target():
    resp = MagicMock()
    resp.status_code = 400
    resp.json.return_value = {"status": "error", "error": "unsupported target"}

    with patch("horae_client.httpx.AsyncClient") as mc:
        mc.return_value.__aenter__.return_value.post = AsyncMock(return_value=resp)
        result = asyncio.run(dispatch_job("daily"))

    assert result["status"] == "error"


def test_dispatch_job_not_found_raises():
    resp = MagicMock()
    resp.status_code = 404

    with patch("horae_client.httpx.AsyncClient") as mc:
        mc.return_value.__aenter__.return_value.post = AsyncMock(return_value=resp)
        with pytest.raises(UpstreamError, match="job missing not found"):
            asyncio.run(dispatch_job("missing"))
