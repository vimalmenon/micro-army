import asyncio

from atlas_client import image_url, upload_image


def test_upload_image_rejects_invalid_base64():
    try:
        asyncio.run(upload_image("not-base64!!!", "x.png"))
        assert False, "expected ValueError"
    except ValueError:
        pass


def test_image_url_builds_bytes_link():
    url = image_url("images/screenshots/foo.png", "screenshots")
    assert url.endswith("/bytes?name=foo.png&key=screenshots")


def test_image_url_without_key():
    url = image_url("images/foo.png")
    assert url.endswith("/bytes?name=foo.png")
    assert "key=" not in url
