import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock

import httpx
import main
import pytest
import suggestion_trigger
from fastapi import BackgroundTasks
from fastapi.testclient import TestClient
from models import UploadRequest

CAPTURE = {
    "data": "aGVsbG8=",
    "screenshot_id": "abc",
    "url": "https://example.com/page",
}


@pytest.fixture
def hestia(monkeypatch):
    monkeypatch.setattr(suggestion_trigger.settings, "hestia_api_key", " k ")
    monkeypatch.setattr(
        suggestion_trigger.settings, "hestia_svc_url", "http://hestia:8000/"
    )
    client = MagicMock()
    client.__aenter__.return_value = client
    client.post = AsyncMock(return_value=httpx.Response(200))
    factory = Mock(return_value=client)
    monkeypatch.setattr(suggestion_trigger.httpx, "AsyncClient", factory)
    return factory, client.post


def test_trigger_posts_capture_to_hestia(hestia):
    factory, post = hestia
    asyncio.run(suggestion_trigger.trigger_capture_suggestions(" shot1 "))
    factory.assert_called_once_with(timeout=120.0)
    post.assert_awaited_once_with(
        "http://hestia:8000/api/v1/internal/capture-suggestions",
        json={"screenshot_id": "shot1"},
        headers={"X-API-Key": "k"},
    )


@pytest.mark.parametrize(("screenshot_id", "key"), [(" ", "k"), ("shot1", " ")])
def test_trigger_skips_http_without_id_or_key(hestia, monkeypatch, screenshot_id, key):
    factory, _ = hestia
    monkeypatch.setattr(suggestion_trigger.settings, "hestia_api_key", key)
    asyncio.run(suggestion_trigger.trigger_capture_suggestions(screenshot_id))
    factory.assert_not_called()


@pytest.mark.parametrize(
    ("failure", "warning"),
    [
        (httpx.Response(503, text="boom"), "returned 503: boom"),
        (httpx.ConnectError("offline"), "trigger failed for shot1: offline"),
    ],
)
def test_trigger_failures_only_log_warning(hestia, caplog, failure, warning):
    _, post = hestia
    post.side_effect = [failure]
    asyncio.run(suggestion_trigger.trigger_capture_suggestions("shot1"))
    assert warning in caplog.text


@pytest.fixture
def upload_deps(monkeypatch):
    def save(**fields):
        return {**record, **fields, "id": fields.get("screenshot_id", "new")}

    record = {
        "id": "abc",
        "name": "capture.png",
        "scene": "",
        "website": "",
        "created_at": "2026-01-01T00:00:00Z",
        "capture_status": "done",
    }
    deps = SimpleNamespace(
        upload_image=AsyncMock(return_value="screenshots/abc.png"),
        image_url=Mock(return_value="http://atlas/abc.png"),
        update_screenshot=AsyncMock(return_value=record),
        save_screenshot=AsyncMock(side_effect=save),
        trigger_capture_suggestions=AsyncMock(),
    )
    for name, mock in vars(deps).items():
        monkeypatch.setattr(main, name, mock)
    main._attempts.clear()
    yield deps
    main._attempts.clear()


@pytest.fixture
def request_stub():
    return SimpleNamespace(headers={}, client=SimpleNamespace(host="127.0.0.1"))


@pytest.mark.parametrize("fallback", [False, True])
def test_upload_queues_once_after_capture_is_saved(upload_deps, request_stub, fallback):
    if fallback:
        upload_deps.update_screenshot.return_value = {
            "id": "abc",
            "capture_status": "done",
        }
    tasks = BackgroundTasks()
    result = asyncio.run(main.upload(UploadRequest(**CAPTURE), request_stub, tasks))
    assert result.id == "abc"
    assert result.capture_status == "done"
    assert upload_deps.save_screenshot.await_count == int(fallback)
    assert len(tasks.tasks) == 1
    assert tasks.tasks[0].func is main.trigger_capture_suggestions
    assert tasks.tasks[0].args == ("abc",)
    upload_deps.trigger_capture_suggestions.assert_not_awaited()


def test_normal_upload_does_not_queue(upload_deps, request_stub):
    tasks = BackgroundTasks()
    asyncio.run(
        main.upload(
            UploadRequest(data=CAPTURE["data"], url=CAPTURE["url"]), request_stub, tasks
        )
    )
    assert not tasks.tasks
    upload_deps.trigger_capture_suggestions.assert_not_awaited()


def test_direct_upload_fails_soft_if_trigger_raises(upload_deps, request_stub, caplog):
    upload_deps.trigger_capture_suggestions.side_effect = RuntimeError("trigger failed")
    result = asyncio.run(main.upload(UploadRequest(**CAPTURE), request_stub))
    assert result.capture_status == "done"
    upload_deps.trigger_capture_suggestions.assert_awaited_once_with("abc")
    assert "trigger failed" in caplog.text


def test_upload_route_injects_background_tasks(upload_deps, monkeypatch):
    tasks = Mock(wraps=main._queue_capture_suggestions)
    monkeypatch.setattr(main, "_queue_capture_suggestions", tasks)
    with TestClient(main.app) as client:
        response = client.post("/upload", json=CAPTURE)
    assert response.status_code == 200
    assert response.json()["capture_status"] == "done"
    assert isinstance(tasks.call_args.args[0], BackgroundTasks)
    upload_deps.trigger_capture_suggestions.assert_awaited_once_with("abc")
