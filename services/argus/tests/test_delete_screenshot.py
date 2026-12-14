import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

from atlas_client import delete_image
from store import delete_screenshot


def test_delete_screenshot_returns_false_when_missing():
    resp = MagicMock()
    resp.status_code = 404

    with patch("store.httpx.AsyncClient") as mc:
        mc.return_value.__aenter__.return_value.get = AsyncMock(return_value=resp)
        assert asyncio.run(delete_screenshot("missing")) is False


def test_delete_screenshot_deletes_record_and_image():
    get_resp = MagicMock()
    get_resp.status_code = 200
    get_resp.json.return_value = {
        "item": {
            "id": "abc",
            "name": "x.png",
            "s3_key": "images/x.png",
            "url": "http://atlas/bytes?name=x.png",
        }
    }
    delete_resp = MagicMock()
    delete_resp.status_code = 200

    with (
        patch("store.httpx.AsyncClient") as mc,
        patch("store.delete_image", new_callable=AsyncMock) as mock_delete_image,
    ):
        client = mc.return_value.__aenter__.return_value
        client.get = AsyncMock(return_value=get_resp)
        client.delete = AsyncMock(return_value=delete_resp)

        assert asyncio.run(delete_screenshot("abc")) is True

    assert client.delete.call_args.kwargs["params"] == {"id": "abc"}
    mock_delete_image.assert_awaited_once_with("images/x.png")


def test_delete_screenshot_skips_image_without_s3_key():
    get_resp = MagicMock()
    get_resp.status_code = 200
    get_resp.json.return_value = {
        "item": {
            "id": "abc",
            "name": "x.png",
            "s3_key": None,
        }
    }
    delete_resp = MagicMock()
    delete_resp.status_code = 200

    with (
        patch("store.httpx.AsyncClient") as mc,
        patch("store.delete_image", new_callable=AsyncMock) as mock_delete_image,
    ):
        client = mc.return_value.__aenter__.return_value
        client.get = AsyncMock(return_value=get_resp)
        client.delete = AsyncMock(return_value=delete_resp)

        assert asyncio.run(delete_screenshot("abc")) is True

    mock_delete_image.assert_not_awaited()


def test_delete_image_is_fail_soft_on_non_200():
    resp = MagicMock()
    resp.status_code = 500

    with patch("atlas_client.httpx.AsyncClient") as mc:
        mc.return_value.__aenter__.return_value.delete = AsyncMock(return_value=resp)
        asyncio.run(delete_image("images/x.png"))


def test_delete_image_derives_name_and_key():
    resp = MagicMock()
    resp.status_code = 200

    with patch("atlas_client.httpx.AsyncClient") as mc:
        client = mc.return_value.__aenter__.return_value
        client.delete = AsyncMock(return_value=resp)

        asyncio.run(delete_image("images/x.png"))

    assert client.delete.call_args.kwargs["params"] == {"name": "x.png"}


def test_save_screenshot_returns_record_without_app():
    from store import save_screenshot

    resp = MagicMock()
    resp.status_code = 200

    with patch("store.httpx.AsyncClient") as mc:
        mc.return_value.__aenter__.return_value.post = AsyncMock(return_value=resp)
        result = asyncio.run(save_screenshot("x.png", "admin", "admin"))

    assert "app" not in result
    assert "id" in result
    assert result["name"] == "x.png"


def test_save_screenshot_fail_soft_on_error():
    from store import save_screenshot

    resp = MagicMock()
    resp.status_code = 500
    resp.text = "boom"

    with patch("store.httpx.AsyncClient") as mc:
        mc.return_value.__aenter__.return_value.post = AsyncMock(return_value=resp)
        result = asyncio.run(save_screenshot("x.png", "admin", "admin"))

    assert isinstance(result, dict)


def test_list_screenshots_returns_sorted_items():
    from store import list_screenshots

    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = {
        "items": [
            {"app": "screenshots", "id": "b", "created_at": "2026-01-02"},
            {"app": "screenshots", "id": "a", "created_at": "2026-01-01"},
        ]
    }

    with patch("store.httpx.AsyncClient") as mc:
        mc.return_value.__aenter__.return_value.post = AsyncMock(return_value=resp)
        result = asyncio.run(list_screenshots())

    assert isinstance(result, list)
    assert len(result) == 2
    assert result[0]["id"] == "b"
    assert all("app" not in item for item in result)


def test_delete_image_fail_soft_on_exception():
    with patch("atlas_client.httpx.AsyncClient") as mc:
        mc.return_value.__aenter__.return_value.delete = AsyncMock(
            side_effect=RuntimeError("boom")
        )
        asyncio.run(delete_image("images/x.png"))


def test_delete_image_with_subfolder_key():
    resp = MagicMock()
    resp.status_code = 200

    with patch("atlas_client.httpx.AsyncClient") as mc:
        client = mc.return_value.__aenter__.return_value
        client.delete = AsyncMock(return_value=resp)
        asyncio.run(delete_image("images/sub/x.png"))

    assert client.delete.call_args.kwargs["params"] == {"name": "x.png", "key": "sub"}
