import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import main
import pytest
from fastapi import HTTPException
from models import UploadRequest

URL = "https://example.com/page"
KEY = "images/screenshots/abc123.png"
LINK = "http://atlas/bytes?name=abc123.png"
TAGS = {"scene": "admin", "website": "admin", "viewport": "desktop", "scope": "x"}
DONE = {"s3_key": KEY, "url": LINK, "capture_status": "done", "capture_error": None}
DEADLINE_FAILED_JOB = {
    "status": {
        "failed": 1,
        "conditions": [
            {"type": "Failed", "status": "True", "reason": "DeadlineExceeded"}
        ],
    }
}


def record(**fields):
    return {
        "id": "abc123",
        "name": "original",
        "created_at": "2026-01-01T00:00:00Z",
        "source_url": URL,
        "capture_job": "capture-abc123",
        **TAGS,
        **fields,
    }


@pytest.fixture
def request_stub():
    main._attempts.clear()
    yield SimpleNamespace(headers={}, client=SimpleNamespace(host="127.0.0.1"))
    main._attempts.clear()


@pytest.fixture
def deps(monkeypatch):
    def save(**kwargs):
        fields = {
            "capture_job": None,
            **kwargs,
            "id": kwargs.get("screenshot_id", "new"),
        }
        return record(**fields)

    mocks = SimpleNamespace(
        save_screenshot=AsyncMock(side_effect=save),
        update_screenshot=AsyncMock(return_value=None),
        upload_image=AsyncMock(return_value=KEY),
        image_url=Mock(return_value=LINK),
        create_capture_job=AsyncMock(),
        get_capture_job=AsyncMock(),
        get_screenshot=AsyncMock(),
    )
    for name, mock in vars(mocks).items():
        monkeypatch.setattr(main, name, mock)
    return mocks


def test_url_only_saves_pending_reference_before_creating_job(deps, request_stub):
    async def create(screenshot_id, url, **kwargs):
        deps.save_screenshot.assert_awaited_once()
        assert deps.save_screenshot.await_args.kwargs["screenshot_id"] == screenshot_id

    deps.create_capture_job.side_effect = create
    result = asyncio.run(
        main.upload(UploadRequest(url=f" {URL} ", **TAGS), request_stub)
    )

    assert len(result.id) == 12
    assert result.capture_status == "pending"
    assert result.source_url == URL
    assert result.url is None
    assert result.s3_key is None
    assert result.capture_job == f"capture-{result.id}"
    deps.save_screenshot.assert_awaited_once_with(
        name=result.name,
        screenshot_id=result.id,
        source_url=URL,
        url=None,
        s3_key=None,
        capture_status="pending",
        capture_job=result.capture_job,
        **TAGS,
    )
    deps.create_capture_job.assert_awaited_once_with(result.id, URL, **TAGS)
    deps.update_screenshot.assert_not_awaited()
    deps.upload_image.assert_not_awaited()


@pytest.mark.parametrize("update_mode", ["full", "partial", "failed"])
def test_job_creation_failure_still_returns_reference(deps, request_stub, update_mode):
    error = "k8s unavailable"
    deps.create_capture_job.side_effect = RuntimeError(error)

    async def update(screenshot_id, fields):
        if update_mode == "full":
            return record(id=screenshot_id, **fields)
        if update_mode == "partial":
            return {"id": screenshot_id, **fields}
        return None

    deps.update_screenshot.side_effect = update
    result = asyncio.run(main.upload(UploadRequest(url=URL), request_stub))

    deps.save_screenshot.assert_awaited_once()
    assert result.id == deps.save_screenshot.await_args.kwargs["screenshot_id"]
    assert result.source_url == URL
    assert result.capture_status == "failed"
    assert result.capture_error == error
    deps.update_screenshot.assert_awaited_once_with(
        result.id, {"capture_status": "failed", "capture_error": error}
    )


@pytest.mark.parametrize("url", [None, URL])
def test_image_upload_does_not_create_capture_job(deps, request_stub, url):
    result = asyncio.run(
        main.upload(
            UploadRequest(name="test.png", data="aGVsbG8=", url=url, key="screenshots"),
            request_stub,
        )
    )

    assert result.url == LINK
    assert result.source_url == url
    assert result.capture_status is None
    deps.upload_image.assert_awaited_once_with(
        "aGVsbG8=", "test.png", key="screenshots"
    )
    deps.image_url.assert_called_once_with(KEY, "screenshots")
    deps.save_screenshot.assert_awaited_once_with(
        name="test.png",
        source_url=url,
        url=LINK,
        s3_key=KEY,
        scene="",
        website="",
        viewport="",
        scope="",
    )
    deps.create_capture_job.assert_not_awaited()
    deps.update_screenshot.assert_not_awaited()


@pytest.mark.parametrize("update_mode", ["full", "partial", "failed"])
def test_capture_result_updates_reference_or_upserts_by_id(
    deps, request_stub, update_mode
):
    if update_mode == "full":
        deps.update_screenshot.return_value = record(**DONE)
    elif update_mode == "partial":
        deps.update_screenshot.return_value = {"id": "abc123", **DONE}
    result = asyncio.run(
        main.upload(
            UploadRequest(
                name="abc123.png",
                data="aGVsbG8=",
                url=URL,
                screenshot_id=" abc123 ",
                **TAGS,
            ),
            request_stub,
        )
    )

    assert result.id == "abc123"
    assert result.capture_status == "done"
    assert result.capture_error is None
    assert result.capture_job == "capture-abc123"
    assert result.url == LINK
    assert result.s3_key == KEY
    assert result.source_url == URL
    deps.update_screenshot.assert_awaited_once_with("abc123", DONE)
    deps.create_capture_job.assert_not_awaited()
    if update_mode == "full":
        assert result.name == "original"
        deps.save_screenshot.assert_not_awaited()
    else:
        deps.save_screenshot.assert_awaited_once_with(
            name="abc123.png",
            screenshot_id="abc123",
            source_url=URL,
            url=LINK,
            s3_key=KEY,
            capture_status="done",
            capture_job="capture-abc123",
            **TAGS,
        )


@pytest.mark.parametrize(
    ("job", "metadata", "fields"),
    [
        ({"status": {"active": 1}}, {}, {"capture_status": "running"}),
        (
            {
                "status": {
                    "failed": 1,
                    "conditions": [
                        {
                            "type": "Failed",
                            "status": "True",
                            "message": "BackoffLimitExceeded: bad url",
                        }
                    ],
                }
            },
            {"capture_status": "running"},
            {
                "capture_status": "failed",
                "capture_error": "BackoffLimitExceeded: bad url",
            },
        ),
        (
            DEADLINE_FAILED_JOB,
            {"capture_status": "running", "url": LINK, "s3_key": KEY},
            {"capture_status": "done", "capture_error": None},
        ),
        (
            DEADLINE_FAILED_JOB,
            {},
            {"capture_status": "failed", "capture_error": "DeadlineExceeded"},
        ),
        (
            {"status": {"succeeded": 1}},
            {},
            {
                "capture_status": "failed",
                "capture_error": "capture job completed without uploading an image",
            },
        ),
        (
            {"status": {"succeeded": 1}},
            {"url": LINK, "s3_key": KEY, "capture_error": "stale error"},
            {"capture_status": "done", "capture_error": None},
        ),
        (
            None,
            {},
            {"capture_status": "failed", "capture_error": "capture job not found"},
        ),
        (
            None,
            {"url": LINK, "s3_key": KEY},
            {"capture_status": "done", "capture_error": None},
        ),
    ],
)
def test_get_screenshot_syncs_job_transitions(deps, job, metadata, fields):
    item = record(**{"capture_status": "pending", **metadata})
    deps.get_screenshot.return_value = item
    deps.get_capture_job.return_value = job
    deps.update_screenshot.return_value = {
        k: v for k, v in {**item, **fields}.items() if v is not None
    }

    result = asyncio.run(main.screenshot("abc123"))

    for key, value in fields.items():
        assert getattr(result, key) == value
    deps.get_screenshot.assert_awaited_once_with("abc123")
    deps.get_capture_job.assert_awaited_once_with("abc123")
    deps.update_screenshot.assert_awaited_once_with("abc123", fields)


@pytest.mark.parametrize(
    ("status", "url", "job", "looks_up_job"),
    [
        ("pending", URL, {}, True),
        ("running", URL, {"status": {"active": 1}}, True),
        ("pending", URL, RuntimeError("k8s unavailable"), True),
        ("pending", None, None, False),
        ("done", URL, None, False),
        ("failed", URL, None, False),
        (None, URL, None, False),
    ],
)
def test_get_screenshot_skips_updates_without_transition(
    deps, status, url, job, looks_up_job
):
    deps.get_screenshot.return_value = record(capture_status=status, source_url=url)
    if isinstance(job, Exception):
        deps.get_capture_job.side_effect = job
    else:
        deps.get_capture_job.return_value = job

    result = asyncio.run(main.screenshot("abc123"))

    assert result.capture_status == status
    assert deps.get_capture_job.await_count == int(looks_up_job)
    deps.update_screenshot.assert_not_awaited()


def test_get_missing_screenshot(deps):
    deps.get_screenshot.return_value = None
    with pytest.raises(HTTPException) as exc:
        asyncio.run(main.screenshot("missing"))
    assert exc.value.status_code == 404
    deps.get_capture_job.assert_not_awaited()


@pytest.mark.parametrize("url", [None, " \t "])
def test_upload_requires_image_data_or_nonblank_url(deps, request_stub, url):
    with pytest.raises(HTTPException) as exc:
        asyncio.run(main.upload(UploadRequest(url=url), request_stub))
    assert exc.value.status_code == 400
    deps.save_screenshot.assert_not_awaited()
    deps.create_capture_job.assert_not_awaited()
