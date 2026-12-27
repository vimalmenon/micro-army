"""S3 image retrieval utility for UX vision reviews (COM-4).

Provides helpers for generating presigned S3 URLs, converting images to
base64, and validating image format/size. Used by the UX review endpoint
(COM-5) to fetch images from S3.

Supported image formats: PNG, JPG, JPEG, WebP (case-insensitive).
"""

from __future__ import annotations

import base64
import os
from typing import Iterable

import boto3
from botocore.exceptions import ClientError

SUPPORTED_EXTENSIONS: frozenset[str] = frozenset({".png", ".jpg", ".jpeg", ".webp"})
DEFAULT_MAX_SIZE_MB: int = 10
DEFAULT_EXPIRATION_SECONDS: int = 3600


# ---------------------------------------------------------------------------
# Client helpers
# ---------------------------------------------------------------------------


def _get_s3_client():
    """Build a boto3 S3 client using environment / IAM credentials."""
    region = os.getenv("AWS_REGION", "us-east-1")
    return boto3.client("s3", region_name=region)


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def validate_image_format(image_key: str) -> bool:
    """Return True if *image_key* has a supported image extension.

    Supported extensions (case-insensitive): .png, .jpg, .jpeg, .webp.
    """
    if not image_key:
        return False
    ext = os.path.splitext(image_key)[1].lower()
    return ext in SUPPORTED_EXTENSIONS


def validate_image_size(
    image_key: str,
    bucket: str,
    max_size_mb: int = DEFAULT_MAX_SIZE_MB,
) -> bool:
    """Return True if the S3 object is within *max_size_mb*.

    Raises
    ------
    KeyError
        If the object does not exist in S3.
    """
    s3 = _get_s3_client()
    try:
        head = s3.head_object(Bucket=bucket, Key=image_key)
    except ClientError as exc:
        error_code = exc.response["Error"].get("Code", "")
        if error_code in {"404", "NoSuchKey"}:
            raise KeyError(f"S3 key not found: {image_key}") from exc
        raise
    size_bytes = head["ContentLength"]
    return size_bytes < max_size_mb * 1024 * 1024


# ---------------------------------------------------------------------------
# Retrieval
# ---------------------------------------------------------------------------


def get_image_urls(
    image_keys: Iterable[str],
    bucket: str,
    expiration_seconds: int = DEFAULT_EXPIRATION_SECONDS,
) -> dict[str, str]:
    """Generate presigned GET URLs for each image key.

    Parameters
    ----------
    image_keys:
        S3 object keys to generate URLs for.
    bucket:
        S3 bucket name.
    expiration_seconds:
        URL validity window (default 3600 = 1 hour).

    Returns
    -------
    dict mapping each key to its presigned URL.

    Raises
    ------
    ValueError
        If any key has an unsupported image format.
    KeyError
        If any key does not exist in S3.
    """
    keys = list(image_keys)
    if not keys:
        return {}

    # Validate formats up front so callers fail fast.
    for key in keys:
        if not validate_image_format(key):
            raise ValueError(f"Unsupported image format: {key}")

    s3 = _get_s3_client()

    # Verify every key exists before generating URLs.
    for key in keys:
        try:
            s3.head_object(Bucket=bucket, Key=key)
        except ClientError as exc:
            error_code = exc.response["Error"].get("Code", "")
            if error_code in {"404", "NoSuchKey"}:
                raise KeyError(f"S3 key not found: {key}") from exc
            raise

    urls: dict[str, str] = {}
    for key in keys:
        url = s3.generate_presigned_url(
            "get_object",
            Params={"Bucket": bucket, "Key": key},
            ExpiresIn=expiration_seconds,
        )
        urls[key] = url
    return urls


def get_image_base64(image_key: str, bucket: str) -> str:
    """Download an image from S3 and return it as a base64-encoded string.

    Raises
    ------
    ValueError
        If the key has an unsupported format or exceeds the size limit.
    KeyError
        If the key does not exist in S3.
    """
    if not validate_image_format(image_key):
        raise ValueError(f"Unsupported image format: {image_key}")

    if not validate_image_size(image_key, bucket):
        raise ValueError(
            f"Image exceeds size limit ({DEFAULT_MAX_SIZE_MB}MB): {image_key}"
        )

    s3 = _get_s3_client()
    try:
        response = s3.get_object(Bucket=bucket, Key=image_key)
    except ClientError as exc:
        error_code = exc.response["Error"].get("Code", "")
        if error_code in {"404", "NoSuchKey"}:
            raise KeyError(f"S3 key not found: {image_key}") from exc
        raise

    data = response["Body"].read()
    return base64.b64encode(data).decode("ascii")
