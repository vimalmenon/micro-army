import base64
import json
import sys
from types import ModuleType
from unittest.mock import MagicMock, Mock

import capture
import httpx
import pytest

PNG = b"\x89PNG\r\n\x1a\ndata"
URL = "https://example.com"
ARGUS_URL = "http://argus.microservices.svc.cluster.local:8000"


@pytest.mark.parametrize("url", ["http://example.com", URL])
def test_validate_url_accepts_http_and_https(url):
    assert capture.validate_url(url) == url


@pytest.mark.parametrize(
    "url",
    [
        "",
        " \t",
        "ftp://x",
        "/relative",
        "javascript:alert(1)",
        "https://",
        "http:///x",
        "file:///x",
    ],
)
def test_validate_url_rejects_invalid_urls(url):
    with pytest.raises(ValueError, match="invalid URL"):
        capture.validate_url(url)


@pytest.fixture
def playwright(monkeypatch):
    sync_api = ModuleType("playwright.sync_api")
    sync_api.sync_playwright = MagicMock()
    chromium = sync_api.sync_playwright.return_value.__enter__.return_value.chromium
    browser = chromium.launch.return_value
    page = browser.new_page.return_value
    page.screenshot.return_value = PNG
    monkeypatch.setitem(sys.modules, "playwright", ModuleType("playwright"))
    monkeypatch.setitem(sys.modules, "playwright.sync_api", sync_api)
    return chromium, browser, page


def test_capture_png_default(playwright):
    chromium, browser, page = playwright
    assert capture.capture_png(URL) == PNG
    chromium.launch.assert_called_once_with(
        headless=True, args=["--no-sandbox", "--disable-dev-shm-usage"]
    )
    browser.new_page.assert_called_once_with(viewport={"width": 1440, "height": 900})
    page.goto.assert_called_once_with(URL, wait_until="networkidle", timeout=30000)
    page.screenshot.assert_called_once_with(full_page=True, type="png")
    browser.close.assert_called_once_with()


@pytest.mark.parametrize(
    ("viewport", "width", "height"),
    [("mobile", 375, 812), ("tablet", 768, 1024), ("desktop", 1440, 900)],
)
def test_capture_png_viewport_only(playwright, viewport, width, height):
    _, browser, page = playwright
    capture.capture_png(URL, viewport=viewport, full_page=False, timeout_ms=5000)
    browser.new_page.assert_called_once_with(
        viewport={"width": width, "height": height}
    )
    page.goto.assert_called_once_with(URL, wait_until="networkidle", timeout=5000)
    page.screenshot.assert_called_once_with(full_page=False, type="png")


def test_capture_png_explicit_dimensions_and_invalid_override(playwright):
    _, browser, _ = playwright
    capture.capture_png(URL, viewport="desktop", width=768, height=1024)
    browser.new_page.assert_called_once_with(viewport={"width": 768, "height": 1024})
    assert capture.viewport_dimensions("tablet") == (768, 1024)
    assert capture.viewport_dimensions("500x700") == (500, 700)
    assert capture.viewport_dimensions("unknown") == (1440, 900)
    with pytest.raises(ValueError, match="positive integers"):
        capture.viewport_dimensions("mobile", width=375)
    with pytest.raises(ValueError, match="positive integers"):
        capture.viewport_dimensions("mobile", width=0, height=800)


def test_capture_png_closes_browser_on_navigation_error(playwright):
    _, browser, page = playwright
    page.goto.side_effect = RuntimeError("navigation failed")
    with pytest.raises(RuntimeError, match="navigation failed"):
        capture.capture_png(URL)
    browser.close.assert_called_once_with()
    page.screenshot.assert_not_called()


@pytest.mark.parametrize("result", [b"", "not bytes"])
def test_capture_png_rejects_invalid_screenshot(playwright, result):
    _, browser, page = playwright
    page.screenshot.return_value = result
    with pytest.raises(RuntimeError, match="did not return PNG bytes"):
        capture.capture_png(URL)
    browser.close.assert_called_once_with()


def test_upload_png():
    client = Mock(spec=["post"])
    client.post.return_value = httpx.Response(200, json={"id": "stored"})
    assert capture.upload_png(
        PNG,
        screenshot_id="s1",
        source_url=URL,
        argus_url=f"{ARGUS_URL}/",
        scene="admin",
        website="complete-automate",
        viewport="desktop",
        scope="public",
        client=client,
    ) == {"id": "stored"}
    args, kwargs = client.post.call_args
    payload = kwargs.pop("json")
    assert args == (f"{ARGUS_URL}/upload",)
    assert kwargs == {"timeout": 30.0}
    assert base64.b64decode(payload.pop("data")) == PNG
    assert payload == {
        "name": "s1.png",
        "screenshot_id": "s1",
        "url": URL,
        "scene": "admin",
        "website": "complete-automate",
        "viewport": "desktop",
        "scope": "public",
    }


def test_upload_png_non_200():
    client = Mock()
    client.post.return_value = httpx.Response(503)
    with pytest.raises(RuntimeError, match="argus upload failed: 503"):
        capture.upload_png(
            PNG, screenshot_id="s1", source_url=URL, argus_url=ARGUS_URL, client=client
        )


def test_upload_png_default_client(monkeypatch):
    factory = MagicMock()
    session = factory.return_value.__enter__.return_value
    session.post.return_value = httpx.Response(200, json={"id": "stored"})
    monkeypatch.setattr(capture.httpx, "Client", factory)
    assert capture.upload_png(
        PNG, screenshot_id="s1", source_url=URL, argus_url=ARGUS_URL
    ) == {"id": "stored"}
    factory.assert_called_once_with(timeout=30.0)
    session.post.assert_called_once()
    factory.return_value.__exit__.assert_called_once_with(None, None, None)


def test_main_success(monkeypatch, capsys):
    capture_png = Mock(return_value=PNG)
    upload_png = Mock(return_value={"id": "stored"})
    monkeypatch.setattr(capture, "capture_png", capture_png)
    monkeypatch.setattr(capture, "upload_png", upload_png)
    monkeypatch.setenv("ARGUS_SVC_URL", ARGUS_URL)
    assert (
        capture.main(
            [
                "--url",
                URL,
                "--screenshot-id",
                "s1",
                "--scene",
                "admin",
                "--website",
                "complete-automate",
                "--scope",
                "public",
                "--no-full-page",
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out) == {
        "status": "ok",
        "screenshot_id": "s1",
        "screenshot": {"id": "stored"},
    }
    capture_png.assert_called_once_with(
        URL,
        full_page=False,
        timeout_ms=30000,
        viewport="desktop",
        width=None,
        height=None,
    )
    upload_png.assert_called_once_with(
        PNG,
        screenshot_id="s1",
        source_url=URL,
        argus_url=ARGUS_URL,
        scene="admin",
        website="complete-automate",
        viewport="desktop",
        scope="public",
    )


@pytest.mark.parametrize(
    ("url", "failure", "error"),
    [
        ("ftp://bad", "url", "invalid URL"),
        (URL, "capture", "net::ERR_NAME_NOT_RESOLVED"),
        (URL, "upload", "argus upload failed: 503"),
    ],
)
def test_main_failure(monkeypatch, capsys, url, failure, error):
    capture_png = Mock(return_value=PNG)
    upload_png = Mock()
    if failure == "capture":
        capture_png.side_effect = RuntimeError(error)
    elif failure == "upload":
        upload_png.side_effect = RuntimeError(error)
    monkeypatch.setattr(capture, "capture_png", capture_png)
    monkeypatch.setattr(capture, "upload_png", upload_png)

    assert capture.main(["--url", url, "--screenshot-id", "s1"]) == 1
    streams = capsys.readouterr()
    assert not streams.out
    record = json.loads(streams.err.splitlines()[-1])
    assert record["status"] == "error"
    assert record["screenshot_id"] == "s1"
    assert error in record["error"]
    if failure == "url":
        capture_png.assert_not_called()
    if failure != "upload":
        upload_png.assert_not_called()
    else:
        upload_png.assert_called_once()
