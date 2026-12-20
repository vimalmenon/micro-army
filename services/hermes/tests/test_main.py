"""Route and regression tests for the Hermes main module.

The disk hygiene tests cover the disk-hygiene route; the regression tests guard
the pre-existing API surface (`/health`, `/send`, `/send-html`) after the new
disk-hygiene and root-disk routes were added to `src/main.py`.
"""

from __future__ import annotations

import asyncio
import logging
from unittest.mock import AsyncMock, patch

import disk_hygiene
import main
from fastapi.testclient import TestClient
from main import app

client = TestClient(app)


def test_disk_hygiene_route_returns_freed_bytes():
    helper = AsyncMock(return_value=2048)
    with patch.object(main.disk_hygiene, "run_disk_hygiene", helper):
        response = asyncio.run(
            main.disk_hygiene_route(main.DiskHygieneRequest(dry_run=False))
        )

    assert response.freed_bytes == 2048
    assert response.error is None
    helper.assert_awaited_once_with(dry_run=False)


def test_disk_hygiene_route_fails_soft(caplog):
    helper = AsyncMock(side_effect=RuntimeError("cleanup failed"))
    with (
        patch.object(main.disk_hygiene, "run_disk_hygiene", helper),
        caplog.at_level(logging.ERROR, logger=main.__name__),
    ):
        response = asyncio.run(
            main.disk_hygiene_route(main.DiskHygieneRequest(dry_run=False))
        )

    assert response.freed_bytes == 0
    assert response.error == "cleanup failed"
    assert (main.__name__, logging.ERROR, "Disk hygiene failed: cleanup failed") in (
        caplog.record_tuples
    )
    helper.assert_awaited_once_with(dry_run=False)


def test_disk_hygiene_route_defaults_to_live_cleanup_and_maps_dict_result():
    helper = AsyncMock(return_value={"freed_bytes": 99, "error": None})
    with patch.object(main.disk_hygiene, "run_disk_hygiene", helper):
        response = asyncio.run(main.disk_hygiene_route(None))

    assert response.freed_bytes == 99
    assert response.error is None
    helper.assert_awaited_once_with(dry_run=False)


def test_health_route_still_returns_ok_payload():
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "service": "hermes"}


def test_send_route_still_sends_plain_text_and_returns_sent_payload():
    with patch("main.telegram_sender.send", return_value=(True, 42, "")) as mock_send:
        resp = client.post(
            "/send", json={"text": "regression hello", "chat_id": "12345"}
        )

    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "sent"
    assert body["message_id"] == 42
    assert body["chat_id"] == "12345"
    assert isinstance(body["sent_at"], str) and body["sent_at"]
    mock_send.assert_called_once_with(
        text="regression hello", chat_id="12345", parse_mode=None
    )


def test_send_route_still_accepts_parse_mode_and_default_chat():
    with patch("main.telegram_sender.send", return_value=(True, 7, "")) as mock_send:
        resp = client.post(
            "/send",
            json={"text": "hello", "parse_mode": "MarkdownV2"},
        )

    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "sent"
    assert body["message_id"] == 7
    assert isinstance(body["chat_id"], str)
    assert mock_send.call_args.kwargs["parse_mode"] == "MarkdownV2"


def test_send_html_route_still_forces_html_parse_mode_and_returns_sent():
    with patch("main.telegram_sender.send", return_value=(True, 1, "")) as mock_send:
        resp = client.post("/send-html", json={"text": "<b>hi</b>", "chat_id": "999"})

    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "sent"
    assert body["message_id"] == 1
    assert body["chat_id"] == "999"
    assert isinstance(body["sent_at"], str) and body["sent_at"]
    mock_send.assert_called_once_with(
        text="<b>hi</b>", chat_id="999", parse_mode="HTML"
    )


def test_send_route_still_returns_502_when_telegram_send_fails():
    with patch(
        "main.telegram_sender.send", return_value=(False, None, "token missing")
    ):
        resp = client.post("/send", json={"text": "hello"})

    assert resp.status_code == 502
    assert "Telegram send failed: token missing" in resp.json()["detail"]


def test_send_html_route_still_returns_502_when_telegram_send_fails():
    with patch(
        "main.telegram_sender.send", return_value=(False, None, "chat not found")
    ):
        resp = client.post("/send-html", json={"text": "<i>hi</i>"})

    assert resp.status_code == 502
    assert "Telegram send failed: chat not found" in resp.json()["detail"]


def test_send_route_still_validates_empty_text():
    with patch("main.telegram_sender.send") as mock_send:
        resp = client.post("/send", json={"text": ""})

    assert resp.status_code == 422
    mock_send.assert_not_called()


def test_root_disk_check_route_success():
    helper = AsyncMock(return_value={"usage": 81.5, "alert": True})
    with patch.object(disk_hygiene, "check_root_disk", helper):
        response = asyncio.run(
            main.root_disk_check_route(
                main.RootDiskCheckRequest(path="/data", threshold_percent=80)
            )
        )

    assert response.usage == 81.5
    assert response.alert is True
    assert response.error is None
    helper.assert_awaited_once_with(path="/data", threshold_percent=80)


def test_root_disk_check_route_fails_soft(caplog):
    helper = AsyncMock(side_effect=RuntimeError("df failed"))
    with (
        patch.object(disk_hygiene, "check_root_disk", helper),
        caplog.at_level(logging.ERROR, logger=main.__name__),
    ):
        response = asyncio.run(main.root_disk_check_route(None))

    assert response.usage == 0.0
    assert response.alert is False
    assert response.error == "df failed"
    assert (main.__name__, logging.ERROR, "Root disk check failed: df failed") in (
        caplog.record_tuples
    )
