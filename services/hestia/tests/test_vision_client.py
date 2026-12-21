import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

import config
from athena_client import UpstreamError
from vision_client import (
    DEFAULT_VISION_PROMPT,
    MAX_TIMEOUT_SECONDS,
    VisionError,
    _model,
    analyze_image,
    analyze_image_bytes,
    analyze_image_safe,
    analyze_screenshot,
    analyze_screenshot_safe,
    settings,
)

DATA_URL = "data:image/png;base64,aW1hZ2U="


def _payload(content):
    return {"choices": [{"message": {"content": content}}]}


@pytest.fixture
def dashscope(monkeypatch):
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)
    monkeypatch.delenv("DASHSCOPE_VISION_TIMEOUT_SECONDS", raising=False)
    monkeypatch.setattr(settings, "dashscope_api_key", "test-key")
    monkeypatch.setattr(settings, "dashscope_vision_model", "qwen3-vl-plus")
    monkeypatch.setattr(settings, "dashscope_base_url", "https://example.test/v1/")
    monkeypatch.setattr(settings, "dashscope_vision_timeout_seconds", 30.0)
    response = MagicMock(status_code=200)
    response.json.return_value = _payload("  Improve contrast. \n")
    with patch("vision_client.httpx.AsyncClient") as client:
        post = AsyncMock(return_value=response)
        client.return_value.__aenter__.return_value.post = post
        yield client, post, response


def test_config_vision_model_default_and_env_override(monkeypatch):
    monkeypatch.delenv("DASHSCOPE_VISION_MODEL", raising=False)
    assert config.Settings().dashscope_vision_model == "qwen3-vl-plus"
    monkeypatch.setenv("DASHSCOPE_VISION_MODEL", "custom-vision")
    assert config.Settings().dashscope_vision_model == "custom-vision"


@pytest.mark.parametrize(
    ("configured", "expected"),
    [
        ("qwen3-vl-plus", "qwen3-vl-plus"),
        ("", "qwen3-vl-plus"),
        ("custom-vision", "custom-vision"),
    ],
)
def test_model_uses_configured_value_or_default(monkeypatch, configured, expected):
    monkeypatch.setattr(settings, "dashscope_vision_model", configured)
    assert _model() == expected


def test_builds_request_and_caps_explicit_timeout(dashscope, monkeypatch):
    client, post, _ = dashscope
    monkeypatch.setenv("DASHSCOPE_VISION_TIMEOUT_SECONDS", "8")
    assert asyncio.run(analyze_image(DATA_URL, "Review", timeout=999)) == "Improve contrast."
    client.assert_called_once_with(timeout=MAX_TIMEOUT_SECONDS)
    post.assert_awaited_once_with(
        "https://example.test/v1/chat/completions",
        json={
            "model": "qwen3-vl-plus",
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "image_url", "image_url": {"url": DATA_URL}},
                        {"type": "text", "text": "Review"},
                    ],
                }
            ],
        },
        headers={"Authorization": "Bearer test-key", "Content-Type": "application/json"},
    )


@pytest.mark.parametrize(("env", "explicit", "expected"), [
    (None, None, 30.0),
    ("17", 0, 17.0),
    ("0.01", None, 0.1),
    ("999", None, MAX_TIMEOUT_SECONDS),
])
def test_timeout_defaults_and_clamps(dashscope, monkeypatch, env, explicit, expected):
    client, _, _ = dashscope
    if env is not None:
        monkeypatch.setenv("DASHSCOPE_VISION_TIMEOUT_SECONDS", env)
    asyncio.run(analyze_image(DATA_URL, timeout=explicit))
    client.assert_called_once_with(timeout=expected)


def test_joins_text_parts(dashscope):
    _, _, response = dashscope
    response.json.return_value = _payload([
        {"type": "text", "text": " Improve contrast. "},
        {"type": "image_url", "text": "Ignore this."},
        {"type": "text", "text": None},
        {"type": "text", "text": "Group actions."},
    ])
    assert asyncio.run(analyze_image(DATA_URL)) == "Improve contrast.\nGroup actions."


def test_missing_api_key_fails_before_http(dashscope, monkeypatch):
    client, _, _ = dashscope
    monkeypatch.setattr(settings, "dashscope_api_key", " ")
    with pytest.raises(VisionError, match="DASHSCOPE_API_KEY is not configured"):
        asyncio.run(analyze_image(DATA_URL))
    client.assert_not_called()


def test_uses_environment_key_and_model_override(dashscope, monkeypatch):
    _, post, _ = dashscope
    monkeypatch.setattr(settings, "dashscope_api_key", "")
    monkeypatch.setenv("DASHSCOPE_API_KEY", "env-test-key")
    asyncio.run(analyze_image(DATA_URL, model="override"))
    assert post.call_args.kwargs["headers"]["Authorization"] == "Bearer env-test-key"
    assert post.call_args.kwargs["json"]["model"] == "override"


@pytest.mark.parametrize("data_url", ["", " ", None])
def test_invalid_image_url_fails_before_http(dashscope, data_url):
    client, _, _ = dashscope
    with pytest.raises(VisionError, match="non-empty string"):
        asyncio.run(analyze_image(data_url))
    client.assert_not_called()


@pytest.mark.parametrize(("error", "message"), [
    (httpx.ReadTimeout("stalled"), "timed out"),
    (httpx.HTTPError("failed using test-key"), "request failed: failed using"),
])
def test_wraps_http_errors_without_exposing_key(dashscope, error, message):
    _, post, _ = dashscope
    post.side_effect = error
    with pytest.raises(VisionError, match=message) as raised:
        asyncio.run(analyze_image(DATA_URL))
    assert "test-key" not in str(raised.value)
    assert raised.value.__cause__ is error


def test_enforces_wall_clock_deadline(dashscope):
    _, post, _ = dashscope

    async def stall(*args, **kwargs):
        await asyncio.sleep(1)
        pytest.fail("POST was not interrupted by the vision timeout")

    post.side_effect = stall
    with pytest.raises(VisionError, match="timed out"):
        asyncio.run(analyze_image(DATA_URL, timeout=0.1))


@pytest.mark.parametrize("status", [500, 429])
def test_rejects_non_200_and_redacts_logs(dashscope, caplog, status):
    _, _, response = dashscope
    response.status_code = status
    response.text = "problem with test-key"
    with pytest.raises(VisionError, match=f"dashscope returned {status}"):
        asyncio.run(analyze_image(DATA_URL))
    assert "problem with [redacted]" in caplog.text
    assert "test-key" not in caplog.text


def test_rejects_invalid_json(dashscope):
    _, _, response = dashscope
    response.json.side_effect = ValueError("not JSON")
    with pytest.raises(VisionError, match="invalid JSON"):
        asyncio.run(analyze_image(DATA_URL))


@pytest.mark.parametrize("payload", [
    {},
    {"choices": []},
    {"choices": [{}]},
    {"choices": [{"message": {}}]},
    _payload(" "),
    _payload([]),
    _payload(42),
])
def test_rejects_malformed_payload(dashscope, payload):
    _, _, response = dashscope
    response.json.return_value = payload
    with pytest.raises(VisionError, match="malformed payload"):
        asyncio.run(analyze_image(DATA_URL))


def test_safe_image_results(dashscope):
    _, post, _ = dashscope
    assert asyncio.run(analyze_image_safe(DATA_URL)) == {
        "ok": True, "insight": "Improve contrast.", "error": None,
    }
    assert asyncio.run(analyze_image_safe("")) == {
        "ok": False, "insight": None, "error": "image URL must be a non-empty string",
    }
    post.side_effect = RuntimeError("unexpected failure")
    assert asyncio.run(analyze_image_safe(DATA_URL)) == {
        "ok": False, "insight": None, "error": "unexpected failure",
    }


def test_bytes_encode_image_with_requested_mime_type():
    with patch("vision_client.analyze_image", new=AsyncMock(return_value="insight")) as analyze:
        result = asyncio.run(analyze_image_bytes(b"image", mime_type="image/jpeg", timeout=5))
    assert result == "insight"
    analyze.assert_awaited_once_with(
        "data:image/jpeg;base64,aW1hZ2U=", DEFAULT_VISION_PROMPT, timeout=5, model=None
    )


@pytest.mark.parametrize("image", [b"", "not bytes"])
def test_rejects_empty_or_non_bytes(image):
    with pytest.raises(VisionError, match="non-empty bytes"):
        asyncio.run(analyze_image_bytes(image))


@pytest.mark.parametrize(("image", "expected_url"), [
    (DATA_URL, DATA_URL),
    ("http://example.test/image", "http://example.test/image"),
    ("https://example.test/image", "https://example.test/image"),
    (b"image", DATA_URL),
    ("screenshot-id", DATA_URL),
])
def test_dispatches_screenshot_inputs(image, expected_url):
    with patch("vision_client.analyze_image", new=AsyncMock(return_value="insight")) as analyze, patch(
        "screenshot_client.get_screenshot_image", new=AsyncMock(return_value=b"image")
    ) as fetch:
        result = asyncio.run(analyze_screenshot(image, "Review", timeout=5, model="override"))
    assert result == "insight"
    analyze.assert_awaited_once_with(expected_url, "Review", timeout=5, model="override")
    if image == "screenshot-id":
        fetch.assert_awaited_once_with(image)
    else:
        fetch.assert_not_called()


def test_wraps_screenshot_upstream_error():
    failure = UpstreamError("not found")
    with patch("screenshot_client.get_screenshot_image", new=AsyncMock(side_effect=failure)):
        with pytest.raises(VisionError, match="could not load screenshot missing: not found") as raised:
            asyncio.run(analyze_screenshot("missing"))
    assert raised.value.__cause__ is failure


def test_safe_screenshot_results(dashscope):
    assert asyncio.run(analyze_screenshot_safe(b"image")) == {
        "ok": True, "insight": "Improve contrast.", "error": None,
    }
    with patch(
        "screenshot_client.get_screenshot_image",
        new=AsyncMock(side_effect=httpx.ConnectError("Argus unavailable")),
    ):
        assert asyncio.run(analyze_screenshot_safe("screenshot-id")) == {
            "ok": False, "insight": None, "error": "Argus unavailable",
        }
