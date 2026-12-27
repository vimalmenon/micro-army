"""Tests for S3 image retrieval utility (COM-4).

Covers:
- Presigned URL generation (single + batch)
- Base64 conversion for PNG/JPG/WebP
- Image format validation (case-insensitive)
- Image size validation (<10MB default)
- Error handling: missing key, invalid format, oversized image
- Configurable expiration time
"""

import base64
from uuid import uuid4

import boto3
import pytest
from botocore.exceptions import ClientError
from moto import mock_aws


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def s3_bucket():
    """Create a mocked S3 bucket and seed it with test images."""
    bucket_name = f"test-images-{uuid4().hex[:8]}"
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket=bucket_name)

        # Seed a small valid PNG (1x1 transparent pixel)
        png_bytes = (
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01"
            b"\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
            b"\x00\x00\x00\rIDATx\x9cc\x00\x01\x00\x00\x05\x00\x01"
            b"\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
        )
        s3.put_object(Bucket=bucket_name, Key="images/photo.png", Body=png_bytes)

        # Seed a small valid JPG (smallest valid JPEG)
        jpg_bytes = (
            b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01"
            b"\x00\x01\x00\x00\xff\xdb\x00C\x00\x08\x06\x06\x07\x06"
            b"\x05\x08\x07\x07\x07\t\t\x08\n\x0c\x14\r\x0c\x0b\x0b"
            b"\x0c\x19\x12\x13\x0f\x14\x1d\x1a\x1f\x1e\x1d\x1a\x1c"
            b"\x1c $.' \",#\x1c\x1c(7),01444\x1f'9=82<.342\xff\xc0"
            b"\x00\x0b\x08\x00\x01\x00\x01\x01\x01\x11\x00\xff\xc4"
            b"\x00\x1f\x00\x00\x01\x05\x01\x01\x01\x01\x01\x01\x00"
            b"\x00\x00\x00\x00\x00\x00\x00\x01\x02\x03\x04\x05\x06"
            b"\x07\x08\t\n\x0b\xff\xc4\x00\xb5\x10\x00\x02\x01\x03"
            b"\x03\x02\x04\x03\x05\x05\x04\x04\x00\x00\x01}\x01\x02"
            b"\x03\x00\x04\x11\x05\x12!1A\x06\x13Qa\x07\"q\x142\x81"
            b"\x91\xa1\x08#B\xb1\xc1\x15R\xd1\xf0$3br\x82\t\n\x16"
            b"\x17\x18\x19\x1a%&'()*456789:CDEFGHIJSTUVWXYZcdefghijstuvwxyz"
            b"\x83\x84\x85\x86\x87\x88\x89\x8a\x92\x93\x94\x95\x96"
            b"\x97\x98\x99\x9a\xa2\xa3\xa4\xa5\xa6\xa7\xa8\xa9\xaa"
            b"\xb2\xb3\xb4\xb5\xb6\xb7\xb8\xb9\xba\xc2\xc3\xc4\xc5"
            b"\xc6\xc7\xc8\xc9\xca\xd2\xd3\xd4\xd5\xd6\xd7\xd8\xd9"
            b"\xda\xe1\xe2\xe3\xe4\xe5\xe6\xe7\xe8\xe9\xea\xf1\xf2"
            b"\xf3\xf4\xf5\xf6\xf7\xf8\xf9\xfa\xff\xda\x00\x08\x01"
            b"\x01\x00\x00?\x00\xfb\xd2\x8a(\x03\xff\xd9"
        )
        s3.put_object(Bucket=bucket_name, Key="images/photo.jpg", Body=jpg_bytes)

        # Seed a small WebP
        webp_bytes = b"RIFF\x00\x00\x00\x00WEBP" + b"\x00" * 20
        s3.put_object(Bucket=bucket_name, Key="images/photo.webp", Body=webp_bytes)

        # Seed an oversized image (>10MB)
        oversized = b"\x00" * (11 * 1024 * 1024)
        s3.put_object(Bucket=bucket_name, Key="images/huge.png", Body=oversized)

        # Seed a non-image file
        s3.put_object(
            Bucket=bucket_name, Key="images/readme.txt", Body=b"hello world"
        )

        # Seed an image with uppercase extension
        s3.put_object(Bucket=bucket_name, Key="images/UPPER.PNG", Body=png_bytes)

        yield bucket_name


# ---------------------------------------------------------------------------
# validate_image_format
# ---------------------------------------------------------------------------


class TestValidateImageFormat:
    def test_png_accepted(self):
        from utils.s3_images import validate_image_format

        assert validate_image_format("photo.png") is True

    def test_jpg_accepted(self):
        from utils.s3_images import validate_image_format

        assert validate_image_format("photo.jpg") is True

    def test_jpeg_accepted(self):
        from utils.s3_images import validate_image_format

        assert validate_image_format("photo.jpeg") is True

    def test_webp_accepted(self):
        from utils.s3_images import validate_image_format

        assert validate_image_format("photo.webp") is True

    def test_case_insensitive(self):
        from utils.s3_images import validate_image_format

        assert validate_image_format("PHOTO.PNG") is True
        assert validate_image_format("Photo.JPG") is True
        assert validate_image_format("photo.WEBP") is True
        assert validate_image_format("photo.JPEG") is True

    def test_unsupported_format_rejected(self):
        from utils.s3_images import validate_image_format

        assert validate_image_format("file.txt") is False
        assert validate_image_format("file.gif") is False
        assert validate_image_format("file.bmp") is False
        assert validate_image_format("file.pdf") is False

    def test_no_extension_rejected(self):
        from utils.s3_images import validate_image_format

        assert validate_image_format("noextension") is False

    def test_empty_key_rejected(self):
        from utils.s3_images import validate_image_format

        assert validate_image_format("") is False


# ---------------------------------------------------------------------------
# validate_image_size
# ---------------------------------------------------------------------------


class TestValidateImageSize:
    def test_small_image_passes(self, s3_bucket):
        from utils.s3_images import validate_image_size

        assert validate_image_size("images/photo.png", s3_bucket) is True

    def test_oversized_image_fails(self, s3_bucket):
        from utils.s3_images import validate_image_size

        assert validate_image_size("images/huge.png", s3_bucket) is False

    def test_custom_threshold(self, s3_bucket):
        from utils.s3_images import validate_image_size

        # 10MB default passes for huge (11MB) -> False
        assert validate_image_size("images/huge.png", s3_bucket, max_size_mb=10) is False
        # 12MB threshold should pass
        assert validate_image_size("images/huge.png", s3_bucket, max_size_mb=12) is True

    def test_missing_key_raises(self, s3_bucket):
        from utils.s3_images import validate_image_size

        with pytest.raises(KeyError):
            validate_image_size("images/does_not_exist.png", s3_bucket)


# ---------------------------------------------------------------------------
# get_image_urls
# ---------------------------------------------------------------------------


class TestGetImageUrls:
    def test_single_key_returns_url(self, s3_bucket):
        from utils.s3_images import get_image_urls

        result = get_image_urls(["images/photo.png"], s3_bucket)
        assert "images/photo.png" in result
        url = result["images/photo.png"]
        assert url.startswith("https://")
        assert s3_bucket in url
        # Presigned URLs contain signature params
        assert "X-Amz-Signature" in url or "Signature" in url

    def test_batch_returns_all_keys(self, s3_bucket):
        from utils.s3_images import get_image_urls

        keys = ["images/photo.png", "images/photo.jpg", "images/photo.webp"]
        result = get_image_urls(keys, s3_bucket)
        assert set(result.keys()) == set(keys)
        for url in result.values():
            assert url.startswith("https://")

    def test_default_expiration_one_hour(self, s3_bucket):
        import time
        from utils.s3_images import get_image_urls
        from urllib.parse import urlparse, parse_qs

        before = int(time.time())
        result = get_image_urls(["images/photo.png"], s3_bucket)
        after = int(time.time())
        url = result["images/photo.png"]
        parsed = urlparse(url)
        params = parse_qs(parsed.query)
        # The URL may carry either X-Amz-Expires (relative) or Expires (absolute epoch).
        if "X-Amz-Expires" in params:
            assert params["X-Amz-Expires"][0] == "3600"
        else:
            expires_epoch = int(params["Expires"][0])
            # Expires should be ~3600s from now (allow 2s skew for test runtime).
            assert (before + 3600 - 2) <= expires_epoch <= (after + 3600 + 2)

    def test_custom_expiration(self, s3_bucket):
        import time
        from utils.s3_images import get_image_urls
        from urllib.parse import urlparse, parse_qs

        before = int(time.time())
        result = get_image_urls(
            ["images/photo.png"], s3_bucket, expiration_seconds=7200
        )
        after = int(time.time())
        url = result["images/photo.png"]
        parsed = urlparse(url)
        params = parse_qs(parsed.query)
        if "X-Amz-Expires" in params:
            assert params["X-Amz-Expires"][0] == "7200"
        else:
            expires_epoch = int(params["Expires"][0])
            assert (before + 7200 - 2) <= expires_epoch <= (after + 7200 + 2)

    def test_empty_list_returns_empty_dict(self, s3_bucket):
        from utils.s3_images import get_image_urls

        assert get_image_urls([], s3_bucket) == {}

    def test_missing_key_raises(self, s3_bucket):
        from utils.s3_images import get_image_urls

        # Missing keys should raise KeyError
        with pytest.raises(KeyError):
            get_image_urls(["images/missing.png"], s3_bucket)

    def test_invalid_format_raises(self, s3_bucket):
        from utils.s3_images import get_image_urls

        with pytest.raises(ValueError):
            get_image_urls(["images/readme.txt"], s3_bucket)


# ---------------------------------------------------------------------------
# get_image_base64
# ---------------------------------------------------------------------------


class TestGetImageBase64:
    def test_png_returns_valid_base64(self, s3_bucket):
        from utils.s3_images import get_image_base64

        result = get_image_base64("images/photo.png", s3_bucket)
        # Should be valid base64
        decoded = base64.b64decode(result)
        assert decoded.startswith(b"\x89PNG")

    def test_jpg_returns_valid_base64(self, s3_bucket):
        from utils.s3_images import get_image_base64

        result = get_image_base64("images/photo.jpg", s3_bucket)
        decoded = base64.b64decode(result)
        assert decoded.startswith(b"\xff\xd8\xff")

    def test_webp_returns_valid_base64(self, s3_bucket):
        from utils.s3_images import get_image_base64

        result = get_image_base64("images/photo.webp", s3_bucket)
        decoded = base64.b64decode(result)
        assert decoded.startswith(b"RIFF")

    def test_missing_key_raises(self, s3_bucket):
        from utils.s3_images import get_image_base64

        with pytest.raises(KeyError):
            get_image_base64("images/missing.png", s3_bucket)

    def test_invalid_format_raises(self, s3_bucket):
        from utils.s3_images import get_image_base64

        with pytest.raises(ValueError):
            get_image_base64("images/readme.txt", s3_bucket)

    def test_oversized_image_raises(self, s3_bucket):
        from utils.s3_images import get_image_base64

        with pytest.raises(ValueError):
            get_image_base64("images/huge.png", s3_bucket)


# ---------------------------------------------------------------------------
# Edge cases / integration
# ---------------------------------------------------------------------------


class TestEdgeCases:
    def test_path_with_nested_key(self, s3_bucket):
        from utils.s3_images import get_image_urls

        result = get_image_urls(["images/photo.png"], s3_bucket)
        assert "images/photo.png" in result

    def test_multiple_calls_are_independent(self, s3_bucket):
        from utils.s3_images import get_image_urls

        first = get_image_urls(["images/photo.png"], s3_bucket)
        second = get_image_urls(["images/photo.jpg"], s3_bucket)
        assert "images/photo.png" in first
        assert "images/photo.jpg" in second
        assert "images/photo.jpg" not in first
