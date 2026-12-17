"""Validation shared by the QA evidence writers."""

from urllib.parse import urlparse


def is_http_url(value: str) -> bool:
    if any(char.isspace() for char in value):
        return False
    try:
        url = urlparse(value)
        port = url.port
    except ValueError:
        return False
    return (
        url.scheme in {"http", "https"}
        and bool(url.hostname)
        and not url.netloc.endswith(":")
        and port != 0
    )
